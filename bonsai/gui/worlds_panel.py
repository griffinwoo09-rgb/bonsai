"""Home screen: every world of an installation, with how much space each one takes."""
from __future__ import annotations

import os

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ..core import launchers
from ..core.world import folder_size, looks_like_world
from . import icons, theme
from .util import human_size, num, run_task, time_ago
from .widgets import button, error, label, tool_button

ROLE_ENTRY = Qt.ItemDataRole.UserRole + 1
GAME_MODES = {0: "Survival", 1: "Creative", 2: "Adventure", 3: "Spectator"}


class WorldDelegate(QStyledItemDelegate):
    """One world: icon, name, details, and its size with a bar relative to the biggest world."""

    def __init__(self, panel: "WorldsPanel"):
        super().__init__(panel)
        self.panel = panel
        self._icons: dict[str, QPixmap] = {}

    def sizeHint(self, option, index):
        return QSize(200, 68)

    def _icon(self, path: str | None) -> QPixmap | None:
        if not path:
            return None
        pm = self._icons.get(path)
        if pm is None:
            pm = QPixmap(path)
            if not pm.isNull():
                pm = pm.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self._icons[path] = pm
        return None if pm.isNull() else pm

    def paint(self, p, option, index):
        t = theme.current()
        e: launchers.WorldEntry = index.data(ROLE_ENTRY)
        r = option.rect.adjusted(2, 2, -4, -2)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        selected = option.state & QStyle.StateFlag.State_Selected
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.selection if selected else t.hover))
            p.drawRoundedRect(r, 6, 6)
        if option.state & QStyle.StateFlag.State_HasFocus:
            p.setPen(QColor(t.accent))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 6, 6)
        ir = QRect(r.x() + 10, r.y() + 8, 48, 48)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(ir), 5, 5)
        p.save()
        p.setClipPath(clip)
        p.fillRect(ir, QColor(t.field))
        pm = self._icon(e.icon)
        if pm is not None:
            p.drawPixmap(ir, pm)
        else:
            p.drawPixmap(ir.adjusted(12, 12, -12, -12), icons.pixmap("cube", t.faint, 24))
        p.restore()
        right = 170
        x = ir.right() + 15
        width = r.right() - right - x - 12
        f = QFont(option.font)
        f.setPointSizeF(11)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(QColor(t.text))
        name = p.fontMetrics().elidedText(e.name, Qt.TextElideMode.ElideRight, width)
        p.drawText(QRect(x, r.y() + 9, width, 22), Qt.AlignmentFlag.AlignVCenter, name)
        parts = []
        if e.error:
            parts.append(e.error)
        else:
            if e.version:
                parts.append(e.version)
            if e.game_type is not None:
                parts.append("Hardcore" if e.hardcore else GAME_MODES.get(e.game_type, "?"))
            parts.append(f"played {time_ago(e.last_played)}")
        p.setFont(option.font)
        p.setPen(QColor(t.warning if e.error else t.muted))
        sub = p.fontMetrics().elidedText(", ".join(parts), Qt.TextElideMode.ElideRight, width)
        p.drawText(QRect(x, r.y() + 32, width, 20), Qt.AlignmentFlag.AlignVCenter, sub)
        size = self.panel.sizes.get(e.path)
        sr = QRect(r.right() - right, r.y() + 12, right - 16, 20)
        p.setPen(QColor(t.text if size is not None else t.faint))
        p.drawText(sr, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   human_size(size) if size is not None else "measuring…")
        biggest = self.panel.biggest
        if size is not None and biggest:
            bar = QRectF(sr.x() + 20, r.y() + 40, sr.width() - 20, 5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.border))
            p.drawRoundedRect(bar, 2.5, 2.5)
            fill = max(5.0, bar.width() * size / biggest)
            p.setBrush(QColor(t.accent))
            p.drawRoundedRect(QRectF(bar.right() - fill, bar.y(), fill, bar.height()), 2.5, 2.5)
        p.restore()


class WorldsPanel(QWidget):
    open_requested = Signal(str)
    open_file_requested = Signal()

    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.state = state
        self.sizes: dict[str, int] = {}
        self.biggest = 0
        self._measuring = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 16)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(label("Worlds", "PageTitle"))
        head.addStretch(1)
        head.addWidget(button("Open NBT file…", kind="flat", slot=self.open_file_requested.emit))
        head.addWidget(button("Add folder…", "plus", slot=self.add_folder,
                              tip="A saves folder, game folder, instance or a single world"))
        lay.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.combo = QComboBox()
        self.combo.setAccessibleName("Installation")
        self.combo.setToolTip("Installation and game version")
        self.combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo.setMinimumContentsLength(16)
        self.combo.currentIndexChanged.connect(self._inst_changed)
        row.addWidget(self.combo, 3)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a world")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._fill)
        row.addWidget(self.filter, 2)
        self.sort = QComboBox()
        self.sort.setAccessibleName("Sort worlds")
        self.sort.addItems(["Last played", "Largest first", "Name"])
        self.sort.currentIndexChanged.connect(self._fill)
        row.addWidget(self.sort)
        row.addWidget(tool_button("refresh", "Scan for installations again", lambda: self.refresh()))
        self.more = tool_button("dots", "More")
        self.more.clicked.connect(self._more_menu)
        row.addWidget(self.more)
        lay.addLayout(row)
        self.list = QListWidget()
        self.list.setAccessibleName("Worlds")
        self.list.setItemDelegate(WorldDelegate(self))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setStyleSheet("QListWidget { border: none; }")
        self.list.itemClicked.connect(self._clicked)
        self.list.itemActivated.connect(self._clicked)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context)
        lay.addWidget(self.list, 1)
        self.empty = label("", "Muted", wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.empty, 1)
        self.summary = label("", "Muted")
        lay.addWidget(self.summary)
        self.installs: list[launchers.Installation] = []
        self._scanning = False
        state.world_modified.connect(self._world_modified)

    # -- sizes ----------------------------------------------------------------------
    def _measure_next(self) -> None:
        """Measure the worlds of the shown installation one after another, off the GUI thread."""
        inst = self.current()
        path = next((e.path for e in inst.worlds if e.path not in self.sizes), None) if inst else None
        if self._measuring or path is None:
            return
        self._measuring = True

        def done(size):
            self._measuring = False
            self.sizes[path] = size
            self._sizes_changed()
            self._measure_next()

        run_task(lambda _ctx: folder_size(path), on_done=done, on_error=lambda _m, _tb: done(0))

    def _sizes_changed(self) -> None:
        inst = self.current()
        worlds = inst.worlds if inst else []
        known = [self.sizes[e.path] for e in worlds if e.path in self.sizes]
        self.biggest = max(known, default=0)
        text = f"{num(len(worlds))} world{'s' if len(worlds) != 1 else ''}"
        text += f", {human_size(sum(known))} in total" if len(known) == len(worlds) else ", measuring sizes…"
        self.summary.setText(text if worlds else "")
        if self.sort.currentIndex() == 1:
            self._fill()
        else:
            self.list.viewport().update()

    def _world_modified(self, what: str) -> None:
        if what != "backups" and self.state.world is not None:
            key = os.path.normcase(self.state.world.path)
            self.sizes = {p: n for p, n in self.sizes.items() if os.path.normcase(p) != key}
            self._sizes_changed()
            self._measure_next()

    # -- scanning -------------------------------------------------------------------
    def refresh(self, select_key: str | None = None) -> None:
        if self._scanning:
            return
        self._scanning = True
        self._message("Looking for Minecraft installations…")
        custom = self.state.custom_folders()
        current = select_key or (self.current().key if self.current() else None)

        def work(ctx):
            return launchers.find_installations(custom)

        def done(installs):
            self._scanning = False
            self.installs = installs
            self.combo.blockSignals(True)
            self.combo.clear()
            for inst in installs:
                self.combo.addItem(inst.label, inst.key)
            self.combo.blockSignals(False)
            idx = self.combo.findData(current) if current else -1
            self.combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.sizes.clear()
            self._inst_changed()

        def fail(msg, tb):
            self._scanning = False
            self._message(f"The scan failed: {msg}")

        run_task(work, on_done=done, on_error=fail)

    def current(self) -> launchers.Installation | None:
        i = self.combo.currentIndex()
        return self.installs[i] if 0 <= i < len(self.installs) else None

    def _inst_changed(self, *_a) -> None:
        self._fill()
        self._sizes_changed()
        self._measure_next()

    def _message(self, text: str) -> None:
        self.empty.setText(text)
        self.empty.setVisible(bool(text))
        self.list.setVisible(not text)

    def _fill(self, *_a) -> None:
        self.list.clear()
        inst = self.current()
        if inst is None:
            self._message("" if self._scanning else "No Minecraft worlds were found on this computer.\n"
                                                    "Use “Add folder” to choose where your worlds are.")
            return
        text = self.filter.text().strip().lower()
        open_path = os.path.normcase(self.state.world.path) if self.state.world else None
        worlds = list(inst.worlds)  # already newest first
        if self.sort.currentIndex() == 1:
            worlds.sort(key=lambda e: self.sizes.get(e.path, -1), reverse=True)
        elif self.sort.currentIndex() == 2:
            worlds.sort(key=lambda e: e.name.lower())
        for e in worlds:
            if text and text not in e.name.lower() and text not in os.path.basename(e.path).lower():
                continue
            it = QListWidgetItem()
            it.setData(ROLE_ENTRY, e)
            it.setToolTip(e.path)
            self.list.addItem(it)
            if open_path and os.path.normcase(e.path) == open_path:
                it.setSelected(True)
        self._message("" if self.list.count() else f"No world matches “{self.filter.text().strip()}”." if text
                      else "There are no worlds here yet.")

    # -- actions ----------------------------------------------------------------------
    def _clicked(self, item: QListWidgetItem) -> None:
        self.open_requested.emit(item.data(ROLE_ENTRY).path)

    def add_folder(self) -> None:
        start = self.current().saves if self.current() else os.path.expanduser("~")
        path = QFileDialog.getExistingDirectory(self, "Choose a saves folder, game folder, instance or world", start)
        if not path:
            return
        if looks_like_world(path) and os.path.isfile(os.path.join(path, "level.dat")):
            self.open_requested.emit(path)
            return
        saves = launchers.resolve_saves(path)
        if saves is None:
            error(self, "No worlds found", "That folder doesn't contain Minecraft worlds or a saves folder.")
            return
        self.state.add_custom_folder(path)
        self.refresh(select_key=None)
        self.state.status.emit(f"Added {saves}")

    def _more_menu(self) -> None:
        m = QMenu(self)
        inst = self.current()
        a = m.addAction("Open saves folder in Explorer")
        a.setEnabled(inst is not None)
        a.triggered.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(inst.saves)))
        if inst is not None and inst.custom:
            m.addAction("Remove this folder from the list").triggered.connect(self._remove_custom)
        m.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def _remove_custom(self) -> None:
        inst = self.current()
        for folder in self.state.custom_folders():
            if launchers.resolve_saves(folder) == inst.saves:
                self.state.remove_custom_folder(folder)
        self.refresh()

    def _context(self, pos) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return
        e = item.data(ROLE_ENTRY)
        m = QMenu(self)
        m.addAction("Open").triggered.connect(lambda: self.open_requested.emit(e.path))
        m.addAction("Show in Explorer").triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(e.path)))
        m.exec(self.list.viewport().mapToGlobal(pos))

    def mark_open(self) -> None:
        self._fill()
