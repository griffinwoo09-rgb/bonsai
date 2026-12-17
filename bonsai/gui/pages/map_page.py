"""Map workspace: browse every dimension, select chunks and prune - all on one screen."""
from __future__ import annotations

import csv
import os

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QMenu, QPlainTextEdit, QProgressBar, QRadioButton, QScrollArea,
                               QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core import chunk as chunkmod
from ...core import nbt, prune, region
from ...core.players import LEGACY_DIMS
from .. import theme
from ..map_canvas import MODES, MapCanvas
from ..util import human_size, num, pool_map, ticks_text
from ..widgets import FormDialog, Note, Section, button, confirm, error, hline, label, tool_button

PLAYER_MADE = ["crafting_table", "furnace", "blast_furnace", "smoker", "chest", "trapped_chest", "barrel",
               "ender_chest", "shulker_box", "hopper", "beacon", "enchanting_table", "anvil", "brewing_stand",
               "jukebox", "respawn_anchor", "lodestone", "conduit", "crafter", "oak_sign"]
UNITS = [("sec", 1), ("min", 60), ("hours", 3600)]


def chunk_index(cx: int, cz: int) -> int:
    return (cx & 31) + (cz & 31) * 32


def _spin(lo, hi, value, suffix="", width=None) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setValue(value)
    if suffix:
        s.setSuffix(suffix)
    if width:
        s.setFixedWidth(width)
    return s


class MapPage(QWidget):
    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        self.plan: prune.PrunePlan | None = None
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split)

        # ---- map column ------------------------------------------------------
        mapcol = QWidget()
        mapcol.setObjectName("Panel")
        ml = QVBoxLayout(mapcol)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 4, 6, 4)
        bar.setSpacing(4)
        self.dim_combo = QComboBox()
        self.dim_combo.setMinimumWidth(150)
        self.dim_combo.currentIndexChanged.connect(self._dim_changed)
        bar.addWidget(self.dim_combo)
        self.mode_combo = QComboBox()
        for k, v in MODES.items():
            self.mode_combo.addItem(v, k)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        bar.addWidget(self.mode_combo)
        self.cave = QCheckBox("Y ≤")
        self.cave.setToolTip("Show the highest block at or below this height (cave / Nether view)")
        self.cave.toggled.connect(self._y_changed)
        bar.addWidget(self.cave)
        self.y_spin = _spin(-2048, 4096, 64, width=64)
        self.y_spin.setKeyboardTracking(False)
        self.y_spin.valueChanged.connect(self._y_changed)
        bar.addWidget(self.y_spin)
        bar.addStretch(1)
        self.b_select = tool_button("select", "Select: click toggles a chunk, drag selects an area, Ctrl deselects",
                                    lambda: self._tool("select"), checkable=True)
        self.b_pan = tool_button("hand", "Pan (right or middle mouse button always pans)", lambda: self._tool("pan"),
                                 checkable=True)
        self.b_select.setChecked(True)
        for w in (self.b_select, self.b_pan,
                  tool_button("zoom_in", "Zoom in (+)", lambda: self.canvas.zoom_by(1.5)),
                  tool_button("zoom_out", "Zoom out (-)", lambda: self.canvas.zoom_by(1 / 1.5)),
                  tool_button("expand", "Fit dimension", lambda: self.canvas.zoom_fit()),
                  tool_button("target", "Go to coordinates", self._goto)):
            bar.addWidget(w)
        self.b_grid = tool_button("grid", "Chunk / region grid", self._toggle_grid, checkable=True)
        self.b_grid.setChecked(True)
        bar.addWidget(self.b_grid)
        bar.addWidget(tool_button("refresh", "Re-read from disk", lambda: self.canvas.reload_regions()))
        ml.addLayout(bar)
        ml.addWidget(hline())
        self.canvas = MapCanvas()
        self.canvas.hover.connect(self._hover)
        self.canvas.selection_changed.connect(self._selection_changed)
        self.canvas.context_requested.connect(self._context)
        self.canvas.progress.connect(self._progress)
        self.canvas.delete_requested.connect(self.delete_selected)
        ml.addWidget(self.canvas, 1)
        ml.addWidget(hline())
        foot = QHBoxLayout()
        foot.setContentsMargins(8, 3, 8, 3)
        self.coords = label("", "Muted")
        self.coords.setTextFormat(Qt.TextFormat.RichText)
        foot.addWidget(self.coords, 1)
        self.load_label = label("", "Faint")
        foot.addWidget(self.load_label)
        self.load_bar = QProgressBar()
        self.load_bar.setFixedSize(110, 5)
        foot.addWidget(self.load_bar)
        ml.addLayout(foot)
        split.addWidget(mapcol)

        # ---- inspector -------------------------------------------------------
        insp = QWidget()
        insp.setObjectName("Panel")
        il = QVBoxLayout(insp)
        il.setContentsMargins(0, 0, 0, 8)
        il.setSpacing(0)

        cur = Section("Cursor", collapsible=True)
        self.info = label("Move the mouse over the map.", "Muted", wrap=True)
        self.info.setTextFormat(Qt.TextFormat.RichText)
        self.info.setMinimumHeight(64)
        cur.add(self.info)
        il.addWidget(cur)
        il.addWidget(hline())

        sel = Section("Selection", collapsible=True)
        self.sel_label = label("", wrap=True)
        sel.add(self.sel_label)
        g = QHBoxLayout()
        g.setSpacing(4)
        for text, fn in (("All", lambda: self.canvas.select_all_present()),
                         ("Invert", lambda: self.canvas.invert_selection()),
                         ("Clear", lambda: self.canvas.clear_selection())):
            g.addWidget(button(text, slot=fn))
        sel.add(g)
        r = QHBoxLayout()
        r.setSpacing(4)
        r.addWidget(label("Visited <", "Muted"))
        self.rule_minutes = _spin(0, 100000, 5, " min", 82)
        r.addWidget(self.rule_minutes)
        r.addWidget(button("Select", slot=self._select_by_time), 1)
        sel.add(r)
        r2 = QHBoxLayout()
        r2.setSpacing(4)
        r2.addWidget(button("Unfinished", slot=self._select_unfinished,
                            tip="Select chunks whose generation never finished"), 1)
        r2.addWidget(button("Import…", slot=self._import), 1)
        r2.addWidget(button("Export…", slot=self._export), 1)
        sel.add(r2)
        self.b_delete = button("Delete selected chunks", kind="danger", slot=self.delete_selected)
        sel.add(self.b_delete)
        kr = QHBoxLayout()
        kr.setSpacing(4)
        self.b_keep = button("Keep only selected", kind="danger", slot=self.keep_selected,
                             tip="Delete every chunk in this dimension except the selection (plus a border)")
        kr.addWidget(self.b_keep, 1)
        self.keep_buffer = _spin(0, 32, 0, " border", 82)
        kr.addWidget(self.keep_buffer)
        sel.add(kr)
        il.addWidget(sel)
        il.addWidget(hline())

        pr = Section("Prune", collapsible=True)
        self.c_time = QCheckBox("Players spent less than")
        self.c_time.setChecked(True)
        self.c_time.setToolTip("Uses each chunk's InhabitedTime: how long players have been near it")
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.c_time)
        self.time_value = _spin(0, 1_000_000, 5, width=56)
        row.addWidget(self.time_value)
        self.time_unit = QComboBox()
        for name, _s in UNITS:
            self.time_unit.addItem(name)
        self.time_unit.setCurrentIndex(1)
        row.addWidget(self.time_unit)
        row.addStretch(1)
        pr.add(row)
        self.c_unfinished = QCheckBox("Chunks that never finished generating")
        self.c_unfinished.setChecked(True)
        pr.add(self.c_unfinished)
        pr.add(label("Keep", "SectionTitle"))
        kg = QGridLayout()
        kg.setHorizontalSpacing(6)
        kg.setVerticalSpacing(4)
        kg.addWidget(label("Border around kept chunks"), 0, 0)
        self.buffer = _spin(0, 32, 2, " ch", 70)
        kg.addWidget(self.buffer, 0, 1)
        self.c_spawn = QCheckBox("Around world spawn")
        self.c_spawn.setChecked(True)
        self.spawn_r = _spin(0, 256, 10, " ch", 70)
        kg.addWidget(self.c_spawn, 1, 0)
        kg.addWidget(self.spawn_r, 1, 1)
        self.c_players = QCheckBox("Around every player")
        self.c_players.setChecked(True)
        self.player_r = _spin(0, 256, 6, " ch", 70)
        kg.addWidget(self.c_players, 2, 0)
        kg.addWidget(self.player_r, 2, 1)
        kg.setColumnStretch(0, 1)
        pr.add(kg)
        self.c_blocks = QCheckBox("Chunks containing these blocks")
        pr.add(self.c_blocks)
        self.blocks = QPlainTextEdit()
        self.blocks.setPlaceholderText("minecraft:chest, minecraft:crafting_table")
        self.blocks.setFixedHeight(46)
        pr.add(self.blocks)
        bl = QHBoxLayout()
        bl.addStretch(1)
        bl.addWidget(button("Use example list", kind="flat", slot=self._preset))
        pr.add(bl)
        pr.add(label("Selection on the map", "SectionTitle"))
        self.sel_group = QButtonGroup(self)
        srow = QHBoxLayout()
        srow.setSpacing(8)
        for i, text in enumerate(("Ignore", "Protect it", "Only inside it")):
            rb = QRadioButton(text)
            self.sel_group.addButton(rb, i)
            srow.addWidget(rb)
            rb.setChecked(i == 0)
        srow.addStretch(1)
        pr.add(srow)
        pr.add(label("Dimensions", "SectionTitle"))
        self.dims_box = QVBoxLayout()
        self.dims_box.setSpacing(2)
        pr.add(self.dims_box)
        self.dim_checks: list[QCheckBox] = []
        ar = QHBoxLayout()
        self.b_analyze = button("Analyze", kind="primary", slot=self.analyze)
        ar.addWidget(self.b_analyze)
        self.b_clear_preview = button("Clear preview", kind="flat", slot=self._clear_plan)
        ar.addWidget(self.b_clear_preview)
        ar.addStretch(1)
        pr.add(ar)
        self.result = label("", wrap=True)
        self.result.setTextFormat(Qt.TextFormat.RichText)
        pr.add(self.result)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Dimension", "Delete", "Of", "Frees"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setFixedHeight(92)
        self.table.cellClicked.connect(self._show_plan_dim)
        pr.add(self.table)
        self.b_prune = button("Prune now", kind="danger", slot=self.apply_prune)
        pr.add(self.b_prune)
        self.report = Note("info", "")
        self.report.hide()
        pr.add(self.report)
        il.addWidget(pr)
        il.addWidget(hline())

        self.legend = Section("Legend", collapsible=True)
        self.legend_body = QVBoxLayout()
        self.legend_body.setSpacing(2)
        self.legend.add(self.legend_body)
        il.addWidget(self.legend)
        il.addStretch(1)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setWidget(insp)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sa.setMinimumWidth(290)
        split.addWidget(sa)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([900, 320])

        state.world_changed.connect(self._world_changed)
        state.world_modified.connect(self._world_modified)
        state.map_request.connect(self._map_request)
        self._update_legend()
        self._selection_changed()
        self._plan_changed()

    # -- world / dimension ---------------------------------------------------------
    def activated(self) -> None:
        if self.state.world is not None and self.canvas.dim is None and self.dim_combo.count():
            self._dim_changed()

    def _world_changed(self, world) -> None:
        self.plan = None
        self.report.hide()
        self.dim_combo.blockSignals(True)
        self.dim_combo.clear()
        for cb in self.dim_checks:
            cb.deleteLater()
        self.dim_checks = []
        if world is not None:
            for d in world.dimensions:
                n = len(d.region_files())
                self.dim_combo.addItem(d.label, d.id)
                cb = QCheckBox(f"{d.label}  ({n} region{'s' if n != 1 else ''})")
                cb.setProperty("dim", d.id)
                cb.setChecked(n > 0)
                cb.setEnabled(n > 0)
                self.dims_box.addWidget(cb)
                self.dim_checks.append(cb)
        self.dim_combo.blockSignals(False)
        self.canvas.set_dimension(None)
        self._plan_changed()
        if world is not None:
            self._dim_changed()

    def _world_modified(self, what: str) -> None:
        if what == "all":
            self._world_changed(self.state.world)
        elif what.startswith("regions:"):
            if self.plan is not None:
                self.plan = None
                self._plan_changed()
            if self.canvas.dim is not None and what[8:] == self.canvas.dim.id:
                self.canvas.reload_regions()

    def current_dim(self):
        w = self.state.world
        if w is None or self.dim_combo.currentIndex() < 0:
            return None
        return w.dimension(self.dim_combo.currentData())

    def _dim_changed(self, *_a) -> None:
        dim = self.current_dim()
        if dim is None:
            return
        w = self.state.world
        center = None
        markers = []
        sp = w.spawn()
        if sp and sp[0] == dim.id:
            markers.append(("spawn", sp[1] + 0.5, sp[3] + 0.5, "Spawn"))
            center = (sp[1], sp[3])
        for (d, x, _y, z), name in self._player_positions():
            if d == dim.id:
                markers.append(("player", x, z, name))
                if center is None:
                    center = (x, z)
        self.canvas.markers = markers
        nether = dim.has_ceiling()
        self.cave.blockSignals(True)
        self.cave.setChecked(nether)
        self.cave.blockSignals(False)
        if nether:
            self.y_spin.blockSignals(True)
            self.y_spin.setValue(100)
            self.y_spin.blockSignals(False)
        self.canvas.y_limit = self.y_spin.value() if self.cave.isChecked() else None
        self.canvas.set_dimension(dim, center)
        saved = self.state.map_selection.get(dim.id)
        if saved:
            self.canvas.set_selection(saved)
        self._apply_preview()

    def _player_positions(self):
        out = []
        w = self.state.world
        for ref in w.players():
            try:
                tag = w.data["Player"] if ref.in_level_dat else nbt.NBTFile.load(ref.path).root
                pos = tag["Pos"]
                d = tag.get("Dimension", "minecraft:overworld")
                d = str(d) if d.tag_id == nbt.TAG_STRING else LEGACY_DIMS.get(int(d), "minecraft:overworld")
                out.append(((d, float(pos[0]), float(pos[1]), float(pos[2])), ref.display_name))
            except Exception:
                continue
        return out

    def _map_request(self, dim_id: str, payload) -> None:
        i = self.dim_combo.findData(dim_id)
        if i >= 0 and self.dim_combo.currentIndex() != i:
            self.dim_combo.setCurrentIndex(i)

    # -- view ---------------------------------------------------------------------------
    def _mode_changed(self, *_a) -> None:
        self.canvas.set_mode(self.mode_combo.currentData())
        self._update_legend()

    def _y_changed(self, *_a) -> None:
        self.canvas.set_y_limit(self.y_spin.value() if self.cave.isChecked() else None)

    def _tool(self, tool: str) -> None:
        self.canvas.tool = tool
        self.b_select.setChecked(tool == "select")
        self.b_pan.setChecked(tool == "pan")
        self.canvas.setCursor(Qt.CursorShape.OpenHandCursor if tool == "pan" else Qt.CursorShape.ArrowCursor)

    def _toggle_grid(self) -> None:
        self.canvas.show_grid = self.b_grid.isChecked()
        self.canvas.update()

    def _goto(self) -> None:
        dlg = FormDialog(self, "Go to", "Go")
        row = QHBoxLayout()
        xs, zs = _spin(-30_000_000, 30_000_000, int(self.canvas.cx)), _spin(-30_000_000, 30_000_000,
                                                                           int(self.canvas.cz))
        row.addWidget(label("X"))
        row.addWidget(xs, 1)
        row.addWidget(label("Z"))
        row.addWidget(zs, 1)
        dlg.lay.addLayout(row)
        dlg.finish_layout()
        if dlg.exec():
            self.canvas.center_on(xs.value(), zs.value(), max(self.canvas.scale, 1.0))

    def _update_legend(self) -> None:
        while self.legend_body.count():
            it = self.legend_body.takeAt(0)
            if it.layout():
                while it.layout().count():
                    w = it.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
        th = theme.current()
        mode = self.mode_combo.currentData()
        entries = {
            "terrain": [(th.surface3, "Exists, generation unfinished"), (th.accent, "Selected"),
                        (th.danger, "Prune preview"), ("#e63cc8", "Unreadable chunk")],
            "inhabited": [("#26345c", "Never visited"), ("#346ec8", "~10 seconds"), ("#3cb496", "~2 minutes"),
                          ("#8cd25a", "~30 minutes"), ("#f0c83c", "~3 hours"), ("#eb503c", "10 hours +")],
            "status": [("#50b96e", "Fully generated"), ("#dcaf3c", "Features / light pending"),
                       ("#cd7837", "Terrain only"), ("#963c3c", "Structures / biomes only"),
                       ("#e63cc8", "Unreadable")],
            "age": [("#78dcff", "Saved recently"), ("#283c6e", "Not saved for a long time")],
        }.get(mode, [])
        for color, text in entries:
            row = QHBoxLayout()
            sw = QLabel()
            sw.setFixedSize(10, 10)
            sw.setStyleSheet(f"background: {color};")
            row.addWidget(sw)
            row.addWidget(label(text, "Muted"), 1)
            self.legend_body.addLayout(row)

    # -- feedback ---------------------------------------------------------------------------
    def _progress(self, done: int, total: int) -> None:
        self.load_bar.setRange(0, max(total, 1))
        self.load_bar.setValue(done)
        self.load_bar.setVisible(done < total)
        self.load_label.setText(f"reading {done}/{total}" if done < total else f"{total} regions")

    def _hover(self, info) -> None:
        if not info:
            self.coords.setText("")
            return
        th = theme.current()
        bx, bz = info.get("block", (0, 0))
        cx, cz = info["chunk"]
        rx, rz = info["region"]
        self.coords.setText(f"x {bx}  z {bz}   ·   chunk {cx}, {cz}   ·   r.{rx}.{rz}.mca")
        lines = [f"Chunk <b>{cx}, {cz}</b>"]
        if not info.get("loaded"):
            lines.append(f"<span style='color:{th.muted}'>reading…</span>")
        elif not info["present"]:
            lines.append(f"<span style='color:{th.muted}'>not generated</span>")
        elif info.get("error"):
            lines.append(f"<span style='color:{th.danger}'>unreadable: {info.get('error_text', '')}</span>")
        else:
            st = info["status"]
            st_name = chunkmod.STATUS_ORDER[st].split(":")[1].replace("_", " ") if 0 <= st < len(
                chunkmod.STATUS_ORDER) else "unknown"
            lines.append(f"time spent <b>{ticks_text(info['inhabited'])}</b>")
            lines.append(f"status {st_name}  ·  data version {info.get('data_version') or '?'}")
        if info.get("preview"):
            lines.append(f"<span style='color:{th.danger}'>will be deleted by the prune</span>")
        if info.get("selected"):
            lines.append(f"<span style='color:{th.accent}'>selected</span>")
        self.info.setText("<br>".join(lines))

    def _selection_changed(self) -> None:
        sel = self.canvas.selection
        dim = self.canvas.dim
        if dim is not None:
            self.state.map_selection[dim.id] = set(sel)
        present = self.canvas.present_chunks()
        existing = len(sel & present) if present else len(sel)
        self.sel_label.setText(f"{num(len(sel))} selected ({num(existing)} exist)" if sel else
                               "Nothing selected – click or drag on the map.")
        self.b_delete.setEnabled(bool(sel) and dim is not None)
        self.b_keep.setEnabled(bool(sel) and dim is not None)

    # -- selection rules ---------------------------------------------------------------------
    def _pick(self, rule) -> None:
        out = set()
        for (rx, rz), t in self.canvas.tiles.items():
            if t.meta is None:
                continue
            for z, x in zip(*np.nonzero(rule(t.meta))):
                out.add((rx * 32 + int(x), rz * 32 + int(z)))
        done, total = self.canvas.loaded_fraction()
        if done < total:
            self.state.status.emit(f"Only {done} of {total} regions are read so far; the rule covered those.")
        self.canvas.set_selection(out)

    def _select_by_time(self) -> None:
        ticks = self.rule_minutes.value() * 60 * 20
        self._pick(lambda m: m.present & ~m.error & (m.inhabited < ticks))

    def _select_unfinished(self) -> None:
        self._pick(lambda m: m.present & ~m.error & (m.status >= 0) & (m.status != chunkmod.STATUS_FULL))

    def _export(self) -> None:
        if not self.canvas.selection:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export selection", "selection.csv", "CSV (*.csv)")
        if path:
            with open(path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["chunk_x", "chunk_z"])
                for cx, cz in sorted(self.canvas.selection):
                    w.writerow([cx, cz])

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import selection", "", "CSV (*.csv *.txt)")
        if not path:
            return
        out = set()
        try:
            with open(path, newline="", encoding="utf-8") as fh:
                sample = fh.read(4096)
                fh.seek(0)
                delim = ";" if sample.count(";") > sample.count(",") else ","
                for row in csv.reader(fh, delimiter=delim):
                    if len(row) >= 2:
                        try:
                            out.add((int(row[0]), int(row[1])))
                        except ValueError:
                            continue
        except OSError as exc:
            error(self, "Import failed", str(exc))
            return
        self.canvas.set_selection(self.canvas.selection | out)

    # -- context menu --------------------------------------------------------------------------
    def _context(self, chunk, global_pos) -> None:
        m = QMenu(self)
        cx, cz = chunk
        nbt_page = self.window().pages["nbt"]
        for kind, text in (("region", "Open chunk in NBT editor"), ("entities", "Open entities in NBT editor"),
                           ("poi", "Open points of interest in NBT editor")):
            p = self.canvas.region_path(chunk, kind)
            ok = False
            if p:
                try:
                    ok = region.RegionFile(p).has_chunk(chunk_index(cx, cz))
                except OSError:
                    ok = False
            a = m.addAction(text)
            a.setEnabled(ok)
            a.triggered.connect(lambda _c=False, p=p: (self.state.navigate.emit("nbt"),
                                                       nbt_page.open_chunk(p, chunk_index(cx, cz))))
        m.addSeparator()
        rx, rz = cx >> 5, cz >> 5
        m.addAction(f"Select region r.{rx}.{rz}").triggered.connect(
            lambda: self.canvas.set_selection(self.canvas.selection | {(rx * 32 + i, rz * 32 + j)
                                                                       for i in range(32) for j in range(32)}))
        m.addAction("Copy coordinates").triggered.connect(
            lambda: QGuiApplication.clipboard().setText(f"{cx * 16 + 8} {cz * 16 + 8}"))
        m.addAction("Copy /tp command").triggered.connect(
            lambda: QGuiApplication.clipboard().setText(f"/tp @s {cx * 16 + 8} ~ {cz * 16 + 8}"))
        if self.canvas.selection:
            m.addSeparator()
            m.addAction("Delete selected chunks…").triggered.connect(self.delete_selected)
        m.exec(global_pos)

    # -- deleting a selection --------------------------------------------------------------------
    def delete_selected(self) -> None:
        self._run_selection(False)

    def keep_selected(self) -> None:
        self._run_selection(True)

    def _run_selection(self, keep_only: bool) -> None:
        w, dim = self.state.world, self.canvas.dim
        sel = set(self.canvas.selection)
        if w is None or dim is None or not sel:
            return
        plan = prune.plan_selection(w, dim, sel, keep_only=keep_only,
                                    buffer_chunks=self.keep_buffer.value() if keep_only else 0)
        n = plan.delete_count()
        if n == 0:
            self.state.status.emit("None of the selected chunks exist.")
            return
        what = (f"Delete every chunk in {dim.label} except the selection" if keep_only
                else f"Delete {num(n)} selected chunks in {dim.label}")
        if not confirm(self, "Delete chunks", f"{what}?", f"Delete {num(n)} chunks", danger=True,
                       detail=self._backup_note(plan)):
            return
        self._apply(plan, "Delete chunks")

    def _backup_note(self, plan) -> str:
        freed = plan.bytes_before() - plan.bytes_after()
        note = (f"About {human_size(freed)} is freed. Terrain, entities and points of interest of these chunks "
                "are removed and generate again from the seed when visited.\n\n")
        if self.state.auto_backup:
            note += "The whole world is zipped first, so this can be undone from the Backups tab."
        else:
            note += "Automatic backups are OFF - this cannot be undone."
        return note

    def _apply(self, plan, label_text: str) -> None:
        w = self.state.world

        def work(ctx):
            return prune.apply_plan(w, plan, None, progress=lambda d, t: ctx.progress(d, t, "Rewriting region files"),
                                    cancelled=ctx.cancelled)

        def done(rep, zip_path):
            self.canvas.clear_selection()
            self.plan = None
            self._plan_changed()
            for dp in plan.dims:
                self.state.world_modified.emit(f"regions:{dp.dim_id}")
            text = (f"Deleted {num(rep.chunks_deleted['region'])} terrain, {num(rep.chunks_deleted['entities'])} "
                    f"entity and {num(rep.chunks_deleted['poi'])} POI chunks; freed {human_size(rep.bytes_freed)}.")
            if zip_path:
                text += f"<br>Backup: {os.path.basename(zip_path)}"
            if rep.problems:
                text += "<br>" + "<br>".join(rep.problems)
            self.report.set_text(text)
            self.report.show()
            self.state.status.emit(f"Deleted {num(rep.chunks_deleted['region'])} chunks")

        self.state.change(self, label_text, work=work, on_done=done)

    # -- prune ----------------------------------------------------------------------------------
    def _preset(self) -> None:
        self.blocks.setPlainText(", ".join("minecraft:" + b for b in PLAYER_MADE))
        self.c_blocks.setChecked(True)

    def options(self) -> prune.PruneOptions:
        secs = self.time_value.value() * UNITS[self.time_unit.currentIndex()][1]
        dims = [b.property("dim") for b in self.dim_checks if b.isChecked()]
        blocks = []
        if self.c_blocks.isChecked():
            blocks = [x.strip() for x in self.blocks.toPlainText().replace("\n", ",").split(",") if x.strip()]
        opts = prune.PruneOptions(
            dimensions=dims, use_inhabited=self.c_time.isChecked(), inhabited_seconds=float(secs),
            delete_unfinished=self.c_unfinished.isChecked(), buffer_chunks=self.buffer.value(),
            spawn_radius_chunks=self.spawn_r.value() if self.c_spawn.isChecked() else 0,
            player_radius_chunks=self.player_r.value() if self.c_players.isChecked() else 0,
            protect_blocks=blocks)
        mode = self.sel_group.checkedId()
        if mode == 1:
            opts.protected = {k: set(v) for k, v in self.state.map_selection.items()}
        elif mode == 2:
            opts.limit_to = {k: set(v) for k, v in self.state.map_selection.items()}
        return opts

    def analyze(self) -> None:
        w = self.state.world
        if w is None:
            return
        opts = self.options()
        if not opts.dimensions:
            error(self, "Nothing to analyze", "Tick at least one dimension.")
            return
        if not (opts.use_inhabited or opts.delete_unfinished):
            error(self, "Nothing to remove", "Tick at least one thing to remove.")
            return
        if opts.limit_to is not None and not any(opts.limit_to.values()):
            error(self, "Empty selection", "“Only inside it” needs chunks selected on the map.")
            return
        self.report.hide()
        self.b_analyze.setEnabled(False)

        def work(ctx):
            return prune.analyze(w, opts, map_fn=pool_map,
                                 progress=lambda lbl, d, t: ctx.progress(d, t, f"Analyzing {lbl}"),
                                 cancelled=ctx.cancelled)

        def done(plan):
            self.b_analyze.setEnabled(True)
            self.plan = plan
            self._plan_changed()

        def failed(msg, tb):
            self.b_analyze.setEnabled(True)
            if msg != "cancelled":
                error(self, "Analysis failed", msg, tb)

        self.state.run("Analyzing", work, done, failed)

    def _plan_changed(self) -> None:
        plan = self.plan
        has = plan is not None
        self.table.setVisible(has)
        self.b_prune.setVisible(has)
        self.b_clear_preview.setVisible(has)
        if not has:
            self.result.setText("")
            self.canvas.set_preview(set())
            return
        total = sum(d.chunk_count() for d in plan.dims)
        dele = plan.delete_count()
        freed = plan.bytes_before() - plan.bytes_after()
        extra = sum(d.delete_count("entities") + d.delete_count("poi") for d in plan.dims)
        bad = sum(len(d.unreadable) for d in plan.dims)
        pct = f"{dele / total * 100:.0f}%" if total else "0%"
        text = (f"<b>{num(dele)}</b> of {num(total)} chunks ({pct}) would be deleted, freeing about "
                f"<b>{human_size(freed)}</b>. {num(extra)} entity/POI chunks go with them.")
        if bad:
            text += f" {num(bad)} unreadable chunks are kept."
        text += "<br>Red on the map = will be deleted. Nothing has changed yet."
        self.result.setText(text)
        self.table.setRowCount(len(plan.dims))
        for r, d in enumerate(plan.dims):
            vals = [d.label, num(d.delete_count()), num(d.chunk_count()),
                    human_size(d.bytes_before() - d.bytes_after())]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)
        self.b_prune.setEnabled(plan.total_deletes() > 0)
        self._apply_preview()

    def _apply_preview(self) -> None:
        dim = self.canvas.dim
        if self.plan is None or dim is None:
            self.canvas.set_preview(set())
            return
        for d in self.plan.dims:
            if d.dim_id == dim.id:
                self.canvas.set_preview(d.delete_set("region"))
                return
        self.canvas.set_preview(set())

    def _show_plan_dim(self, row: int, _col: int = 0) -> None:
        if self.plan is not None and 0 <= row < len(self.plan.dims):
            self._map_request(self.plan.dims[row].dim_id, None)

    def _clear_plan(self) -> None:
        self.plan = None
        self._plan_changed()

    def apply_prune(self) -> None:
        plan = self.plan
        if plan is None or self.state.world is None:
            return
        n = plan.delete_count()
        note = self._backup_note(plan)
        heavy = [d.label for d in plan.dims if d.chunk_count() and d.delete_count() / d.chunk_count() >= 0.9]
        if heavy:
            note = (f"This removes 90% or more of {', '.join(heavy)} - normal for a barely played world, but check "
                    "the red area on the map first.\n\n" + note)
        if not confirm(self, "Prune", f"Delete {num(n)} chunks across {len(plan.dims)} dimension"
                       f"{'s' if len(plan.dims) != 1 else ''}?", "Prune now", danger=True, detail=note):
            return
        self._apply(plan, "Prune")
