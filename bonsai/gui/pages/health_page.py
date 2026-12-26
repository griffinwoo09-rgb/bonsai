"""Health page: one scan of the whole world, with a next step beside every finding."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from ...core import health
from ..util import num, pool_map
from ..widgets import button, confirm, error, label
from .common import Page

# kind -> (title for one, title for many, what it means, fix button)
TEXT = {
    "unreadable": ("unreadable chunk", "unreadable chunks",
                   "Minecraft can't load these. Deleting them lets the land grow back from the seed, but anything "
                   "built there is gone unless a backup still has it.", "Delete chunks"),
    "unreadable_entities": ("chunk with unreadable entities", "chunks with unreadable entities",
                            "The land is fine, but the mobs, item frames and similar things stored there can't be "
                            "read.", "Delete entity data"),
    "crowded": ("overcrowded chunk", "overcrowded chunks",
                f"{health.CROWDED} or more entities in one chunk can cause lag.", ""),
    "orphans": ("chunk with leftover data", "chunks with leftover data",
                "Entities or points of interest are stored where the terrain no longer exists.", "Remove leftovers"),
    "empty": ("empty region file", "empty region files", "These files hold no chunks.", "Remove files"),
}
ORDER = list(TEXT)


class HealthPage(Page):
    def __init__(self, state):
        super().__init__(state, "Health")
        self.b_scan = button("Check this world", kind="primary", slot=self.scan)
        self.add_action(self.b_scan)
        self.summary = label("", "Muted", wrap=True)
        self.summary.setContentsMargins(18, 0, 18, 6)
        self.lay.addWidget(self.summary)
        self.results = QVBoxLayout()
        self.results.setContentsMargins(18, 0, 18, 0)
        self.results.setSpacing(10)
        self.lay.addLayout(self.results)
        self.lay.addStretch(1)
        self._reset()

    def on_world(self, world) -> None:
        self._reset()

    def on_modified(self, what: str) -> None:
        if what == "all" or what.startswith("regions:"):
            self._reset("The world has changed since the last check.")

    def _reset(self, text: str = "Looks for damaged chunks, leftover files and places with too many entities. "
                                 "Checking changes nothing.") -> None:
        while self.results.count():
            self.results.takeAt(0).widget().deleteLater()
        self.summary.setText(text)

    def scan(self) -> None:
        w = self.world
        if w is None:
            return
        self.b_scan.setEnabled(False)
        self._reset("Checking…")

        def work(ctx):
            return health.check_world(w, map_fn=pool_map, cancelled=ctx.cancelled,
                                      progress=lambda d, t: ctx.progress(d, t, "Checking the world"))

        def done(found):
            self.b_scan.setEnabled(True)
            if w is self.world:
                self._show(found)

        def failed(msg, tb):
            self.b_scan.setEnabled(True)
            self._reset()
            if msg != "cancelled":
                error(self, "The check failed", msg, tb)

        self.state.run("Checking the world", work, done, failed)

    def _show(self, found: list[health.Finding]) -> None:
        self._reset("No problems found. Every chunk can be read." if not found else
                    f"{len(found)} thing{'s' if len(found) != 1 else ''} to look at.")
        for f in sorted(found, key=lambda f: ORDER.index(f.kind)):
            self.results.addWidget(self._row(f))

    def _row(self, f: health.Finding) -> QFrame:
        one, many, meaning, fix_text = TEXT[f.kind]
        box = QFrame()
        box.setObjectName("Note")
        box.setProperty("kind", "danger" if f.kind.startswith("unreadable") else "info")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(18, 14, 14, 14)
        lay.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(label(f"{num(f.count)} {one if f.count == 1 else many} in {f.dim_label}", "SectionTitle",
                              wrap=True))
        detail = label(f"{meaning} {f.detail}" if f.kind == "crowded" else meaning, "Muted", wrap=True)
        if f.kind.startswith("unreadable"):
            detail.setToolTip(f.detail)
        words.addWidget(detail)
        lay.addLayout(words, 1)
        top = Qt.AlignmentFlag.AlignTop
        if f.chunks:
            lay.addWidget(button("Show on map", slot=lambda: self._show_on_map(f)), 0, top)
        if fix_text:
            lay.addWidget(button(fix_text, kind="danger", slot=lambda: self._fix(f, fix_text)), 0, top)
        else:
            lay.addWidget(button("Choose what to remove", slot=lambda: self._open_tools(f)), 0, top)
        return box

    def _show_on_map(self, f: health.Finding) -> None:
        self.state.navigate.emit("map")
        self.window().pages["map"].show_chunks(f.dim_id, f.chunks)

    def _open_tools(self, f: health.Finding) -> None:
        self._show_on_map(f)
        self.state.navigate.emit("tools")
        self.window().pages["tools"].show_entities(f.dim_id)

    def _fix(self, f: health.Finding, fix_text: str) -> None:
        w = self.world
        if w is None:
            return
        one, many, meaning, _fix = TEXT[f.kind]
        undo = ("The whole world is zipped first, so this can be undone from the Backups page."
                if self.state.auto_backup else "Automatic backups are OFF - this cannot be undone.")
        if not confirm(self, fix_text, f"{fix_text} for {num(f.count)} {one if f.count == 1 else many} in "
                                       f"{f.dim_label}?", fix_text, danger=True, detail=f"{meaning}\n\n{undo}"):
            return

        def work(ctx):
            return health.fix(w, f, cancelled=ctx.cancelled,
                              progress=lambda d, t: ctx.progress(d, t, "Cleaning up"))

        def done(problems, _zip):
            self.state.world_modified.emit(f"regions:{f.dim_id}")
            if problems:
                error(self, "Finished with problems", "Some of it could not be fixed.", "\n".join(problems[:200]))
            self.scan()

        self.state.change(self, fix_text, work=work, on_done=done)
