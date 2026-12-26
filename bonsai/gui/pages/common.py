"""Base class for tab pages: a scrollable panel that follows the open world."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ..state import AppState
from ..widgets import label


class Page(QWidget):
    def __init__(self, state: AppState, title: str, scroll: bool = True):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        inner = QWidget()
        inner.setObjectName("Page")
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(10, 12, 10, 14)
        self.lay.setSpacing(8)
        self.toolbar = QHBoxLayout()
        self.toolbar.setContentsMargins(18, 4, 18, 4)
        self.toolbar.setSpacing(8)
        self.toolbar.addWidget(label(title, "PageTitle"))
        self.toolbar.addStretch(1)
        self.lay.addLayout(self.toolbar)
        if scroll:
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setWidget(inner)
            sa.setFrameShape(QScrollArea.Shape.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            outer.addWidget(sa)
        else:
            outer.addWidget(inner)
        state.world_changed.connect(lambda w: self.on_world(w))
        state.world_modified.connect(lambda what: self.on_modified(what))

    def add_action(self, w: QWidget) -> None:
        self.toolbar.addWidget(w)

    @property
    def world(self):
        return self.state.world

    def on_world(self, world) -> None:
        pass

    def on_modified(self, what: str) -> None:
        pass

    def activated(self) -> None:
        pass
