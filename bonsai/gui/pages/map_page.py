"""Map workspace: browse every dimension, select chunks and prune - all on one screen."""
from __future__ import annotations

import csv
import html
import os

import numpy as np
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QMenu, QPlainTextEdit, QProgressBar, QScrollArea, QSizePolicy,
                               QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core import chunk as chunkmod
from ...core import export, nbt, prune, region, transfer
from ...core.players import LEGACY_DIMS
from .. import theme
from ..map_canvas import MODES, MapCanvas, image_from_rgba
from ..util import human_size, num, pool_map, ticks_text
from ..widgets import FormDialog, Note, Section, Segments, button, confirm, error, hline, label, tool_button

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


class _Rules:
    """Lets the prune options be added to their own box the way sections are filled."""

    def __init__(self, lay):
        self.lay = lay

    def add(self, w) -> None:
        self.lay.addWidget(w) if isinstance(w, QWidget) else self.lay.addLayout(w)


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
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(4)
        self.dim_combo = QComboBox()
        self.dim_combo.setAccessibleName("Dimension")
        self.dim_combo.setMinimumContentsLength(9)
        self.dim_combo.currentIndexChanged.connect(self._dim_changed)
        bar.addWidget(self.dim_combo)
        self.mode_combo = QComboBox()
        self.mode_combo.setAccessibleName("Map colours")
        self.mode_combo.setMinimumContentsLength(9)
        self.mode_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mode_combo.view().setMinimumWidth(170)
        for k, v in MODES.items():
            self.mode_combo.addItem(v, k)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        bar.addWidget(self.mode_combo)
        self.cave = QCheckBox("Cave view")
        self.cave.setToolTip("Show the highest block at or below this height - for caves and the Nether")
        self.cave.toggled.connect(self._y_changed)
        bar.addWidget(self.cave)
        self.y_spin = _spin(-2048, 4096, 64, width=104)
        self.y_spin.setPrefix("Y ≤ ")
        self.y_spin.setKeyboardTracking(False)
        self.y_spin.valueChanged.connect(self._y_changed)
        bar.addWidget(self.y_spin)
        bar.addStretch(1)
        self.b_select = tool_button("select", "Select: click toggles a chunk, drag selects an area, Ctrl deselects",
                                    lambda: self._tool("select"), checkable=True)
        self.b_pan = tool_button("hand", "Pan (right or middle mouse button always pans)", lambda: self._tool("pan"),
                                 checkable=True)
        self.b_select.setChecked(True)
        strip = QVBoxLayout()  # map controls run down the side, so they never compete with the choices above
        strip.setContentsMargins(6, 8, 6, 8)
        strip.setSpacing(3)
        for w in (self.b_select, self.b_pan,
                  tool_button("zoom_in", "Zoom in (+)", lambda: self.canvas.zoom_by(1.5)),
                  tool_button("zoom_out", "Zoom out (-)", lambda: self.canvas.zoom_by(1 / 1.5)),
                  tool_button("expand", "Fit dimension", lambda: self.canvas.zoom_fit()),
                  tool_button("target", "Go to coordinates", self._goto)):
            strip.addWidget(w)
        self.b_grid = tool_button("grid", "Chunk / region grid", self._toggle_grid, checkable=True)
        self.b_grid.setChecked(True)
        strip.addWidget(self.b_grid)
        strip.addWidget(tool_button("image", "Export the map as a picture…", self.export_image))
        strip.addWidget(tool_button("refresh", "Re-read from disk", lambda: self.canvas.reload_regions()))
        strip.addStretch(1)
        ml.addLayout(bar)
        ml.addWidget(hline())
        self.canvas = MapCanvas()
        self.canvas.hover.connect(self._hover)
        self.canvas.selection_changed.connect(self._selection_changed)
        self.canvas.context_requested.connect(self._context)
        self.canvas.progress.connect(self._progress)
        self.canvas.delete_requested.connect(self.delete_selected)
        view = QHBoxLayout()
        view.setSpacing(0)
        view.addLayout(strip)
        view.addWidget(self.canvas, 1)
        ml.addLayout(view, 1)
        ml.addWidget(hline())
        foot = QHBoxLayout()
        foot.setContentsMargins(14, 5, 14, 5)
        self.coords = label("", "Muted")
        self.coords.setTextFormat(Qt.TextFormat.RichText)
        self.coords.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # never widens the page
        foot.addWidget(self.coords, 1)
        self.load_label = label("", "Faint")
        foot.addWidget(self.load_label)
        self.load_bar = QProgressBar()
        self.load_bar.setFixedSize(110, 5)
        foot.addWidget(self.load_bar)
        ml.addLayout(foot)
        split.addWidget(mapcol)

        # ---- legend: a small overlay in the map's bottom-left corner -----------------
        self.legend = QLabel(self.canvas)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.legend.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.canvas.installEventFilter(self)

        # ---- side panel: Prune or Selection -------------------------------------------
        side = QWidget()
        side.setObjectName("Panel")
        il = QVBoxLayout(side)
        il.setContentsMargins(0, 8, 0, 0)
        il.setSpacing(0)
        self.side_stack = QStackedWidget()
        self.side = Segments(self.side_stack, ["Prune", "Selection"])
        self.side.setContentsMargins(12, 0, 12, 4)
        il.addWidget(self.side)
        il.addWidget(self.side_stack, 1)

        sel = Section()
        self.sel_label = label("", wrap=True)
        sel.add(self.sel_label)
        g = QGridLayout()
        g.setSpacing(6)
        for i, (text, tip, fn) in enumerate((("Select all", "Select every chunk of this dimension (Ctrl+A)",
                               lambda: self.canvas.select_all_present()),
                              ("Invert", "Select everything that isn't selected, and the other way round",
                               lambda: self.canvas.invert_selection()),
                              ("Clear", "Select nothing (Esc)", lambda: self.canvas.clear_selection()))):
            g.addWidget(button(text, tip=tip, slot=fn), i // 2, i % 2)
        more = button("More…")
        mm = QMenu(more)
        mm.addAction("Select chunks visited less than…", self._select_by_time)
        mm.addAction("Select chunks that never finished generating", self._select_unfinished)
        mm.addSeparator()
        mm.addAction("Import selection…", self._import)
        self.a_export = mm.addAction("Export selection…", self._export)
        more.setMenu(mm)
        g.addWidget(more, 1, 1)
        sel.add(g)
        sel.add(label("Copy to another world", "SectionTitle"))
        self.b_copy = button("Copy chunks", "copy", slot=self.copy_chunks,
                             tip="Remember these chunks, then open another world and paste them there")
        sel.add(self.b_copy)
        self.clip_note = Note("info", "")
        sel.add(self.clip_note)
        pasting = QHBoxLayout()
        pasting.setSpacing(6)
        self.b_paste = button("Paste here…", kind="primary", slot=self.paste_chunks)
        self.b_forget = button("Forget", kind="flat", slot=self._forget_clip, tip="Stop offering these chunks")
        pasting.addWidget(self.b_paste, 1)
        pasting.addWidget(self.b_forget)
        sel.add(pasting)
        sel.add(label("Delete", "SectionTitle"))
        self.b_delete = button("Delete selected", kind="danger", slot=self.delete_selected,
                               tip="Delete the selected chunks (Delete key)")
        self.b_keep = button("Delete everything else…", kind="danger", slot=self.keep_selected,
                             tip="Delete every chunk of this dimension except the selected ones")
        sel.add(self.b_delete)
        sel.add(self.b_keep)

        pr = Section()
        self.intro = label("Find chunks nobody really used and delete them. They grow back from the world seed "
                           "if someone goes there again.", "Muted", wrap=True)
        pr.add(self.intro)

        # the result sits on top: it is what the whole panel is for
        self.result_box = QWidget()
        rb = QVBoxLayout(self.result_box)
        rb.setContentsMargins(0, 0, 0, 0)
        rb.setSpacing(8)
        self.freed = label("", "Figure")
        rb.addWidget(self.freed)
        self.result = label("", wrap=True)
        rb.addWidget(self.result)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Dimension", "Chunks", "Freed"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setToolTip("Click a row to show that dimension on the map")
        self.table.cellClicked.connect(self._show_plan_dim)
        rb.addWidget(self.table)
        self.b_prune = button("Delete", kind="danger-solid", slot=self.apply_prune)
        rb.addWidget(self.b_prune)
        rb.addWidget(button("Change the rules", kind="flat", slot=self._clear_plan))
        pr.add(self.result_box)
        self.report = Note("info", "")
        self.report.hide()
        pr.add(self.report)

        self.rules_box = QWidget()
        rules_lay = QVBoxLayout(self.rules_box)
        rules_lay.setContentsMargins(0, 0, 0, 0)
        rules_lay.setSpacing(10)
        pr.add(self.rules_box)
        prune_section, pr = pr, _Rules(rules_lay)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.c_time = QCheckBox("Visited less than")
        self.c_time.setChecked(True)
        self.c_time.setToolTip("How long players have been near the chunk (Minecraft's InhabitedTime)")
        row.addWidget(self.c_time)
        self.time_value = _spin(0, 1_000_000, 5, width=76)
        row.addWidget(self.time_value)
        self.time_unit = QComboBox()
        for name, _s in UNITS:
            self.time_unit.addItem(name)
        self.time_unit.setCurrentIndex(1)
        row.addWidget(self.time_unit)
        row.addStretch(1)
        pr.add(row)
        self.c_unfinished = QCheckBox("Never finished generating")
        self.c_unfinished.setChecked(True)
        self.c_unfinished.setToolTip("Chunks at the edge of explored land that Minecraft only half made")
        pr.add(self.c_unfinished)

        pr.add(label("Always keep", "SectionTitle"))
        kg = QGridLayout()
        kg.setHorizontalSpacing(6)
        kg.setVerticalSpacing(6)
        self.c_spawn = QCheckBox("Around spawn")
        self.c_spawn.setChecked(True)
        self.spawn_r = _spin(0, 256, 10, " ch", 82)
        self.c_players = QCheckBox("Around players")
        self.c_players.setChecked(True)
        self.player_r = _spin(0, 256, 6, " ch", 82)
        self.c_blocks = QCheckBox("Player-made blocks")
        self.c_blocks.setToolTip("Chests, furnaces, beacons… Slower: every chunk has to be read")
        edit = button("Edit list", kind="flat", slot=self._toggle_blocks)
        kg.addWidget(self.c_spawn, 0, 0)
        kg.addWidget(self.spawn_r, 0, 1)
        kg.addWidget(self.c_players, 1, 0)
        kg.addWidget(self.player_r, 1, 1)
        kg.addWidget(self.c_blocks, 2, 0)
        kg.addWidget(edit, 2, 1)
        kg.addWidget(label("Border around all of it"), 3, 0)
        self.buffer = _spin(0, 32, 2, " ch", 82)
        self.buffer.setToolTip("Extra chunks kept around everything above, so kept areas don't end abruptly")
        kg.addWidget(self.buffer, 3, 1)
        kg.setColumnStretch(0, 1)
        pr.add(kg)
        self.blocks = QPlainTextEdit(", ".join("minecraft:" + b for b in PLAYER_MADE))
        self.blocks.setPlaceholderText("minecraft:chest, minecraft:crafting_table")
        self.blocks.setFixedHeight(76)
        self.blocks.hide()
        pr.add(self.blocks)

        pr.add(label("Where", "SectionTitle"))
        wr = QHBoxLayout()
        self.where = QComboBox()
        self.where.setAccessibleName("Where")
        for text, mode in (("Whole dimension", 0), ("Only the selected area", 2),
                           ("Everything except the selected area", 1)):
            self.where.addItem(text, mode)
        wr.addWidget(self.where, 1)
        pr.add(wr)
        self.dims_box = QGridLayout()
        self.dims_box.setHorizontalSpacing(10)
        self.dims_box.setVerticalSpacing(2)
        pr.add(self.dims_box)
        self.dim_checks: list[QCheckBox] = []

        self.b_analyze = button("Preview", kind="primary", slot=self.analyze,
                                tip="Show in red what would be deleted. Nothing is changed yet.")
        pr.add(self.b_analyze)
        # A preview no longer matches once an option changes: drop it instead of showing a stale one.
        for w in (self.c_time, self.c_unfinished, self.c_spawn, self.c_players, self.c_blocks):
            w.toggled.connect(self._options_changed)
        for w in (self.time_value, self.spawn_r, self.player_r, self.buffer):
            w.valueChanged.connect(self._options_changed)
        self.time_unit.currentIndexChanged.connect(self._options_changed)
        self.where.currentIndexChanged.connect(self._options_changed)
        self.blocks.textChanged.connect(self._options_changed)

        for section in (prune_section, sel):
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setWidget(section)
            sa.setFrameShape(QFrame.Shape.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.side_stack.addWidget(sa)
        side.setMinimumWidth(310)
        side.setMaximumWidth(460)
        split.addWidget(side)
        split.setCollapsible(0, False)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([900, 350])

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
        self._clip_changed()
        self.plan = None
        self.report.hide()
        self.dim_combo.blockSignals(True)
        self.dim_combo.clear()
        for cb in self.dim_checks:
            cb.deleteLater()
        self.dim_checks = []
        if world is not None:
            for i, d in enumerate(world.dimensions):
                n = len(d.region_files())
                self.dim_combo.addItem(d.label, d.id)
                cb = QCheckBox(d.short_label)
                cb.setToolTip(f"{d.label}: {n} region file{'s' if n != 1 else ''}" if n else
                              f"{d.label}: nobody has been here yet")
                cb.setProperty("dim", d.id)
                cb.setChecked(n > 0)
                cb.setEnabled(n > 0)
                cb.toggled.connect(self._options_changed)
                self.dims_box.addWidget(cb, i // 2, i % 2)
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
        th = theme.current()
        mode = self.mode_combo.currentData()
        entries = {
            "terrain": [(th.map_select, "Selected"), (th.map_delete, "Will be deleted"),
                        (th.map_unfinished, "Not finished generating"), (th.map_unreadable, "Unreadable chunk")],
            "inhabited": [("#26345c", "Never visited"), ("#346ec8", "~10 seconds"), ("#3cb496", "~2 minutes"),
                          ("#8cd25a", "~30 minutes"), ("#f0c83c", "~3 hours"), ("#eb503c", "10 hours +")],
            "status": [("#50b96e", "Fully generated"), ("#dcaf3c", "Features / light pending"),
                       ("#cd7837", "Terrain only"), ("#963c3c", "Structures / biomes only"),
                       (th.map_unreadable, "Unreadable")],
            "age": [("#78dcff", "Saved recently"), ("#283c6e", "Not saved for a long time")],
        }.get(mode, [])
        rows = "".join(f"<tr><td style='color:{c}; font-size:13px'>■</td><td>&nbsp;{t}</td></tr>"
                       for c, t in entries)
        self.legend.setText(f"<table cellspacing=0 cellpadding=0>{rows}</table>")
        self.legend.setStyleSheet(f"background: {th.bg}; color: {th.text}; border-radius: 6px; padding: 7px 10px;"
                                  "font-size: 12px;")
        self.legend.adjustSize()
        self._place_legend()

    def _place_legend(self) -> None:
        self.legend.move(12, self.canvas.height() - self.legend.height() - 12)

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.canvas and ev.type() == QEvent.Type.Resize:
            self._place_legend()
        return super().eventFilter(obj, ev)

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
        parts = [f"x {bx}  z {bz}", f"chunk {cx}, {cz}"]
        n = self.canvas.cell_chunks()
        if self.canvas.tool == "select":
            parts.insert(0, f"click selects <b>{n} × {n}</b> chunks" if n > 1 else "click selects <b>1</b> chunk")
        if not info.get("loaded"):
            parts.append("reading…")
        elif not info["present"]:
            parts.append("not generated")
        elif info.get("error"):
            parts.append(f"<span style='color:{th.danger}'>unreadable: {info.get('error_text', '')}</span>")
        else:
            st = info["status"]
            st_name = chunkmod.STATUS_ORDER[st].split(":")[1].replace("_", " ") if 0 <= st < len(
                chunkmod.STATUS_ORDER) else "unknown"
            parts.append(f"visited <b>{ticks_text(info['inhabited'])}</b>")
            if st != chunkmod.STATUS_FULL:
                parts.append(f"generation: {st_name}")
        if info.get("preview"):
            parts.append(f"<span style='color:{th.map_delete}'>will be deleted</span>")
        elif info.get("selected"):
            parts.append(f"<span style='color:{th.map_select}'>selected</span>")
        self.coords.setText("   ·   ".join(parts))

    def _selection_changed(self) -> None:
        sel = self.canvas.selection
        dim = self.canvas.dim
        if dim is not None:
            self.state.map_selection[dim.id] = set(sel)
        present = self.canvas.present_chunks()
        existing = len(sel & present) if present else len(sel)
        self.sel_label.setText(f"<b>{num(existing)}</b> chunk{'s' if existing != 1 else ''} selected" if sel else
                               "Click or drag on the map to select chunks. The farther you zoom out, the more "
                               "one click selects. Right-drag to move around.")
        self.sel_label.setObjectName("" if sel else "Muted")
        self.sel_label.style().polish(self.sel_label)
        self.b_delete.setEnabled(bool(sel) and dim is not None)
        self.b_keep.setEnabled(bool(sel) and dim is not None)
        self.b_copy.setEnabled(bool(sel) and dim is not None)
        self.a_export.setEnabled(bool(sel))
        if self.plan is not None and self.where.currentData() != 0:
            self._clear_plan()  # the preview was limited by the old selection

    def show_chunks(self, dim_id: str, chunks: set) -> None:
        """Select chunks and bring them into view."""
        self._map_request(dim_id, None)
        self.side.show_index(1)
        self.canvas.set_selection(set(chunks))
        if chunks:
            xs, zs = [c[0] for c in chunks], [c[1] for c in chunks]
            w, h = (max(xs) - min(xs) + 1) * 16, (max(zs) - min(zs) + 1) * 16
            fit = min(self.canvas.width() / w, self.canvas.height() / h) * 0.6
            self.canvas.center_on((min(xs) + max(xs) + 1) * 8, (min(zs) + max(zs) + 1) * 8, max(0.02, min(fit, 2.0)))

    # -- copying to another world ----------------------------------------------------------
    def copy_chunks(self) -> None:
        w, dim = self.state.world, self.canvas.dim
        sel = self.canvas.selection
        if w is None or dim is None or not sel:
            return
        present = self.canvas.present_chunks()
        chunks = frozenset(sel & present if present else sel)
        if not chunks:
            self.state.status.emit("None of the selected chunks exist.")
            return
        self.state.clip = transfer.Clip(w.path, w.name, dim.id, dim.label, chunks)
        self._clip_changed()

    def _forget_clip(self) -> None:
        self.state.clip = None
        self._clip_changed()

    def _clip_changed(self) -> None:
        clip, w = self.state.clip, self.state.world
        for wdg in (self.clip_note, self.b_paste, self.b_forget):
            wdg.setVisible(clip is not None)
        if clip is None or w is None:
            return
        problem = transfer.why_not(w, clip)
        self.b_paste.setEnabled(problem is None)
        text = f"{num(len(clip.chunks))} chunks copied from “{clip.world_name}”, {clip.dim_label}."
        if w.path == clip.world_path:
            problem = "Open another world to paste them. Copy at least one spare chunk around a build."
        self.clip_note.set_text(html.escape(f"{text} {problem}" if problem else text))

    def paste_chunks(self) -> None:
        clip, w = self.state.clip, self.state.world
        if clip is None or w is None:
            return
        self.show_chunks(clip.dim_id, clip.chunks)
        n = f"{num(len(clip.chunks))} chunk{'s' if len(clip.chunks) != 1 else ''}"
        undo = ("The whole world is zipped first, so this can be undone from the Backups page."
                if self.state.auto_backup else "Automatic backups are OFF - this cannot be undone.")
        if not confirm(self, "Paste chunks", f"Replace the highlighted area with {n} from “{clip.world_name}”?",
                       f"Paste {n}", danger=True,
                       detail="They go to the same coordinates. Terrain, entities and points of interest already "
                              "there are replaced, and the ground may not line up at the edges.\n\n"
                              "Minecraft can add trees and ores to the outermost chunks when it generates the "
                              "land around them, so a build should have at least one spare chunk on every side. "
                              "Filled maps are not copied, and neither are mods or data packs the area needs."
                              f"\n\n{undo}"):
            return

        def work(ctx):
            return transfer.paste(w, clip, progress=lambda d, t: ctx.progress(d, t, "Copying chunks"),
                                  cancelled=ctx.cancelled)

        def done(rep, _zip):
            self.state.world_modified.emit(f"regions:{clip.dim_id}")
            self.state.status.emit(f"Pasted {num(rep.copied)} chunks from “{clip.world_name}”")
            if rep.problems:
                error(self, "Pasted with problems", f"{num(rep.copied)} chunks were pasted, but there were "
                                                    f"{len(rep.problems)} problems.", "\n".join(rep.problems[:200]))

        self.state.change(self, "Paste chunks", work=work, on_done=done)

    # -- picture ---------------------------------------------------------------------------
    def export_image(self) -> None:
        w, dim = self.state.world, self.canvas.dim
        if w is None or dim is None:
            return
        chunks = set(self.canvas.selection) or None
        name = "".join(c for c in f"{w.name} {dim.short_label}".replace(":", " ") if c not in '<>"/\\|?*').strip()
        title = "Export the selected area" if chunks else f"Export {dim.label}"
        path, _ = QFileDialog.getSaveFileName(self, title, f"{name}.png", "PNG picture (*.png)")
        if not path:
            return
        y = self.canvas.y_limit

        def work(ctx):
            img, scale = export.draw(dim, chunks, y, map_fn=pool_map, cancelled=ctx.cancelled,
                                     progress=lambda d, t: ctx.progress(d, t, "Drawing the map"))
            tmp = path + ".part"
            try:
                if not image_from_rgba(img).save(tmp, "PNG"):
                    raise OSError(f"{path} could not be written.")
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            return img.shape[1], img.shape[0], scale

        def done(res):
            wide, high, scale = res
            size = f"{num(wide)} × {num(high)} pixels" + (f", {scale} blocks per pixel" if scale > 1 else "")
            self.state.status.emit(f"Saved {os.path.basename(path)} ({size})")

        self.state.run("Exporting the map", work, done,
                       lambda m, tb: m != "cancelled" and error(self, "Export failed", m, tb))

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
        dlg = FormDialog(self, "Select by time visited", "Select")
        row = QHBoxLayout()
        row.addWidget(label("Chunks players spent less than"))
        minutes = _spin(0, 100000, 5, " min", 90)
        row.addWidget(minutes)
        dlg.lay.addLayout(row)
        dlg.finish_layout()
        if dlg.exec():
            ticks = minutes.value() * 60 * 20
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
        border = 0
        if keep_only:
            dlg = FormDialog(self, "Keep only selected", "Next")
            row = QHBoxLayout()
            row.addWidget(label("Also keep a border of"))
            spin = _spin(0, 32, 0, " chunks", 100)
            row.addWidget(spin)
            dlg.lay.addLayout(row)
            dlg.finish_layout()
            if not dlg.exec():
                return
            border = spin.value()
        plan = prune.plan_selection(w, dim, sel, keep_only=keep_only, buffer_chunks=border)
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
            note += "The whole world is zipped first, so this can be undone from the Backups page."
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
    def _toggle_blocks(self) -> None:
        self.blocks.setVisible(not self.blocks.isVisible())

    def _options_changed(self, *_a) -> None:
        if self.plan is not None:
            self._clear_plan()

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
        mode = self.where.currentData()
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
        if self.where.currentData() != 0 and not any(self.state.map_selection.values()):
            error(self, "Nothing selected", "Select an area on the map first, or set “Where” to the whole "
                                            "dimension.")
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
        self.result_box.setVisible(has)
        self.rules_box.setVisible(not has)
        self.intro.setVisible(not has)
        if not has:
            self.canvas.set_preview(set())
            return
        self.side.show_index(0)
        total = sum(d.chunk_count() for d in plan.dims)
        dele = plan.delete_count()
        freed = plan.bytes_before() - plan.bytes_after()
        bad = sum(len(d.unreadable) for d in plan.dims)
        pct = f"{dele / total * 100:.0f}%" if total else "0%"
        self.freed.setText(human_size(freed) if plan.total_deletes() else "Nothing to prune")
        text = (f"would be freed by deleting {num(dele)} of {num(total)} chunks ({pct}). They are red on the map. "
                "Nothing has changed yet." if plan.total_deletes() else "Every chunk is kept by these rules.")
        if bad:
            text += f" {num(bad)} unreadable chunks are kept; the Health page can remove them."
        self.result.setText(text)
        self.b_prune.setText(f"Delete {num(dele)} chunks" if dele else "Delete leftover data")
        self.b_prune.setVisible(plan.total_deletes() > 0)
        self.table.setRowCount(len(plan.dims))
        for r, d in enumerate(plan.dims):
            vals = [d.label, num(d.delete_count()),
                    human_size(d.bytes_before() - d.bytes_after())]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)
        self.table.setFixedHeight(min(5, len(plan.dims)) * 28 + self.table.horizontalHeader().sizeHint().height() + 4)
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
