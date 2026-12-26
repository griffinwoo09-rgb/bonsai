"""Tools page: entity cleaner, block statistics, biomes, block replacement, housekeeping."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QCompleter, QHBoxLayout,
                               QHeaderView, QRadioButton, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QWidget)

from ...core import edits, render
from ..util import num
from ..widgets import Section, Segments, button, confirm, error, hline, label
from .common import Page


def _combo(items: list[str]) -> QComboBox:
    c = QComboBox()
    c.setEditable(True)
    c.addItems(items)
    comp = QCompleter(items, c)
    comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    comp.setFilterMode(Qt.MatchFlag.MatchContains)
    c.setCompleter(comp)
    c.setMinimumWidth(150)
    return c


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    t.verticalHeader().setDefaultSectionSize(30)
    t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    for c in range(1, len(headers)):
        t.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    t.setMinimumHeight(200)
    return t


def _left(w: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addWidget(w)
    row.addStretch(1)
    return row


class ToolsPage(Page):
    def __init__(self, state):
        super().__init__(state, "Tools")
        scope = QHBoxLayout()
        scope.setContentsMargins(18, 4, 18, 4)
        scope.setSpacing(12)
        scope.addWidget(label("Dimension"))
        self.dim = QComboBox()
        self.dim.setMinimumWidth(160)
        self.dim.currentIndexChanged.connect(self._scope_changed)
        scope.addWidget(self.dim)
        self.r_all = QRadioButton("Whole dimension")
        self.r_sel = QRadioButton("Selected on the map")
        self.r_all.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.r_all)
        grp.addButton(self.r_sel)
        scope.addWidget(self.r_all)
        scope.addWidget(self.r_sel)
        scope.addStretch(1)
        self.lay.addLayout(scope)

        stack = QStackedWidget()
        self.tasks = Segments(stack, ["Entities", "Count blocks", "Replace blocks", "Biomes", "Clean up"])
        self.tasks.setContentsMargins(14, 0, 14, 0)
        self.lay.addWidget(self.tasks)
        self.lay.addWidget(hline())
        self.lay.addWidget(stack, 1)
        table = render.color_table()

        ent = Section(fill=True)
        ent.add(label("Count what lives in this area, then tick the types to remove.", "Muted", wrap=True))
        er = QHBoxLayout()
        self.b_scan = button("Count", slot=self.scan_entities)
        er.addWidget(self.b_scan)
        self.keep_named = QCheckBox("Keep named")
        self.keep_named.setChecked(True)
        self.keep_tamed = QCheckBox("Keep pets")
        self.keep_tamed.setChecked(True)
        self.legacy_ents = QCheckBox("Include old chunks")
        self.legacy_ents.setToolTip("Also look for entities in chunks last saved before Minecraft 1.17 (slower)")
        for w in (self.keep_named, self.keep_tamed, self.legacy_ents):
            er.addWidget(w)
        er.addStretch(1)
        ent.add(er)
        self.ent_table = _table(["Entity", "Count"])
        ent.add(self.ent_table)
        self.b_remove_ent = button("Remove ticked types", kind="danger", slot=self.remove_entities)
        self.b_remove_ent.setEnabled(False)
        ent.add(_left(self.b_remove_ent))
        stack.addWidget(ent)

        stats = Section(fill=True)
        stats.add(label("See which blocks this area is made of.", "Muted"))
        sr = QHBoxLayout()
        self.b_stats = button("Count", slot=self.count_blocks)
        sr.addWidget(self.b_stats)
        self.c_air = QCheckBox("Include air")
        sr.addWidget(self.c_air)
        sr.addStretch(1)
        stats.add(sr)
        self.stats_table = _table(["Block", "Count", "%"])
        self.stats_table.setSortingEnabled(True)
        stats.add(self.stats_table)
        stack.addWidget(stats)

        bio = Section()
        self.r_set = QRadioButton("Set the whole area to")
        self.r_rep = QRadioButton("Replace")
        self.r_set.setChecked(True)
        bg = QButtonGroup(self)
        bg.addButton(self.r_set)
        bg.addButton(self.r_rep)
        b1 = QHBoxLayout()
        b1.addWidget(self.r_set)
        self.bio_to = _combo(table.biome_ids())
        self.bio_to.setCurrentText("minecraft:plains")
        b1.addWidget(self.bio_to, 1)
        bio.add(b1)
        b2 = QHBoxLayout()
        b2.addWidget(self.r_rep)
        self.bio_from = _combo(table.biome_ids())
        self.bio_from.setCurrentText("minecraft:desert")
        b2.addWidget(self.bio_from, 1)
        b2.addWidget(label("with"))
        self.bio_to2 = _combo(table.biome_ids())
        self.bio_to2.setCurrentText("minecraft:plains")
        b2.addWidget(self.bio_to2, 1)
        bio.add(b2)
        self.b_bio = button("Apply", kind="primary", slot=self.apply_biome)
        b3 = QHBoxLayout()
        b3.addWidget(label("You can also type a modded biome's id.", "Faint"), 1)
        b3.addWidget(self.b_bio)
        bio.add(b3)

        blk = Section()
        blk.add(label("Swap one kind of block for another.", "Muted"))
        k1 = QHBoxLayout()
        k1.addWidget(label("Find"))
        self.blk_from = _combo(table.block_ids())
        self.blk_from.setCurrentText("")
        self.blk_from.lineEdit().setPlaceholderText("minecraft:stone (any state)")
        k1.addWidget(self.blk_from, 1)
        blk.add(k1)
        k2 = QHBoxLayout()
        k2.addWidget(label("With"))
        self.blk_to = _combo(table.block_ids())
        self.blk_to.setCurrentText("")
        self.blk_to.lineEdit().setPlaceholderText("minecraft:oak_log[axis=x]")
        k2.addWidget(self.blk_to, 1)
        blk.add(k2)
        k3 = QHBoxLayout()
        k3.addWidget(label("Contents of replaced chests and other containers are removed.", "Faint",
                           wrap=True), 1)
        self.b_blk = button("Replace", kind="primary", slot=self.apply_blocks)
        k3.addWidget(self.b_blk)
        blk.add(k3)
        house = Section()
        house.add(label("Empty region files hold no chunks and are safe to remove. Minecraft sometimes leaves "
                        "them behind.", "Muted", wrap=True))
        self.b_empty = button("Remove empty region files", slot=self.remove_empty)
        house.add(_left(self.b_empty))
        for w in (blk, bio, house):
            w.setMaximumWidth(720)
            stack.addWidget(w)

    def show_entities(self, dim_id: str) -> None:
        """Entity cleaning, limited to what is selected on the map."""
        self.dim.setCurrentIndex(self.dim.findData(dim_id))
        self._scope_changed()
        self.r_sel.setChecked(True)
        self.tasks.show_index(0)
        self.scan_entities()

    # -- scope -----------------------------------------------------------------------------
    def on_world(self, world) -> None:
        self.dim.blockSignals(True)
        self.dim.clear()
        if world:
            for d in world.dimensions:
                self.dim.addItem(d.label, d.id)
            old = 0 < world.data_version < 2730
            self.legacy_ents.setChecked(old)
            self.legacy_ents.setVisible(old)  # only old worlds can have entities inside terrain chunks
        self.dim.blockSignals(False)
        self.ent_table.setRowCount(0)
        self.stats_table.setRowCount(0)
        self.b_remove_ent.setEnabled(False)
        self._scope_changed()

    def on_modified(self, what: str) -> None:
        if what == "all":
            self.on_world(self.world)

    def activated(self) -> None:
        self._scope_changed()

    def _scope_changed(self, *_a) -> None:
        d = self.dimension()
        sel = self.state.map_selection.get(d.id, set()) if d else set()
        self.r_sel.setText(f"Selected on the map ({num(len(sel))})")
        self.r_sel.setEnabled(bool(sel))
        if not sel and self.r_sel.isChecked():
            self.r_all.setChecked(True)

    def dimension(self):
        w = self.world
        return w.dimension(self.dim.currentData()) if w is not None and self.dim.currentIndex() >= 0 else None

    def chunks(self):
        d = self.dimension()
        if d is None or not self.r_sel.isChecked():
            return None
        return set(self.state.map_selection.get(d.id, set()))

    def _scope_text(self) -> str:
        d, c = self.dimension(), self.chunks()
        return f"{num(len(c))} selected chunks of {d.label}" if c is not None else f"all of {d.label}"

    def _report(self, rep: edits.EditReport, what: str) -> None:
        d = self.dimension()
        if d is not None:
            self.state.world_modified.emit(f"regions:{d.id}")
        msg = f"{what}: {num(rep.items)} in {num(rep.chunks_changed)} chunks ({rep.files_rewritten} files)"
        if rep.stopped:
            msg += " – stopped early"
        self.state.status.emit(msg)
        if rep.problems:
            error(self, "Finished with notes", msg, "\n".join(rep.problems[:200]))

    # -- entities ------------------------------------------------------------------------
    def scan_entities(self) -> None:
        d = self.dimension()
        if d is None:
            return
        chunks, legacy = self.chunks(), self.legacy_ents.isChecked()

        def work(ctx):
            return edits.count_entities(d, chunks, progress=lambda a, b: ctx.progress(a, b, "Counting entities"),
                                        cancelled=ctx.cancelled, include_legacy=legacy)

        def done(counter):
            self.ent_table.setRowCount(0)
            for r, (eid, n) in enumerate(counter.most_common()):
                self.ent_table.insertRow(r)
                it = QTableWidgetItem(eid)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if eid in ("minecraft:item", "minecraft:experience_orb",
                                                                   "minecraft:arrow") else Qt.CheckState.Unchecked)
                self.ent_table.setItem(r, 0, it)
                c = QTableWidgetItem()
                c.setData(Qt.ItemDataRole.DisplayRole, n)
                self.ent_table.setItem(r, 1, c)
            self.b_remove_ent.setEnabled(bool(counter))
            self.state.status.emit(f"{num(sum(counter.values()))} entities of {len(counter)} types in "
                                   f"{self._scope_text()}")

        self.state.run("Counting entities", work, done, lambda m, tb: error(self, "Count failed", m, tb))

    def remove_entities(self) -> None:
        if self.dimension() is None:
            return
        ids = [self.ent_table.item(r, 0).text() for r in range(self.ent_table.rowCount())
               if self.ent_table.item(r, 0).checkState() == Qt.CheckState.Checked]
        if not ids:
            error(self, "Nothing ticked", "Tick the entity types to remove.")
            return
        shown = ", ".join(i.split(":")[-1] for i in ids[:8]) + ("…" if len(ids) > 8 else "")
        if not confirm(self, "Remove entities", f"Remove all {shown} in {self._scope_text()}?", "Remove",
                       danger=True):
            return
        w, d, chunks = self.world, self.dimension(), self.chunks()
        kn, kt, legacy = self.keep_named.isChecked(), self.keep_tamed.isChecked(), self.legacy_ents.isChecked()

        def work(ctx):
            return edits.remove_entities(w, d, ids, chunks, kn, kt, None,
                                         progress=lambda a, b: ctx.progress(a, b, "Removing entities"),
                                         cancelled=ctx.cancelled, include_legacy=legacy)

        self.state.change(self, "Remove entities", work=work,
                          on_done=lambda rep, _z: (self._report(rep, "Entities removed"), self.scan_entities()))

    # -- blocks -------------------------------------------------------------------------------
    def count_blocks(self) -> None:
        d = self.dimension()
        if d is None:
            return
        chunks, include_air = self.chunks(), self.c_air.isChecked()

        def work(ctx):
            return edits.block_statistics(d, chunks, progress=lambda a, b: ctx.progress(a, b, "Counting blocks"),
                                          cancelled=ctx.cancelled)

        def done(res):
            counter, scanned = res
            if not include_air:
                for a in ("minecraft:air", "minecraft:cave_air", "minecraft:void_air"):
                    counter.pop(a, None)
            total = sum(counter.values()) or 1
            self.stats_table.setSortingEnabled(False)
            self.stats_table.setRowCount(0)
            for r, (bid, n) in enumerate(counter.most_common(500)):
                self.stats_table.insertRow(r)
                self.stats_table.setItem(r, 0, QTableWidgetItem(bid))
                c = QTableWidgetItem()
                c.setData(Qt.ItemDataRole.DisplayRole, n)
                self.stats_table.setItem(r, 1, c)
                p = QTableWidgetItem()
                p.setData(Qt.ItemDataRole.DisplayRole, round(n / total * 100, 3))
                self.stats_table.setItem(r, 2, p)
            self.stats_table.setSortingEnabled(True)
            self.stats_table.sortItems(1, Qt.SortOrder.DescendingOrder)
            self.state.status.emit(f"Counted {num(sum(counter.values()))} blocks in {num(scanned)} chunks")

        self.state.run("Counting blocks", work, done, lambda m, tb: error(self, "Count failed", m, tb))

    def apply_blocks(self) -> None:
        d = self.dimension()
        if d is None:
            return
        src, dst = self.blk_from.currentText().strip(), self.blk_to.currentText().strip()
        try:
            if not src or "[" in src:
                raise ValueError("Enter the block to find without properties, e.g. minecraft:stone")
            edits.parse_state(src)
            edits.parse_state(dst)
        except ValueError as exc:
            error(self, "Invalid block", str(exc))
            return
        if not confirm(self, "Replace blocks", f"Replace every {src} with {dst} in {self._scope_text()}?",
                       "Replace", danger=True):
            return
        w, chunks = self.world, self.chunks()

        def work(ctx):
            return edits.replace_blocks(w, d, src, dst, chunks, None,
                                        progress=lambda a, b: ctx.progress(a, b, "Replacing blocks"),
                                        cancelled=ctx.cancelled)

        self.state.change(self, "Replace blocks", work=work,
                          on_done=lambda rep, _z: self._report(rep, "Blocks replaced"))

    # -- biomes ----------------------------------------------------------------------------------
    def apply_biome(self) -> None:
        d = self.dimension()
        if d is None:
            return
        w, chunks = self.world, self.chunks()
        if self.r_set.isChecked():
            target = self.bio_to.currentText().strip()
            if not target or target.endswith(":"):
                error(self, "Invalid biome", "Choose a biome.")
                return
            if not confirm(self, "Set biome", f"Set {self._scope_text()} to {target}?", "Set biome",
                           danger=chunks is None):
                return

            def work(ctx):
                return edits.set_biome(w, d, chunks, target, None,
                                       progress=lambda a, b: ctx.progress(a, b, "Changing biomes"),
                                       cancelled=ctx.cancelled)
        else:
            a, b = self.bio_from.currentText().strip(), self.bio_to2.currentText().strip()
            if not a or not b or a == b:
                error(self, "Invalid biomes", "Choose two different biomes.")
                return
            if not confirm(self, "Replace biome", f"Replace {a} with {b} in {self._scope_text()}?", "Replace"):
                return

            def work(ctx):
                return edits.replace_biome(w, d, a, b, chunks, None,
                                           progress=lambda x, y: ctx.progress(x, y, "Changing biomes"),
                                           cancelled=ctx.cancelled)
        self.state.change(self, "Change biomes", work=work,
                          on_done=lambda rep, _z: self._report(rep, "Biome sections changed"))

    def remove_empty(self) -> None:
        w, d = self.world, self.dimension()
        if d is None:
            return

        def done(n, _z):
            self.state.status.emit(f"Removed {n} empty region file{'s' if n != 1 else ''}")
            if n:
                self.state.world_modified.emit(f"regions:{d.id}")

        self.state.change(self, "Remove empty region files", work=lambda ctx: edits.remove_empty_region_files(w, d),
                          on_done=done)
