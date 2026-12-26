"""Small building blocks used across the interface."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QAbstractSpinBox, QButtonGroup, QDialog, QDialogButtonBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons, theme


def button(text: str = "", icon: str | None = None, kind: str = "", tip: str = "", slot=None,
           icon_color: str | None = None) -> QPushButton:
    b = QPushButton(text.replace("&", "&&"))
    if icon:
        b.setIcon(icons.icon(icon, icon_color or theme.current().text))
        b.setIconSize(QSize(14, 14))
    if kind:
        b.setProperty("kind", kind)
    if tip:
        b.setToolTip(tip)
    if slot:
        b.clicked.connect(slot)
    return b


def tool_button(icon: str, tip: str, slot=None, checkable: bool = False) -> QToolButton:
    b = QToolButton()
    b.setIcon(icons.icon(icon, theme.current().muted))
    b.setIconSize(QSize(16, 16))
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setAutoRaise(True)
    if slot:
        b.clicked.connect(slot)
    return b


def label(text: str = "", obj: str = "", wrap: bool = False, selectable: bool = False) -> QLabel:
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    if selectable:
        lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lb


def hline() -> QFrame:
    f = QFrame()
    f.setObjectName("Line")
    return f


class Section(QWidget):
    """A flat panel section: a title and a body."""

    def __init__(self, title: str = "", fill: bool = False, margins=(18, 8, 18, 16)):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        if title:
            head = label(title, "SectionTitle")
            head.setContentsMargins(margins[0], 14, margins[2], 2)
            outer.addWidget(head)
        content = QWidget()
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(10)
        outer.addWidget(content, 1 if fill else 0)
        if not fill:
            outer.addStretch(1)

    def add(self, w) -> None:
        if isinstance(w, QWidget):
            self.body.addWidget(w)
        else:
            self.body.addLayout(w)


class KeyValues(QWidget):
    """Two-column grid of label / value pairs."""

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(24)
        self.grid.setVerticalSpacing(8)
        self.grid.setColumnStretch(1, 1)

    def set_rows(self, rows: list[tuple[str, str]]) -> None:
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for r, (k, v) in enumerate(rows):
            self.grid.addWidget(label(k, "Muted"), r, 0, Qt.AlignmentFlag.AlignTop)
            vl = label(v, wrap=True, selectable=True)
            self.grid.addWidget(vl, r, 1)


class Note(QFrame):
    """An inline message; warnings and errors get a coloured outline."""
    action = Signal()

    def __init__(self, kind: str = "warning", text: str = "", action_text: str = ""):
        super().__init__()
        self.setObjectName("Note")
        self.setProperty("kind", kind)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        self.text = label(text, wrap=True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.text, 1)
        self.btn = None
        if action_text:
            self.btn = button(action_text)
            self.btn.clicked.connect(self.action)
            lay.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignTop)

    def set_text(self, text: str) -> None:
        self.text.setText(text)


def confirm(parent, title: str, text: str, ok_text: str = "Continue", danger: bool = False,
            detail: str = "") -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    box.setText(text)
    if detail:
        box.setInformativeText(detail)
    ok = box.addButton(ok_text, QMessageBox.ButtonRole.AcceptRole)
    ok.setProperty("kind", "danger-solid" if danger else "primary")
    cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    if danger:
        box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is ok


def error(parent, title: str, text: str, detail: str = "") -> None:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Critical)
    box.setText(text)
    if detail:
        box.setDetailedText(detail)
    box.exec()


def info(parent, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


def pad_numbers(root: QWidget) -> None:
    """Qt style sheets can't pad the text of a spin box, so do it on the field inside."""
    for box in root.findChildren(QAbstractSpinBox):
        box.lineEdit().setTextMargins(5, 0, 0, 0)


class FormDialog(QDialog):
    def __init__(self, parent, title: str, ok_text: str = "OK"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 18, 20, 16)
        self.lay.setSpacing(12)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        okb = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        okb.setText(ok_text)
        okb.setProperty("kind", "primary")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def finish_layout(self) -> None:
        pad_numbers(self)
        self.lay.addStretch(1)
        self.lay.addWidget(self.buttons)


class Segments(QWidget):
    """A row of mutually exclusive buttons that switches the pages of a stack."""

    def __init__(self, stack: QStackedWidget, titles: list[str]):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, text in enumerate(titles):
            b = button(text, kind="segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.group.addButton(b, i)
            lay.addWidget(b)
        lay.addStretch(1)
        self.group.idClicked.connect(stack.setCurrentIndex)
        self.stack = stack

    def show_index(self, i: int) -> None:
        self.group.button(i).setChecked(True)
        self.stack.setCurrentIndex(i)
