"""Left panel: installation (version) switcher and the worlds it contains."""
from __future__ import annotations

import os

from PySide6.QtCore import QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ..core import launchers
from ..core.world import looks_like_world
from . import icons, theme
from .util import run_task, time_ago
from .widgets import error, label, tool_button

ROLE_ENTRY = Qt.ItemDataRole.UserRole + 1
GAME_MODES = {0: "Survival", 1: "Creative", 2: "Adventure", 3: "Spectator"}


class WorldDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._icons: dict[str, QPixmap] = {}

    def sizeHint(self, option, index):
        return QSize(200, 42)

    def _icon(self, path: str | None) -> QPixmap | None:
        if not path:
            return None
        pm = self._icons.get(path)
        if pm is None:
            pm = QPixmap(path)
            if not pm.isNull():
                pm = pm.scaled(30, 30, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self._icons[path] = pm
        return None if pm.isNull() else pm

    def paint(self, p, option, index):
        t = theme.current()
        e: launchers.WorldEntry = index.data(ROLE_ENTRY)
        r = option.rect
        p.save()
        if option.state & QStyle.StateFlag.State_Selected:
            p.fillRect(r, QColor(t.selection))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            p.fillRect(r, QColor(t.hover))
        pm = self._icon(e.icon)
        ir = QRect(r.x() + 8, r.y() + 6, 30, 30)
        if pm is not None:
            p.drawPixmap(ir.x(), ir.y(), pm)
        else:
            p.fillRect(ir, QColor(t.field))
        x = ir.right() + 9
        f = QFont(option.font)
        p.setFont(f)
        p.setPen(QColor(t.text))
        fm = p.fontMetrics()
        name = fm.elidedText(e.name, Qt.TextElideMode.ElideRight, r.right() - x - 6)
        p.drawText(QRect(x, r.y() + 5, r.right() - x - 6, 16), Qt.AlignmentFlag.AlignVCenter, name)
        parts = []
        if e.error:
            parts.append(e.error)
        else:
            if e.version:
                parts.append(e.version)
            if e.game_type is not None:
                parts.append("Hardcore" if e.hardcore else GAME_MODES.get(e.game_type, "?"))
            parts.append(time_ago(e.last_played))
        f2 = QFont(option.font)
        f2.setPointSizeF(8)
        p.setFont(f2)
        p.setPen(QColor(t.warning if e.error else t.muted))
        sub = p.fontMetrics().elidedText("  ·  ".join(parts), Qt.TextElideMode.ElideRight, r.right() - x - 6)
        p.drawText(QRect(x, r.y() + 21, r.right() - x - 6, 15), Qt.AlignmentFlag.AlignVCenter, sub)
        p.restore()


class ElidedLabel(QLabel):
    """Single-line label that shortens long paths in the middle."""

    def __init__(self):
        super().__init__()
        self._full = ""
        self.setMinimumWidth(10)

    def setText(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._update()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._update()

    def _update(self) -> None:
        m = self.contentsMargins()
        width = max(10, self.width() - m.left() - m.right())
        super().setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, width))


class WorldsPanel(QWidget):
    open_requested = Signal(str)

    def __init__(self, state):
        super().__init__()
        self.setObjectName("Panel")
        self.state = state
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(10, 8, 6, 4)
        head.addWidget(label("WORLDS", "SectionTitle"))
        head.addStretch(1)
        head.addWidget(tool_button("plus", "Add a folder (saves folder, game folder, instance or a single world)",
                                   self.add_folder))
        head.addWidget(tool_button("refresh", "Scan for installations again", self.refresh))
        self.more = tool_button("dots", "More")
        self.more.clicked.connect(self._more_menu)
        head.addWidget(self.more)
        lay.addLayout(head)
        box = QVBoxLayout()
        box.setContentsMargins(8, 2, 8, 6)
        box.setSpacing(5)
        self.combo = QComboBox()
        self.combo.setToolTip("Installation / game version")
        self.combo.currentIndexChanged.connect(self._inst_changed)
        box.addWidget(self.combo)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._fill)
        box.addWidget(self.filter)
        lay.addLayout(box)
        self.list = QListWidget()
        self.list.setItemDelegate(WorldDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setStyleSheet("QListWidget { border: none; border-top: 1px solid %s; }" % theme.current().border)
        self.list.itemClicked.connect(self._clicked)
        self.list.itemActivated.connect(self._clicked)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context)
        lay.addWidget(self.list, 1)
        self.path_label = ElidedLabel()
        self.path_label.setObjectName("Faint")
        self.path_label.setContentsMargins(10, 4, 10, 6)
        lay.addWidget(self.path_label)
        self.setMinimumWidth(190)
        self.setMaximumWidth(420)
        self.installs: list[launchers.Installation] = []
        self._scanning = False

    # -- scanning -------------------------------------------------------------------
    def refresh(self, select_key: str | None = None) -> None:
        if self._scanning:
            return
        self._scanning = True
        self.path_label.setText("Looking for Minecraft installations…")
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
            self._inst_changed()
            if not installs:
                self.path_label.setText("No Minecraft installations found. Use + to add a saves folder.")

        def fail(msg, tb):
            self._scanning = False
            self.path_label.setText(f"Scan failed: {msg}")

        run_task(work, on_done=done, on_error=fail)

    def current(self) -> launchers.Installation | None:
        i = self.combo.currentIndex()
        return self.installs[i] if 0 <= i < len(self.installs) else None

    def _inst_changed(self, *_a) -> None:
        inst = self.current()
        self.path_label.setText(inst.saves if inst else "")
        self._fill()

    def _fill(self, *_a) -> None:
        self.list.clear()
        inst = self.current()
        if inst is None:
            return
        text = self.filter.text().strip().lower()
        open_path = os.path.normcase(self.state.world.path) if self.state.world else None
        for e in inst.worlds:
            if text and text not in e.name.lower() and text not in os.path.basename(e.path).lower():
                continue
            it = QListWidgetItem()
            it.setData(ROLE_ENTRY, e)
            it.setToolTip(e.path)
            self.list.addItem(it)
            if open_path and os.path.normcase(e.path) == open_path:
                it.setSelected(True)

    # -- actions ----------------------------------------------------------------------
    def _clicked(self, item: QListWidgetItem) -> None:
        e = item.data(ROLE_ENTRY)
        if self.state.world is None or os.path.normcase(self.state.world.path) != os.path.normcase(e.path):
            self.open_requested.emit(e.path)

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
