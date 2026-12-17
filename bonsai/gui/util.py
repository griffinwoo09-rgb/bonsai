"""Formatting helpers, background tasks and the shared worker-process pool."""
from __future__ import annotations

import atexit
import concurrent.futures as cf
import os
import threading
import time
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------

def human_size(n: int | float | None) -> str:
    if n is None:
        return "-"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def ticks_text(ticks: int) -> str:
    """Game ticks (20 per second) as a short duration."""
    secs = int(ticks) // 20
    if secs < 60:
        return f"{secs}s"
    mins, s = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m {s}s" if s else f"{mins}m"
    hours, m = divmod(mins, 60)
    if hours < 48:
        return f"{hours}h {m}m"
    days, h = divmod(hours, 24)
    return f"{days}d {h}h"


def time_ago(epoch_ms: int) -> str:
    if not epoch_ms:
        return "never"
    delta = time.time() - epoch_ms / 1000
    if delta < 0:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch_ms / 1000))
    if delta < 90:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} minutes ago"
    if delta < 86400 * 2:
        h = int(delta // 3600)
        return f"{h} hour{'s' if h != 1 else ''} ago"
    if delta < 86400 * 45:
        return f"{int(delta // 86400)} days ago"
    return time.strftime("%Y-%m-%d", time.localtime(epoch_ms / 1000))


def stamp(epoch_s: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch_s))


def num(n: int) -> str:
    return f"{int(n):,}"


# --------------------------------------------------------------------------
# Background tasks
# --------------------------------------------------------------------------

class TaskContext:
    def __init__(self, emitter: "_Emitter"):
        self._emitter = emitter
        self._cancel = False
        self._last = 0.0

    def progress(self, done: int, total: int, label: str = "") -> None:
        now = time.monotonic()
        if done >= total or now - self._last > 0.05:
            self._last = now
            self._emitter.progress.emit(int(done), int(total), label)

    def cancelled(self) -> bool:
        return self._cancel

    def cancel(self) -> None:
        self._cancel = True


class _Emitter(QObject):
    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(str, str)


class Task(QRunnable):
    """Runs ``fn(ctx, *args)`` on a worker thread; signals arrive on the GUI thread."""

    def __init__(self, fn: Callable[..., Any], *args, **kwargs):
        super().__init__()
        self.setAutoDelete(False)
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = _Emitter()
        self.ctx = TaskContext(self.signals)

    def run(self) -> None:
        try:
            result = self.fn(self.ctx, *self.args, **self.kwargs)
        except Exception as exc:  # reported in the UI, never swallowed
            self.signals.failed.emit(str(exc) or type(exc).__name__, traceback.format_exc())
            return
        self.signals.done.emit(result)

    def cancel(self) -> None:
        self.ctx.cancel()


_RUNNING: set[Task] = set()


def run_task(fn: Callable[..., Any], *args, on_done: Callable | None = None, on_error: Callable | None = None,
             on_progress: Callable | None = None, **kwargs) -> Task:
    task = Task(fn, *args, **kwargs)
    _RUNNING.add(task)

    def _finish(*_a):
        _RUNNING.discard(task)

    if on_progress:
        task.signals.progress.connect(on_progress)
    if on_done:
        task.signals.done.connect(on_done)
    if on_error:
        task.signals.failed.connect(on_error)
    task.signals.done.connect(_finish)
    task.signals.failed.connect(_finish)
    QThreadPool.globalInstance().start(task)
    return task


# --------------------------------------------------------------------------
# Worker processes (CPU-heavy parsing / rendering)
# --------------------------------------------------------------------------

_POOL: cf.Executor | None = None
_LOCK = threading.Lock()
_BUSY = 0
_IDLE_TIMER: threading.Timer | None = None
IDLE_SECONDS = 60   # idle workers hold ~35 MB each; close them after this long with nothing to do


class _IdlePool(cf.ProcessPoolExecutor):
    """Process pool that shuts itself down once it has been idle for IDLE_SECONDS."""

    def submit(self, *args, **kwargs):
        _busy(+1)
        try:
            fut = super().submit(*args, **kwargs)
        except BaseException:
            _busy(-1)
            raise
        fut.add_done_callback(lambda _f: _busy(-1))
        return fut


def _busy(delta: int) -> None:
    global _BUSY
    with _LOCK:
        _BUSY += delta
        _restart_idle_timer()


def _restart_idle_timer() -> None:
    """Call with _LOCK held."""
    global _IDLE_TIMER
    if _IDLE_TIMER is not None:
        _IDLE_TIMER.cancel()
        _IDLE_TIMER = None
    if _BUSY == 0 and isinstance(_POOL, _IdlePool):
        _IDLE_TIMER = threading.Timer(IDLE_SECONDS, _close_if_idle)
        _IDLE_TIMER.daemon = True
        _IDLE_TIMER.start()


def _close_if_idle() -> None:
    global _POOL
    with _LOCK:
        if _BUSY:
            return
        pool, _POOL = _POOL, None
    _stop(pool)


def worker_count() -> int:
    return max(1, min(8, (os.cpu_count() or 2) - 1))


def process_pool() -> cf.Executor:
    global _POOL
    with _LOCK:
        pool = _get_pool()
        _restart_idle_timer()  # the caller is about to submit: don't close under it
        return pool


def _get_pool() -> cf.Executor:
    global _POOL
    if _POOL is None:
        try:
            from ..core.workers import watch_parent
            _POOL = _IdlePool(max_workers=worker_count(), initializer=watch_parent, initargs=(os.getpid(),))
        except (OSError, NotImplementedError):
            _POOL = cf.ThreadPoolExecutor(max_workers=worker_count())
    return _POOL


def pool_map(fn: Callable, *iterables):
    """Ordered parallel map over worker processes (falls back to threads)."""
    pool = process_pool()
    futures = [pool.submit(fn, *args) for args in zip(*iterables)]
    try:
        for f in futures:
            yield f.result()
    finally:
        for f in futures:
            f.cancel()


def shutdown_pool() -> None:
    global _POOL
    with _LOCK:
        pool, _POOL = _POOL, None
    _stop(pool)


def _stop(pool: cf.Executor | None) -> None:
    if pool is not None:
        procs = list(getattr(pool, "_processes", {}).values()) if isinstance(pool, cf.ProcessPoolExecutor) else []
        pool.shutdown(wait=False, cancel_futures=True)
        for p in procs:  # don't leave idle workers behind
            try:
                p.terminate()
            except Exception:
                pass
        for p in procs:
            try:
                p.join(timeout=2)
            except Exception:
                pass


atexit.register(shutdown_pool)
