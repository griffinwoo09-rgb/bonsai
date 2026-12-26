"""Application state shared by every page: open world, preferences, background work and changes.

Every change to a world goes through :meth:`AppState.change`, which

1. refuses if Minecraft has the world open or another change is running,
2. zips the whole world (unless the user turned automatic backups off),
3. runs the change, and
4. deletes automatic backups older than the configured number of days.
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QObject, QSettings, Signal

from ..core import backup
from ..core.world import UnsupportedVersion, World, world_problem
from .util import run_task


class AppState(QObject):
    world_changed = Signal(object)        # World | None
    world_modified = Signal(str)          # "regions:<dim id>", "level", "players", "all", "backups"
    status = Signal(str)
    navigate = Signal(str)                # page id
    map_request = Signal(str, object)     # dimension id, payload
    busy = Signal(str)                    # label of the running task ("" when idle)
    progress = Signal(int, int, str)

    def __init__(self):
        super().__init__()
        self.world: World | None = None
        self.settings = QSettings("Bonsai", "Bonsai")
        self.map_selection: dict[str, set[tuple[int, int]]] = {}
        self.clip = None                     # transfer.Clip | None: chunks copied for another world
        self.writer: str | None = None
        self.task = None
        self.last_backup: str | None = None

    # -- preferences -------------------------------------------------------------
    def _get(self, key: str, default):
        v = self.settings.value(key, default)
        return default if v is None else v

    @property
    def backup_root(self) -> str:
        v = self._get("backup_root", "")
        return str(v) if v else backup.default_backup_root()

    @backup_root.setter
    def backup_root(self, path: str) -> None:
        self.settings.setValue("backup_root", path)

    @property
    def auto_backup(self) -> bool:
        return str(self._get("auto_backup", "true")).lower() == "true"

    @auto_backup.setter
    def auto_backup(self, v: bool) -> None:
        self.settings.setValue("auto_backup", "true" if v else "false")

    @property
    def backup_days(self) -> int:
        """Automatic backups older than this many days are deleted (0 = never)."""
        try:
            return max(0, int(self._get("backup_days", 30)))
        except (TypeError, ValueError):
            return 30

    @backup_days.setter
    def backup_days(self, n: int) -> None:
        self.settings.setValue("backup_days", int(n))

    @property
    def ask_backup_on_open(self) -> bool:
        return str(self._get("ask_backup_on_open", "true")).lower() == "true"

    @ask_backup_on_open.setter
    def ask_backup_on_open(self, v: bool) -> None:
        self.settings.setValue("ask_backup_on_open", "true" if v else "false")

    @property
    def check_updates(self) -> bool:
        return str(self._get("check_updates", "true")).lower() == "true"

    @check_updates.setter
    def check_updates(self, v: bool) -> None:
        self.settings.setValue("check_updates", "true" if v else "false")

    def update_check_due(self) -> bool:
        try:
            last = float(self._get("last_update_check", 0))
        except (TypeError, ValueError):
            last = 0.0
        return self.check_updates and abs(time.time() - last) > 86400

    def update_checked(self) -> None:
        self.settings.setValue("last_update_check", time.time())

    def custom_folders(self) -> list[str]:
        v = self._get("custom_folders", [])
        if isinstance(v, str):
            v = [v]
        return [p for p in v if isinstance(p, str) and os.path.isdir(p)]

    def add_custom_folder(self, path: str) -> None:
        cur = [p for p in self.custom_folders() if os.path.normcase(p) != os.path.normcase(path)]
        self.settings.setValue("custom_folders", cur + [path])

    def remove_custom_folder(self, path: str) -> None:
        cur = [p for p in self.custom_folders() if os.path.normcase(p) != os.path.normcase(path)]
        self.settings.setValue("custom_folders", cur)

    # -- world ---------------------------------------------------------------------
    def open_world(self, path: str) -> World:
        w = World(path)
        problem = world_problem(w.data)
        if problem:
            raise UnsupportedVersion(problem)
        self.world = w
        self.map_selection.clear()
        self.last_backup = None
        self.world_changed.emit(w)
        return w

    def close_world(self) -> None:
        self.world = None
        self.map_selection.clear()
        self.world_changed.emit(None)

    def reload_world(self) -> None:
        if self.world is None:
            return
        self.world = World(self.world.path)
        self.world_modified.emit("all")

    # -- background work -------------------------------------------------------------
    def run(self, label: str, fn, on_done=None, on_error=None, *args):
        """Read-only background work with progress in the status bar."""
        self.busy.emit(label)

        def done(res):
            self.busy.emit("")
            if on_done:
                on_done(res)

        def fail(msg, tb):
            self.busy.emit("")
            if on_error:
                on_error(msg, tb)

        self.task = run_task(fn, *args, on_done=done, on_error=fail,
                             on_progress=lambda d, t, l: self.progress.emit(d, t, l or label))
        return self.task

    def busy_message(self) -> str:
        return f"“{self.writer}” is still running. Wait for it to finish."

    def change(self, parent, label: str, work=None, main=None, on_done=None, on_error=None,
               trim: bool = True) -> bool:
        """Back up the whole world, then apply a change.

        ``work(ctx)`` runs on a worker thread, ``main()`` afterwards on the GUI thread.
        ``on_done(result, backup_zip)`` receives what the last of them returned."""
        from .widgets import error
        w = self.world
        if w is None:
            return False
        if w.is_locked():
            error(parent, "World is open in Minecraft",
                  "Minecraft (or a server) has this world open. Leave the world first, then try again.")
            return False
        if self.writer is not None:
            error(parent, "Busy", self.busy_message())
            return False
        self.writer = label
        self.busy.emit(label)
        root, days, make_zip = self.backup_root, self.backup_days, self.auto_backup

        def job(ctx):
            zip_path = None
            if make_zip:
                ctx.progress(0, 1, "Backing up the world")
                zip_path = backup.zip_world(w.path, root=root, label=f"Before {label.lower()}", auto=True,
                                            progress=lambda d, t: ctx.progress(d, t, "Backing up the world"),
                                            cancelled=ctx.cancelled)
                if trim:
                    backup.expire_auto_backups(w.path, days, root)
            result = work(ctx) if work else None
            return zip_path, result

        def done(res):
            zip_path, result = res
            if main is not None:
                try:
                    result = main()
                except Exception as exc:
                    self._finish()
                    import traceback
                    error(parent, "Change failed", str(exc), traceback.format_exc())
                    if on_error:
                        on_error(str(exc), "")
                    return
            self._finish()
            self.last_backup = zip_path or self.last_backup
            if zip_path:
                self.world_modified.emit("backups")
            if on_done:
                on_done(result, zip_path)

        def fail(msg, tb):
            self._finish()
            if msg != "cancelled":
                error(parent, "Change failed", msg, tb)
            else:
                self.status.emit(f"{label} stopped")
            if on_error:
                on_error(msg, tb)

        self.task = run_task(job, on_done=done, on_error=fail,
                             on_progress=lambda d, t, l: self.progress.emit(d, t, l or label))
        return True

    def _finish(self) -> None:
        self.writer = None
        self.busy.emit("")

    def cancel_task(self) -> None:
        if self.task is not None:
            self.task.cancel()
