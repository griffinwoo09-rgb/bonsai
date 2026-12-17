"""Worker-process helpers (kept free of Qt so workers start fast)."""
from __future__ import annotations

import os
import sys
import threading
import time


def watch_parent(parent_pid: int) -> None:
    """Run in each worker: exit as soon as the main Bonsai process is gone, even if it crashed."""
    def wait_windows() -> None:
        import ctypes
        SYNCHRONIZE = 0x00100000
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(SYNCHRONIZE, False, parent_pid)
        if not handle:
            os._exit(0)
        k32.WaitForSingleObject(handle, 0xFFFFFFFF)
        os._exit(0)

    def wait_posix() -> None:
        while os.getppid() == parent_pid:
            time.sleep(1.0)
        os._exit(0)

    t = threading.Thread(target=wait_windows if sys.platform == "win32" else wait_posix, daemon=True)
    t.start()
