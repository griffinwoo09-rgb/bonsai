"""Application entry point."""
from __future__ import annotations

import os
import sys
import traceback


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if len(argv) >= 4 and argv[1] == "--self-test":
        from ..selftest import run
        return run(argv[2], argv[3])
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Bonsai.WorldEditor")
        except Exception:
            pass
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .. import APP_NAME
    from . import icons, theme
    from .main_window import MainWindow
    from .state import AppState

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    state = AppState()
    theme.apply(app, theme.DARK)
    app.setWindowIcon(icons.logo_icon())

    def excepthook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        sys.stderr.write(text)
        box = QMessageBox()
        box.setWindowTitle(f"{APP_NAME} hit a problem")
        box.setIcon(QMessageBox.Icon.Critical)
        box.setText(f"Something unexpected happened: {value}\n\nNo world files were changed by this error.")
        box.setDetailedText(text)
        box.exec()

    sys.excepthook = excepthook
    win = MainWindow(state)
    win.show()
    if len(argv) >= 4 and argv[1] == "--screenshot":
        # Developer check of a packaged build: open a world, wait for the map, save a picture, quit.
        import time

        from PySide6.QtCore import QTimer
        state.open_world(argv[2])
        win.show_page("map")
        canvas = win.pages["map"].canvas
        started = time.time()

        def poll():
            done, total = canvas.loaded_fraction()
            if (total and done == total and not canvas._inflight and not canvas._queue) or time.time() - started > 90:
                canvas.zoom_fit()
                def snap():
                    import json
                    win.grab().save(argv[3])
                    g, scr = win.frameGeometry(), win.screen().availableGeometry()
                    with open(argv[3] + ".json", "w", encoding="utf-8") as fh:
                        json.dump({"window": [g.x(), g.y(), g.width(), g.height()],
                                   "screen": [scr.x(), scr.y(), scr.width(), scr.height()],
                                   "dpr": win.devicePixelRatio()}, fh)
                    app.quit()
                QTimer.singleShot(400, snap)
            else:
                QTimer.singleShot(200, poll)

        QTimer.singleShot(300, poll)
        code = app.exec()
        from .util import shutdown_pool
        shutdown_pool()
        return code
    # A world folder or NBT file can be passed on the command line (or dropped on the exe).
    for arg in argv[1:]:
        if os.path.isdir(arg):
            try:
                state.open_world(arg)
            except Exception as exc:
                QMessageBox.warning(win, APP_NAME, f"Could not open {arg}: {exc}")
            break
        if os.path.isfile(arg):
            win.show_page("nbt")
            win.pages["nbt"].open_path(arg)
            break
    code = app.exec()
    from .util import shutdown_pool
    shutdown_pool()
    return code
