"""Main window: navigation rail, worlds screen, world pages and status bar."""
from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar,
                               QPushButton, QStackedWidget, QStatusBar, QTabWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, DISCLAIMER, __version__
from ..core import updates
from ..core.world import SUPPORTED_RANGE, UnsupportedVersion, looks_like_world
from . import icons, theme
from .state import AppState
from .widgets import button, confirm, error, label, pad_numbers
from .worlds_panel import WorldsPanel

TABS = [("map", "Map", "map"), ("health", "Health", "pulse"), ("players", "Players", "players"),
        ("settings", "World settings", "settings"), ("nbt", "NBT", "nbt"), ("tools", "Tools", "tools"),
        ("backups", "Backups", "backups"), ("info", "Details", "info")]
ALIASES = {"prune": "map", "overview": "info"}


class MainWindow(QMainWindow):
    def __init__(self, state: AppState):
        super().__init__()
        self.state = state
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.logo_icon())
        self.setMinimumSize(980, 560)

        from .pages import (BackupsPage, HealthPage, InfoPage, MapPage, NbtPage, PlayersPage, SettingsPage,
                            ToolsPage)
        self.pages = {"map": MapPage(state), "health": HealthPage(state), "nbt": NbtPage(state),
                      "players": PlayersPage(state), "settings": SettingsPage(state), "tools": ToolsPage(state),
                      "backups": BackupsPage(state), "info": InfoPage(state)}
        self.worlds = WorldsPanel(state)
        self.worlds.open_requested.connect(self.open_world)
        self.worlds.open_file_requested.connect(self.open_nbt_file)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()  # the rail switches pages
        self.stack = QStackedWidget()
        self.stack.addWidget(self.worlds)
        self.stack.addWidget(self.tabs)
        rail = self._build_rail()
        for key, title, _icon in TABS:
            self.tabs.addTab(self.pages[key], title)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.stack.currentChanged.connect(lambda _i: self._sync_rail())
        body = QWidget()
        lay = QHBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(rail)
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(body)
        pad_numbers(self)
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
        QTimer.singleShot(2000, self._expire_backups)
        QTimer.singleShot(4000, self._check_updates)

    def _build_rail(self) -> QWidget:
        rail = QWidget()
        rail.setObjectName("Rail")
        rail.setFixedWidth(184)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(2)
        self.nav: dict[str, QPushButton] = {}

        def nav(key, text, icon_name, slot):
            b = button(text, icon_name, kind="nav", slot=slot, icon_color=theme.current().muted)
            b.setIconSize(QSize(18, 18))
            b.setCheckable(True)
            self.nav[key] = b
            lay.addWidget(b)

        nav("worlds", "All worlds", "home", self.show_worlds)
        lay.addSpacing(16)
        self.rail_world = label("", "RailWorld", wrap=True)
        self.rail_world.setContentsMargins(10, 0, 6, 0)
        self.rail_version = label("", "Muted")
        self.rail_version.setContentsMargins(10, 0, 6, 8)
        lay.addWidget(self.rail_world)
        lay.addWidget(self.rail_version)
        for key, title, icon_name in TABS:
            nav(key, title, icon_name, lambda _c=False, k=key: self.show_page(k))
        lay.addStretch(1)
        self.update_link = button("", kind="flat", slot=lambda: QDesktopServices.openUrl(QUrl(updates.RELEASES_URL)))
        self.update_link.hide()
        lay.addWidget(self.update_link)
        return rail

    def _sync_rail(self) -> None:
        home = self.stack.currentWidget() is self.worlds
        current = "worlds" if home else TABS[self.tabs.currentIndex()][0]
        for key, b in self.nav.items():
            b.setChecked(key == current)

    def show_worlds(self) -> None:
        self.stack.setCurrentWidget(self.worlds)
        self._sync_rail()

    def _check_updates(self, asked: bool = False) -> None:
        """At most once a day (or when asked): is there a newer release?  Nothing is downloaded."""
        from .util import run_task
        if not asked and not self.state.update_check_due():
            return

        def done(version):
            self.state.update_checked()
            if version:
                self.update_link.setText(f"Get version {version}")
                self.update_link.setToolTip("Opens the download page in your browser")
                self.update_link.show()
            if asked:
                self.state.status.emit(f"Bonsai {version} is available" if version else
                                       f"Bonsai {__version__} is the latest version")

        run_task(lambda _ctx: updates.newer_release(__version__), on_done=done,
                 on_error=lambda _m, _tb: asked and self.state.status.emit("Could not check for updates. "
                                                                           "Are you online?"))

    def _expire_backups(self) -> None:
        """Delete expired automatic backups of every world, in the background."""
        from ..core import backup
        from .util import run_task
        days, root = self.state.backup_days, self.state.backup_root
        run_task(lambda _ctx: backup.expire_all_auto_backups(days, root),
                 on_done=lambda n: n and self.state.world_modified.emit("backups"))

    # -- layout ------------------------------------------------------------------------
    def _place_window(self) -> None:
        """Fit the window to the screen it opens on (restoring the last size if it still fits)."""
        saved = self.state.settings.value("geometry")
        if isinstance(saved, (QByteArray, bytes)) and self.restoreGeometry(saved):
            g = self.frameGeometry()
            screens = [s.availableGeometry() for s in QGuiApplication.screens()]
            if any(s.contains(g.topLeft()) and s.contains(g.bottomRight()) for s in screens):
                return
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        w = min(int(avail.width() * 0.86), 1680)
        h = min(int(avail.height() * 0.86), 1040)
        w, h = max(w, min(980, avail.width())), max(h, min(560, avail.height()))
        self.resize(w, h)
        self.move(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2)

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
        self._act(v, "All worlds", self.show_worlds, "Ctrl+0")
        for i, (key, title, _icon) in enumerate(TABS):
            self._act(v, title, lambda _c=False, k=key: self.show_page(k), f"Ctrl+{i + 1}")
        v.addSeparator()
        self._act(v, "Rescan installations", lambda: self.worlds.refresh())
        h = mb.addMenu("&Help")
        self._act(h, "Check for updates now", lambda: self._check_updates(asked=True))
        auto = self._act(h, "Check for updates daily", lambda on: setattr(self.state, "check_updates", on))
        auto.setCheckable(True)
        auto.setChecked(self.state.check_updates)
        h.addSeparator()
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
        sb.setContentsMargins(12, 0, 0, 0)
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
        for wdg in (self.busy_label, self.bar, self.stop, self.lock_label):
            sb.addPermanentWidget(wdg)
        self._busy("")

    # -- background work feedback -------------------------------------------------------------
    def _busy(self, text: str) -> None:
        on = bool(text)
        self.busy_label.setText(text)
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
        self.stack.setCurrentWidget(self.tabs)  # e.g. an NBT file opened without a world
        self.tabs.setCurrentWidget(self.pages[key])
        self._sync_rail()

    def _tab_changed(self, i: int) -> None:
        self._sync_rail()
        page = self.tabs.widget(i)
        if hasattr(page, "activated"):
            page.activated()

    def _world_changed(self, world) -> None:
        has = world is not None
        for i, (key, _title, _icon) in enumerate(TABS):
            self.tabs.setTabEnabled(i, has or key == "nbt")
            self.nav[key].setEnabled(has or key == "nbt")
        for a in self.world_actions:
            a.setEnabled(has)
        if has:
            self.show_page("map")
        else:
            self.tabs.setCurrentWidget(self.pages["nbt"])
            self.show_worlds()
        self.worlds.mark_open()
        self._refresh_title()

    def _refresh_title(self) -> None:
        w = self.state.world
        self.rail_world.setVisible(w is not None)
        self.rail_version.setVisible(w is not None)
        if w is None:
            self.setWindowTitle(APP_NAME)
            self.lock_label.setText("")
            return
        self.setWindowTitle(f"{w.name} – {APP_NAME}")
        # long names wrap to two lines at most
        name = w.name if len(w.name) <= 34 else w.name[:33] + "…"
        self.rail_world.setText(name)
        self.rail_world.setToolTip(w.path)
        self.rail_version.setText(w.version_name)
        self._check_lock()

    def _check_lock(self) -> None:
        w = self.state.world
        if w is None:
            return
        locked = w.is_locked()
        t = theme.current()
        self.lock_label.setText("This world is open in Minecraft, so it can’t be changed" if locked else "")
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
            self.show_page("map")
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
            self._offer_backup()
        except UnsupportedVersion as exc:
            error(self, "Unsupported Minecraft version", f"This world can't be opened. {exc}")
            self.worlds.mark_open()
        except Exception as exc:
            error(self, "Could not open world", f"{path} could not be opened.", str(exc))

    def _offer_backup(self) -> None:
        """Every time a world is opened: offer a full backup before anything is changed."""
        w = self.state.world
        if w is None or not self.state.ask_backup_on_open:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Back up this world?")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Make a backup of “{w.name}” before you change anything?")
        box.setInformativeText("If something goes wrong, you can put the world back from the Backups page.")
        yes = box.addButton("Back up", QMessageBox.ButtonRole.AcceptRole)
        yes.setProperty("kind", "primary")
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(yes)
        never = QCheckBox("Don't ask again (change this on the Backups page)")
        box.setCheckBox(never)
        box.exec()
        if never.isChecked():
            self.state.ask_backup_on_open = False
        if box.clickedButton() is yes:
            self.pages["backups"].backup_now("When opened", auto=True)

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
            f"Works with Java Edition {SUPPORTED_RANGE}.<br><br>"
            "Worlds are backed up before every change and can be restored from the Backups page.<br><br>"
            f"{DISCLAIMER}<br><br>"
            f"<a href='{updates.REPO_URL}'>Source code, licence and third-party notices</a>")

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
        from .util import shutdown_pool
        shutdown_pool()
        ev.accept()
