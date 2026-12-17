"""Small building blocks used across the interface."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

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
    """A flat panel section: small uppercase title (optionally collapsible) and a body."""

    def __init__(self, title: str = "", collapsible: bool = False, expanded: bool = True, fill: bool = False,
                 margins=(10, 6, 10, 10)):
        super().__init__()
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.setSpacing(0)
        self.head_actions = QHBoxLayout()
        self.head_actions.setSpacing(2)
        if title:
            head = QHBoxLayout()
            head.setContentsMargins(margins[0] - 4 if collapsible else margins[0], 6, margins[2] - 4, 2)
            if collapsible:
                self.toggle = QToolButton()
                self.toggle.setObjectName("SectionToggle")
                self.toggle.setText(title.upper())
                self.toggle.setCheckable(True)
                self.toggle.setChecked(expanded)
                self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
                self.toggle.toggled.connect(self._toggled)
                head.addWidget(self.toggle)
            else:
                self.toggle = None
                head.addWidget(label(title.upper(), "SectionTitle"))
            head.addStretch(1)
            head.addLayout(self.head_actions)
            self.outer.addLayout(head)
        self.content = QWidget()
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(margins[0], margins[1], margins[2], margins[3])
        self.body.setSpacing(6)
        self.outer.addWidget(self.content, 1 if fill else 0)
        if not fill:
            self.outer.addStretch(0)
        if title and collapsible and not expanded:
            self.content.hide()

    def _toggled(self, on: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.content.setVisible(on)

    def add(self, w) -> None:
        if isinstance(w, QWidget):
            self.body.addWidget(w)
        else:
            self.body.addLayout(w)


# Older pages used "Card"; it is the same flat section now.
class Card(Section):
    def __init__(self, title: str = "", subtitle: str = "", parent=None, margins=(10, 6, 10, 10), fill: bool = False):
        super().__init__(title, fill=fill, margins=margins)
        if subtitle:
            self.body.addWidget(label(subtitle, "Muted", wrap=True))


class KeyValues(QWidget):
    """Two-column grid of label / value pairs."""

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(3)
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
    """A slim inline message with a coloured left edge."""
    action = Signal()

    def __init__(self, kind: str = "warning", text: str = "", action_text: str = ""):
        super().__init__()
        self.setObjectName("Note")
        self.setProperty("kind", kind)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 8, 6)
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


Banner = Note


class ProgressStrip(QWidget):
    cancel_clicked = Signal()

    def __init__(self):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.text = label("", "Muted")
        lay.addWidget(self.text)
        self.bar = QProgressBar()
        self.bar.setFixedHeight(6)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar, 1)
        self.cancel = button("Stop", kind="flat")
        self.cancel.clicked.connect(self.cancel_clicked)
        lay.addWidget(self.cancel)
        self.hide()

    def start(self, text: str, cancellable: bool = True) -> None:
        self.text.setText(text)
        self.bar.setRange(0, 0)
        self.cancel.setVisible(cancellable)
        self.show()

    def update_progress(self, done: int, total: int, text: str = "") -> None:
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
        if text:
            self.text.setText(text)

    def finish(self) -> None:
        self.hide()


def confirm(parent, title: str, text: str, ok_text: str = "Continue", danger: bool = False,
            detail: str = "") -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    box.setText(text)
    if detail:
        box.setInformativeText(detail)
    ok = box.addButton(ok_text, QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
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


class FormDialog(QDialog):
    def __init__(self, parent, title: str, ok_text: str = "OK"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 12, 14, 12)
        self.lay.setSpacing(8)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        okb = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        okb.setText(ok_text)
        okb.setProperty("kind", "primary")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def finish_layout(self) -> None:
        self.lay.addStretch(1)
        self.lay.addWidget(self.buttons)


def spacer_policy(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return w
