"""Main window: menu bar, worlds panel, tabbed workspace and status bar."""
from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QRect, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar,
                               QPushButton, QSplitter, QStatusBar, QTabWidget, QWidget)

from .. import APP_NAME, __version__
from ..core.world import looks_like_world
from . import icons, theme
from .state import AppState
from .widgets import confirm, error
from .worlds_panel import WorldsPanel

TABS = [("map", "Map"), ("nbt", "NBT"), ("players", "Players"), ("settings", "World settings"),
        ("tools", "Tools"), ("backups", "Backups"), ("info", "Info")]
ALIASES = {"prune": "map", "overview": "info", "home": "map"}


class MainWindow(QMainWindow):
    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.logo_icon())
        self.setMinimumSize(880, 540)

        from .pages import (BackupsPage, InfoPage, MapPage, NbtPage, PlayersPage, SettingsPage, ToolsPage)
        self.pages = {"map": MapPage(state), "nbt": NbtPage(state), "players": PlayersPage(state),
                      "settings": SettingsPage(state), "tools": ToolsPage(state), "backups": BackupsPage(state),
                      "info": InfoPage(state)}
        self.worlds = WorldsPanel(state)
        self.worlds.open_requested.connect(self.open_world)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for key, title in TABS:
            self.tabs.addTab(self.pages[key], title)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.addWidget(self.worlds)
        self.split.addWidget(self.tabs)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setCollapsible(1, False)
        self.setCentralWidget(self.split)
        self._build_menu()
        self._build_status()
        state.world_changed.connect(self._world_changed)
        state.world_modified.connect(lambda _w: self._refresh_title())
        state.navigate.connect(self.show_page)
        state.status.connect(lambda m: self.msg.setText(m))
        state.busy.connect(self._busy)
        state.progress.connect(self._progress)
        self._lock_timer = QTimer(self, interval=3000, timeout=self._check_lock)
        self._lock_timer.start()
        self._world_changed(None)
        self._place_window()
        QTimer.singleShot(0, self.worlds.refresh)

    # -- layout ------------------------------------------------------------------------
    def _place_window(self) -> None:
        """Fit the window to the screen it opens on (restoring the last size if it still fits)."""
        saved = self.state.settings.value("geometry")
        if isinstance(saved, (QByteArray, bytes)) and self.restoreGeometry(saved):
            g = self.frameGeometry()
            screens = [s.availableGeometry() for s in QGuiApplication.screens()]
            if any(s.contains(g.topLeft()) and s.contains(g.bottomRight()) for s in screens):
                sizes = self.state.settings.value("split")
                if isinstance(sizes, list) and len(sizes) == 2:
                    self.split.setSizes([int(x) for x in sizes])
                else:
                    self.split.setSizes([250, 1000])
                return
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        w = min(int(avail.width() * 0.86), 1680)
        h = min(int(avail.height() * 0.86), 1040)
        w, h = max(w, min(880, avail.width())), max(h, min(540, avail.height()))
        self.resize(w, h)
        self.move(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2)
        self.split.setSizes([250, w - 250])

    def _build_menu(self) -> None:
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self._act(f, "Open world folder…", self.open_world_dialog, QKeySequence.StandardKey.Open)
        self._act(f, "Add saves folder…", self.worlds.add_folder)
        self._act(f, "Open NBT file…", self.open_nbt_file, "Ctrl+Shift+O")
        f.addSeparator()
        self._act(f, "Exit", self.close, QKeySequence.StandardKey.Quit)
        w = mb.addMenu("&World")
        self.world_actions = [
            self._act(w, "Reload from disk", self.reload_world, "F5"),
            self._act(w, "Show in Explorer", self.open_folder),
            self._act(w, "Back up now", lambda: self.pages["backups"].backup_now(), "Ctrl+B"),
        ]
        w.addSeparator()
        self.world_actions.append(self._act(w, "Close world", self.close_world, "Ctrl+W"))
        v = mb.addMenu("&View")
        for i, (key, title) in enumerate(TABS):
            self._act(v, title, lambda _c=False, k=key: self.show_page(k), f"Ctrl+{i + 1}")
        v.addSeparator()
        self._act(v, "Rescan installations", self.worlds.refresh)
        h = mb.addMenu("&Help")
        self._act(h, f"About {APP_NAME}", self.about)

    def _act(self, menu, text, slot, shortcut=None) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.triggered.connect(slot)
        menu.addAction(a)
        return a

    def _build_status(self) -> None:
        sb = QStatusBar()
        self.setStatusBar(sb)
        self.msg = QLabel("")
        sb.addWidget(self.msg, 1)
        self.busy_label = QLabel("")
        self.busy_label.setObjectName("Muted")
        self.bar = QProgressBar()
        self.bar.setFixedSize(140, 6)
        self.bar.setTextVisible(False)
        self.stop = QPushButton("Stop")
        self.stop.setProperty("kind", "flat")
        self.stop.clicked.connect(self.state.cancel_task)
        self.lock_label = QLabel("")
        self.path_label = QLabel("")
        self.path_label.setObjectName("Faint")
        for wdg in (self.busy_label, self.bar, self.stop, self.lock_label, self.path_label):
            sb.addPermanentWidget(wdg)
        self._busy("")

    # -- background work feedback -------------------------------------------------------------
    def _busy(self, label: str) -> None:
        on = bool(label)
        self.busy_label.setText(label)
        self.bar.setRange(0, 0)
        for wdg in (self.busy_label, self.bar, self.stop):
            wdg.setVisible(on)

    def _progress(self, done: int, total: int, text: str) -> None:
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
        else:
            self.bar.setRange(0, 0)
        if text:
            self.busy_label.setText(text)

    # -- pages ------------------------------------------------------------------------------
    def show_page(self, key: str) -> None:
        key = ALIASES.get(key, key)
        self.tabs.setCurrentWidget(self.pages[key])

    def _tab_changed(self, i: int) -> None:
        page = self.tabs.widget(i)
        if hasattr(page, "activated"):
            page.activated()

    def _world_changed(self, world) -> None:
        has = world is not None
        for i, (key, _t) in enumerate(TABS):
            self.tabs.setTabEnabled(i, has or key == "nbt")
        for a in self.world_actions:
            a.setEnabled(has)
        if has:
            if self.tabs.currentWidget() is self.pages["nbt"] and not self.pages["nbt"].tabs.count():
                self.show_page("map")
            elif not self.tabs.isTabEnabled(self.tabs.currentIndex()):
                self.show_page("map")
        else:
            self.show_page("nbt")
        self.worlds.mark_open()
        self._refresh_title()

    def _refresh_title(self) -> None:
        w = self.state.world
        if w is None:
            self.setWindowTitle(APP_NAME)
            self.path_label.setText("")
            self.lock_label.setText("")
            return
        self.setWindowTitle(f"{w.name}  –  {w.version_name}  –  {APP_NAME}")
        self.path_label.setText(w.path)
        self._check_lock()

    def _check_lock(self) -> None:
        w = self.state.world
        if w is None:
            return
        locked = w.is_locked()
        t = theme.current()
        self.lock_label.setText("open in Minecraft – read only" if locked else "")
        self.lock_label.setStyleSheet(f"color: {t.warning};")

    # -- actions ------------------------------------------------------------------------------
    def _confirm_leave_world(self) -> bool:
        pl = self.pages["players"]
        if pl.has_unsaved():
            box = QMessageBox(self)
            box.setWindowTitle("Unsaved player changes")
            box.setText(f"Discard the unsaved changes to {pl.player.ref.display_name}?")
            discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not discard:
                return False
            pl._dirty = False
        return self.pages["nbt"].confirm_close_world_tabs()

    def open_world(self, path: str) -> None:
        if self.state.world is not None and os.path.normcase(self.state.world.path) == os.path.normcase(path):
            return
        if self.state.writer:
            error(self, "Busy", self.state.busy_message())
            self.worlds.mark_open()
            return
        if self.state.world is not None and not self._confirm_leave_world():
            self.worlds.mark_open()
            return
        try:
            self.state.open_world(path)
        except Exception as exc:
            error(self, "Could not open world", f"{path} could not be opened.", str(exc))

    def open_world_dialog(self) -> None:
        start = self.worlds.current().saves if self.worlds.current() else os.path.expanduser("~")
        path = QFileDialog.getExistingDirectory(self, "Open a world folder (the one with level.dat)", start)
        if not path:
            return
        if not looks_like_world(path):
            error(self, "Not a world", "That folder doesn't look like a Minecraft world.")
            return
        self.open_world(path)

    def open_nbt_file(self) -> None:
        start = self.state.world.path if self.state.world else os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(self, "Open an NBT or region file", start,
                                              "NBT and region files (*.dat *.dat_old *.nbt *.schem *.schematic "
                                              "*.litematic *.mca);;All files (*)")
        if path:
            self.show_page("nbt")
            self.pages["nbt"].open_path(path)

    def open_folder(self) -> None:
        if self.state.world:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.state.world.path))

    def reload_world(self) -> None:
        if self.state.world is not None:
            self.state.reload_world()
            self.state.status.emit("Reloaded from disk")

    def close_world(self) -> None:
        if self.state.world is not None and self._confirm_leave_world():
            self.state.close_world()

    def about(self) -> None:
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<b>{APP_NAME} {__version__}</b><br>World editor and pruner for Minecraft: Java Edition.<br><br>"
            "Reads and writes 26.1+ and older world layouts, the 26.3 block-state format, region files with "
            "GZip / Zlib / LZ4 / uncompressed chunks and oversized .mcc chunks, and chunk formats back to "
            "before 1.13.<br><br>The whole world is zipped before every change.")

    def closeEvent(self, ev) -> None:
        if self.state.writer:
            if not confirm(self, "A change is still running",
                           f"“{self.state.writer}” is still writing files. Quit anyway?", "Quit anyway",
                           danger=True):
                ev.ignore()
                return
        if self.state.world is not None and not self._confirm_leave_world():
            ev.ignore()
            return
        if not self.pages["nbt"].confirm_close_world_tabs(closing_app=True):
            ev.ignore()
            return
        self.state.settings.setValue("geometry", self.saveGeometry())
        self.state.settings.setValue("split", self.split.sizes())
        from .util import shutdown_pool
        shutdown_pool()
        ev.accept()
