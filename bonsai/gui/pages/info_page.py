"""Info tab: world details and storage per dimension."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QTableWidget, QTableWidgetItem

from ...core import nbt, region
from ...core.world import FIRST_MODERN_CHUNK_VERSION, NEWEST_TESTED_DATA_VERSION, STORAGE_KINDS
from ..util import human_size, num, time_ago
from ..widgets import KeyValues, Note, Section, hline
from .common import Page

GAME_MODES = {0: "Survival", 1: "Creative", 2: "Adventure", 3: "Spectator"}
DIFF = ["Peaceful", "Easy", "Normal", "Hard"]


class InfoPage(Page):
    def __init__(self, state):
        super().__init__(state)
        self.notes = Note("warning", "")
        self.notes.hide()
        self.lay.addWidget(self.notes)
        det = Section("World")
        self.kv = KeyValues()
        det.add(self.kv)
        self.lay.addWidget(det)
        self.lay.addWidget(hline())
        st = Section("Storage", fill=True)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Dimension", "Chunks", "Terrain files", "Entity files", "POI files",
                                              "Size"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, 6):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(110)
        st.add(self.table)
        self.total = KeyValues()
        st.add(self.total)
        self.lay.addWidget(st, 1)

    def on_world(self, world) -> None:
        if world is not None:
            self.refresh()

    def on_modified(self, what: str) -> None:
        if what != "backups" and self.world is not None:
            self.refresh()

    def refresh(self) -> None:
        w = self.world
        if w is None:
            return
        d = w.data
        notes = []
        dv = w.data_version
        if w.level is None:
            notes.append("level.dat is missing or unreadable: world settings and the singleplayer player can't be "
                         "edited. Map, prune and NBT editing still work.")
        if dv and dv > NEWEST_TESTED_DATA_VERSION:
            notes.append(f"Saved by a newer Minecraft (data version {dv}) than Bonsai was tested with "
                         f"(26.3 / {NEWEST_TESTED_DATA_VERSION}). Everything is read and written generically; "
                         "keep automatic backups on.")
        if dv and dv < FIRST_MODERN_CHUNK_VERSION:
            notes.append("Last saved before 1.18. Map, statistics, pruning and NBT editing work; block and biome "
                         "replacement only change chunks that a 1.18+ game has already upgraded.")
        self.notes.set_text("<br>".join(notes))
        self.notes.setVisible(bool(notes))
        rows = [("Name", w.name), ("Version", f"{w.version_name}   (data version {dv or '?'})")]
        if w.level is not None:
            gt = int(d.get("GameType", 0))
            ds = d.get("difficulty_settings")
            if ds is not None and ds.tag_id == nbt.TAG_COMPOUND:
                diff, hard, locked = str(ds.get("difficulty", "normal")).title(), bool(ds.get("hardcore", 0)), \
                    bool(ds.get("locked", 0))
            else:
                di = int(d.get("Difficulty", 2))
                diff, hard, locked = (DIFF[di] if 0 <= di < 4 else "?"), bool(d.get("hardcore", 0)), \
                    bool(d.get("DifficultyLocked", 0))
            rows += [("Game mode", GAME_MODES.get(gt, str(gt)) + ("  (hardcore)" if hard else "")),
                     ("Difficulty", diff + ("  (locked)" if locked else "")),
                     ("Cheats", "on" if d.get("allowCommands") else "off")]
            seed = w.seed()
            rows.append(("Seed", str(seed) if seed is not None else "unknown"))
            sp = w.spawn()
            if sp:
                rows.append(("Spawn", f"{sp[1]}, {sp[2]}, {sp[3]}   {sp[0].split(':')[-1]}"))
            rows.append(("Last played", time_ago(int(d.get("LastPlayed", 0)))))
            brands = d.get("ServerBrands")
            if brands is not None and len(brands):
                rows.append(("Loader", ", ".join(str(b) for b in brands)))
            packs = d.get("DataPacks")
            if packs is not None and "Enabled" in packs:
                rows.append(("Data packs", ", ".join(str(p) for p in packs["Enabled"])))
        rows.append(("Players", str(len(w.players()))))
        rows.append(("Layout", "26.1+ (dimensions/, players/)" if w.is_modern else "pre-26.1 (region/, DIM-1, DIM1)"))
        rows.append(("Folder", w.path))
        self.kv.set_rows(rows)
        self.table.setRowCount(len(w.dimensions))
        for r, dim in enumerate(w.dimensions):
            self.table.setItem(r, 0, QTableWidgetItem(dim.label))
        self.total.set_rows([("Total", "measuring…")])
        self.state.run("Measuring world", self._measure, self._measured, None, w)

    @staticmethod
    def _measure(ctx, w):
        from ...core.world import folder_size
        out = []
        total_chunks = 0
        for dim in w.dimensions:
            counts, size, chunks = {}, 0, 0
            for kind in STORAGE_KINDS:
                files = dim.region_files(kind)
                counts[kind] = len(files)
                for p in files.values():
                    try:
                        loc, sz = region.read_header(p)
                    except OSError:
                        continue
                    size += sz
                    if kind == "region":
                        chunks += int((loc != 0).sum())
            total_chunks += chunks
            out.append((dim, chunks, counts, size))
        return w, out, total_chunks, folder_size(w.path)

    def _measured(self, result) -> None:
        w, rows, total_chunks, total_size = result
        if w is not self.world:
            return
        for r, (_dim, chunks, counts, size) in enumerate(rows):
            for c, v in enumerate([num(chunks), num(counts["region"]), num(counts["entities"]), num(counts["poi"]),
                                   human_size(size)], start=1):
                it = QTableWidgetItem(v)
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)
        self.total.set_rows([("Total", f"{num(total_chunks)} chunks, {human_size(total_size)} on disk")])
