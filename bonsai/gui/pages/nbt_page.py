"""NBT editor page: browse every NBT file and chunk of the world and edit them in tabs."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout, QMessageBox, QRadioButton, QSpinBox,
                               QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core import region
from ...core.world import STORAGE_LABELS, file_problem
from .. import icons, theme
from ..nbt_editor import ChunkDocument, FileDocument, NbtEditor
from ..widgets import FormDialog, button, error, label, tool_button

ROLE_KIND = Qt.ItemDataRole.UserRole
ROLE_PATH = Qt.ItemDataRole.UserRole + 1
ROLE_INDEX = Qt.ItemDataRole.UserRole + 2


class NbtPage(QWidget):
    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.state = state
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split)

        # ---- browser
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 12, 10, 12)
        ll.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label("Files", "SectionTitle"), 1)
        head.addWidget(tool_button("target", "Open the chunk at given coordinates…", self._open_coords))
        head.addWidget(tool_button("file", "Open any NBT file…", self._open_file_dialog))
        head.addWidget(tool_button("refresh", "Refresh the list", self.rebuild))
        ll.addLayout(head)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.itemActivated.connect(self._activate)
        self.tree.itemDoubleClicked.connect(self._activate)
        ll.addWidget(self.tree, 1)
        left.setMinimumWidth(190)
        split.addWidget(left)

        # ---- editors
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 8, 12, 12)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        rl.addWidget(self.tabs, 1)
        self.empty = label("Double-click a file or chunk on the left, or use File › Open NBT file.", "Faint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rl.addWidget(self.empty, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([300, 1000])
        self.extra_files: list[str] = []
        state.world_changed.connect(self._world_changed)
        state.world_modified.connect(lambda w: self.rebuild() if w in ("all", "players") or w.startswith("regions") else None)
        self._update_empty()
        self.rebuild()

    # -- browser --------------------------------------------------------------------
    def _item(self, parent, text: str, icon_name: str, kind: str = "", path: str = "", index: int = -1,
              lazy: bool = False) -> QTreeWidgetItem:
        it = QTreeWidgetItem([text])
        it.setIcon(0, icons.icon(icon_name, theme.current().muted))
        it.setData(0, ROLE_KIND, kind)
        it.setData(0, ROLE_PATH, path)
        it.setData(0, ROLE_INDEX, index)
        if path:
            it.setToolTip(0, path)
        if lazy:
            it.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        if isinstance(parent, QTreeWidget):
            parent.addTopLevelItem(it)
        else:
            parent.addChild(it)
        return it

    def rebuild(self) -> None:
        self.tree.clear()
        w = self.state.world
        if w is not None:
            files = self._item(self.tree, "World files", "folder")
            for lbl, p in w.data_files():
                if lbl == "level.dat" or lbl.startswith("data/"):
                    self._item(files, lbl, "file", "file", p)
            files.setExpanded(True)
            players = self._item(self.tree, "Players", "players")
            for ref in w.players():
                if ref.in_level_dat:
                    self._item(players, f"{ref.display_name}  (in level.dat)", "user", "file",
                               os.path.join(w.path, "level.dat"))
                else:
                    name = ref.display_name + ("  (host)" if ref.is_host else "")
                    it = self._item(players, name, "user", "file", ref.path)
                    it.setToolTip(0, f"{ref.uuid}\n{ref.path}")
            players.setExpanded(True)
            dims = self._item(self.tree, "Dimensions", "layers")
            for d in w.dimensions:
                dn = self._item(dims, d.label, "map")
                datafiles = []
                for dp, _dirs, fs in os.walk(d.data_dir):
                    for f in sorted(fs):
                        if f.endswith((".dat", ".nbt")):
                            datafiles.append(os.path.join(dp, f))
                if datafiles and d.folder != w.path:
                    df = self._item(dn, "Data files", "folder")
                    for p in datafiles:
                        self._item(df, os.path.relpath(p, d.data_dir).replace("\\", "/"), "file", "file", p)
                for kind in ("region", "entities", "poi"):
                    regs = d.region_files(kind)
                    if not regs:
                        continue
                    kn = self._item(dn, f"{STORAGE_LABELS[kind]} ({len(regs)} region files)", "grid")
                    for (rx, rz), p in sorted(regs.items()):
                        self._item(kn, f"r.{rx}.{rz}.mca", "cube", "region", p, lazy=True)
            dims.setExpanded(True)
        if self.extra_files:
            other = self._item(self.tree, "Other files", "folder")
            for p in self.extra_files:
                if p.lower().endswith(".mca"):
                    self._item(other, os.path.basename(p), "cube", "region", p, lazy=True)
                else:
                    self._item(other, os.path.basename(p), "file", "file", p)
            other.setExpanded(True)

    def _expand(self, item: QTreeWidgetItem) -> None:
        if item.data(0, ROLE_KIND) != "region" or item.childCount():
            return
        path = item.data(0, ROLE_PATH)
        try:
            reg = region.RegionFile(path)
        except OSError as exc:
            self._item(item, f"Cannot read: {exc}", "warning")
            return
        idxs = reg.indices()
        if not idxs:
            self._item(item, "(no chunks)", "info")
            return
        for i in idxs:
            cx, cz = reg.chunk_coords(i)
            self._item(item, f"Chunk {cx}, {cz}", "cube", "chunk", path, i)

    def _activate(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        kind = item.data(0, ROLE_KIND)
        if kind == "file":
            self.open_path(item.data(0, ROLE_PATH))
        elif kind == "chunk":
            self.open_chunk(item.data(0, ROLE_PATH), int(item.data(0, ROLE_INDEX)))

    # -- opening ------------------------------------------------------------------------
    def _find_tab(self, key: str) -> int:
        for i in range(self.tabs.count()):
            ed = self.tabs.widget(i)
            if isinstance(ed, NbtEditor) and ed.document.key == key:
                return i
        return -1

    def open_document(self, doc) -> None:
        i = self._find_tab(doc.key)
        if i >= 0:
            self.tabs.setCurrentIndex(i)
            return
        try:
            ed = NbtEditor(doc, self._saver)
        except Exception as exc:
            error(self, "Could not open", f"{doc.title} could not be read as NBT.", str(exc))
            return
        ed.status.connect(self.state.status.emit)
        ed.dirty_changed.connect(lambda dirty, e=ed: self._dirty(e, dirty))
        i = self.tabs.addTab(ed, icons.icon("cube" if isinstance(doc, ChunkDocument) else "file"), doc.title)
        self.tabs.setTabToolTip(i, doc.tooltip)
        self.tabs.setCurrentIndex(i)
        self._update_empty()

    def open_path(self, path: str) -> None:
        if not self._in_world(path):  # files of the open world were checked with the world
            problem = file_problem(path)
            if problem:
                error(self, "Unsupported Minecraft version", f"{os.path.basename(path)} can't be opened. {problem}")
                return
        if path.lower().endswith(".mca"):
            if path not in self.extra_files and not self._in_world(path):
                self.extra_files.append(path)
            self.rebuild()
            self._reveal_region(path)
            return
        if not self._in_world(path) and path not in self.extra_files:
            self.extra_files.append(path)
            self.rebuild()
        title = os.path.basename(path)
        w = self.state.world
        if w is not None and self._in_world(path):
            rel = os.path.relpath(path, w.path).replace("\\", "/")
            if rel.startswith("players/data/") or rel.startswith("playerdata/"):
                ref = next((r for r in w.players() if r.path and os.path.normcase(r.path) == os.path.normcase(path)),
                           None)
                if ref and ref.name:
                    title = f"{ref.name}.dat"
        self.open_document(FileDocument(path, title))

    def open_chunk(self, region_path: str, index: int) -> None:
        self.open_document(ChunkDocument(region_path, index))

    def _in_world(self, path: str) -> bool:
        w = self.state.world
        return w is not None and not os.path.relpath(os.path.abspath(path), w.path).startswith("..")

    def _reveal_region(self, path: str) -> None:
        norm = os.path.normcase(os.path.abspath(path))
        it = self.tree.invisibleRootItem()
        stack = [it]
        while stack:
            cur = stack.pop()
            for i in range(cur.childCount()):
                ch = cur.child(i)
                p = ch.data(0, ROLE_PATH)
                if ch.data(0, ROLE_KIND) == "region" and p and os.path.normcase(os.path.abspath(p)) == norm:
                    par = ch.parent()
                    while par is not None:
                        par.setExpanded(True)
                        par = par.parent()
                    ch.setExpanded(True)
                    self.tree.setCurrentItem(ch)
                    self.tree.scrollToItem(ch)
                    return
                stack.append(ch)

    def _open_file_dialog(self) -> None:
        start = self.state.world.path if self.state.world else os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(
            self, "Open an NBT or region file", start,
            "NBT and region files (*.dat *.dat_old *.nbt *.schematic *.schem *.litematic *.mca);;All files (*)")
        if path:
            self.open_path(path)

    def _open_coords(self) -> None:
        w = self.state.world
        if w is None:
            error(self, "No world open", "Open a world first.")
            return
        dlg = FormDialog(self, "Open chunk", "Open")
        dims = QComboBox()
        for d in w.dimensions:
            dims.addItem(d.label, d.id)
        kinds = QComboBox()
        for k in ("region", "entities", "poi"):
            kinds.addItem(STORAGE_LABELS[k], k)
        r_block = QRadioButton("Block coordinates")
        r_chunk = QRadioButton("Chunk coordinates")
        r_block.setChecked(True)
        xs, zs = QSpinBox(), QSpinBox()
        for s in (xs, zs):
            s.setRange(-30_000_000, 30_000_000)
        dlg.lay.addWidget(label("Dimension", "Muted"))
        dlg.lay.addWidget(dims)
        dlg.lay.addWidget(label("Data", "Muted"))
        dlg.lay.addWidget(kinds)
        row = QHBoxLayout()
        row.addWidget(r_block)
        row.addWidget(r_chunk)
        dlg.lay.addLayout(row)
        row2 = QHBoxLayout()
        row2.addWidget(label("X"))
        row2.addWidget(xs, 1)
        row2.addWidget(label("Z"))
        row2.addWidget(zs, 1)
        dlg.lay.addLayout(row2)
        dlg.finish_layout()
        if not dlg.exec():
            return
        cx, cz = xs.value(), zs.value()
        if r_block.isChecked():
            cx, cz = cx >> 4, cz >> 4
        d = w.dimension(dims.currentData())
        kind = kinds.currentData()
        p = os.path.join(d.dir(kind), region.region_name(cx >> 5, cz >> 5))
        idx = (cx & 31) + (cz & 31) * 32
        if not os.path.exists(p) or not region.RegionFile(p).has_chunk(idx):
            error(self, "Chunk not found", f"Chunk {cx}, {cz} has no {STORAGE_LABELS[kind].lower()} data in "
                                           f"{d.label}. It may never have been generated.")
            return
        self.open_chunk(p, idx)

    # -- tabs ---------------------------------------------------------------------------
    def _dirty(self, ed: NbtEditor, dirty: bool) -> None:
        i = self.tabs.indexOf(ed)
        if i >= 0:
            self.tabs.setTabText(i, ("● " if dirty else "") + ed.document.title)

    def _update_empty(self) -> None:
        has = self.tabs.count() > 0
        self.tabs.setVisible(has)
        self.empty.setVisible(not has)

    def _saver(self, editor: NbtEditor, write, on_done) -> bool:
        """World files: zip the world first (AppState.change).  Other files: keep a .bak copy."""
        w = self.state.world
        path = editor.document.path
        inside = w is not None and not os.path.relpath(os.path.abspath(path), w.path).startswith("..")
        if inside:
            started = self.state.change(self, f"Save {editor.document.title}", main=write,
                                        on_done=lambda _r, _z: on_done and on_done(True),
                                        on_error=lambda _m, _tb: on_done and on_done(False))
            if not started and on_done:
                on_done(False)
            return started
        try:
            if os.path.exists(path):
                import shutil
                shutil.copy2(path, path + ".bak")
            write()
        except Exception as exc:
            error(self, "Could not save", f"Saving {editor.document.title} failed.", str(exc))
            if on_done:
                on_done(False)
            return False
        if on_done:
            on_done(True)
        return True

    def _ask_save(self, ed: NbtEditor) -> bool:
        """True = the tab may close now.  Choosing Save starts the save and keeps the tab open."""
        if not ed.model.dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved changes")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"Save changes to {ed.document.title}?")
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is cancel:
            return False
        if box.clickedButton() is save:
            ed.save()
            self.state.status.emit("Saving\u2026 close again once it has finished.")
            return False
        return True

    def close_tab(self, i: int) -> bool:
        ed = self.tabs.widget(i)
        if isinstance(ed, NbtEditor) and not self._ask_save(ed):
            return False
        self.tabs.removeTab(i)
        ed.deleteLater()
        self._update_empty()
        return True

    def has_unsaved(self) -> bool:
        return any(isinstance(self.tabs.widget(i), NbtEditor) and self.tabs.widget(i).model.dirty
                   for i in range(self.tabs.count()))

    def confirm_close_world_tabs(self, closing_app: bool = False) -> bool:
        w = self.state.world
        for i in reversed(range(self.tabs.count())):
            ed = self.tabs.widget(i)
            if not isinstance(ed, NbtEditor):
                continue
            inside = w is not None and not os.path.relpath(ed.document.path, w.path).startswith("..")
            if closing_app or inside:
                self.tabs.setCurrentIndex(i)
                if not self.close_tab(i):
                    return False
        return True

    def _world_changed(self, world) -> None:
        self.rebuild()
