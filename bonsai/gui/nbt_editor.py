"""NBT editor widget: tree view, toolbar, search, SNBT editing, clipboard and documents."""
from __future__ import annotations

import json
import os
import time

from PySide6.QtCore import QMimeData, QModelIndex, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut, QTextCharFormat, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QPlainTextEdit, QStyledItemDelegate, QToolButton, QTreeView, QVBoxLayout, QWidget)

from ..core import nbt, region, snbt
from ..core.world import is_world_locked
from ..core.nbt import TAG_BYTE, TAG_COMPOUND, TAG_LIST, TAG_STRING
from . import icons, theme
from .nbt_model import (ARRAY_ELEMENT, ARRAY_TYPES, COL_NAME, COL_TYPE, COL_VALUE, CONTAINERS, NUMERIC, NbtModel,
                        PathRole, type_badge, value_text)
from .widgets import FormDialog, button, confirm, error, label, tool_button

MIME = "application/x-bonsai-nbt"
ADDABLE = [nbt.TAG_BYTE, nbt.TAG_SHORT, nbt.TAG_INT, nbt.TAG_LONG, nbt.TAG_FLOAT, nbt.TAG_DOUBLE, nbt.TAG_STRING,
           nbt.TAG_LIST, nbt.TAG_COMPOUND, nbt.TAG_BYTE_ARRAY, nbt.TAG_INT_ARRAY, nbt.TAG_LONG_ARRAY]


# --------------------------------------------------------------------------
# Documents
# --------------------------------------------------------------------------

def find_world_root(path: str) -> str | None:
    """The world folder containing ``path`` (the nearest parent with a session.lock or level.dat)."""
    p = os.path.dirname(os.path.abspath(path))
    for _ in range(7):
        if os.path.exists(os.path.join(p, "session.lock")) or os.path.exists(os.path.join(p, "level.dat")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return None


class NbtDocument:
    """Something an editor tab can load from and save to."""
    title = ""
    tooltip = ""
    key = ""

    def load(self):  # -> (root tag, root name)
        raise NotImplementedError

    def save(self, root, name: str, backup) -> None:
        raise NotImplementedError

    def changed_on_disk(self) -> bool:
        return False

    @property
    def path(self) -> str:
        return ""


class FileDocument(NbtDocument):
    def __init__(self, path: str, title: str | None = None):
        self._path = os.path.abspath(path)
        self.title = title or os.path.basename(path)
        self.tooltip = self._path
        self.key = "file:" + os.path.normcase(self._path)
        self.file: nbt.NBTFile | None = None
        self.mtime = 0.0

    @property
    def path(self) -> str:
        return self._path

    def load(self):
        self.file = nbt.NBTFile.load(self._path)
        self.mtime = os.path.getmtime(self._path)
        return self.file.root, self.file.name

    def changed_on_disk(self) -> bool:
        return os.path.exists(self._path) and os.path.getmtime(self._path) != self.mtime

    def save(self, root, name: str, backup) -> None:
        assert self.file is not None
        self.file.root, self.file.name = root, name
        old = self._path + "_old"
        if backup:
            backup.protect(self._path)
            if os.path.exists(old):
                backup.protect(old)
        if os.path.exists(old) and os.path.exists(self._path):
            import shutil
            shutil.copy2(self._path, old)  # keep Minecraft's "previous version" file in step
        self.file.save(self._path)
        self.mtime = os.path.getmtime(self._path)


class ChunkDocument(NbtDocument):
    def __init__(self, region_path: str, index: int, label_text: str = ""):
        self.region_path = os.path.abspath(region_path)
        self.index = index
        reg_coords = region.parse_region_name(os.path.basename(region_path)) or (0, 0)
        self.cx = reg_coords[0] * 32 + (index & 31)
        self.cz = reg_coords[1] * 32 + (index >> 5)
        kind = os.path.basename(os.path.dirname(self.region_path))
        kind_label = {"region": "Chunk", "entities": "Entities", "poi": "POI"}.get(kind, kind)
        self.title = f"{kind_label} {self.cx}, {self.cz}"
        self.tooltip = label_text or f"{self.region_path}  (chunk {self.cx}, {self.cz})"
        self.key = f"chunk:{os.path.normcase(self.region_path)}:{index}"
        self.mtime = 0.0

    @property
    def path(self) -> str:
        return self.region_path

    def load(self):
        reg = region.RegionFile(self.region_path)
        self.mtime = os.path.getmtime(self.region_path)
        return reg.read_chunk(self.index), ""

    def changed_on_disk(self) -> bool:
        return os.path.exists(self.region_path) and os.path.getmtime(self.region_path) != self.mtime

    def save(self, root, name: str, backup) -> None:
        if root.tag_id != TAG_COMPOUND:
            raise ValueError("A chunk must be a compound")
        if backup:
            backup.protect(self.region_path)
        ed = region.RegionEditor(self.region_path)
        ed.put(self.index, root)
        ed.save()
        self.mtime = os.path.getmtime(self.region_path)


# --------------------------------------------------------------------------
# Dialogs
# --------------------------------------------------------------------------

class SnbtEdit(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setFont(theme.mono_font(10))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 2)


class SnbtDialog(FormDialog):
    """Edit any tag as SNBT text with live validation."""

    def __init__(self, parent, title: str, tag, hint: str = "", required_type: int | None = None):
        super().__init__(parent, title, "Apply")
        self.resize(760, 560)
        self.required_type = required_type
        if hint:
            self.lay.addWidget(label(hint, "Muted", wrap=True))
        self.edit = SnbtEdit()
        self.edit.setPlainText(snbt.to_snbt(tag, indent=2) if tag is not None else "")
        self.lay.addWidget(self.edit, 1)
        row = QHBoxLayout()
        self.status = label("", "Muted", wrap=True)
        row.addWidget(self.status, 1)
        fmt = button("Format", "text", kind="ghost", slot=self._format)
        compact = button("Compact", "minus", kind="ghost", slot=self._compact)
        row.addWidget(fmt)
        row.addWidget(compact)
        self.lay.addLayout(row)
        self.lay.addWidget(self.buttons)
        self.result_tag = None
        self._timer = QTimer(self, singleShot=True, interval=250, timeout=self._validate)
        self.edit.textChanged.connect(self._timer.start)
        self._validate()

    def _parse(self):
        return snbt.parse_snbt(self.edit.toPlainText())

    def _validate(self) -> bool:
        t = theme.current()
        okb = self.buttons.buttons()[0]
        try:
            tag = self._parse()
        except (snbt.SNBTError, nbt.NBTError, ValueError) as exc:
            self.status.setText(f"<span style='color:{t.danger}'>✖ {exc}</span>")
            okb.setEnabled(False)
            self._highlight(getattr(exc, "pos", None))
            return False
        if self.required_type is not None and tag.tag_id != self.required_type:
            self.status.setText(f"<span style='color:{t.danger}'>✖ Must be a "
                                f"{nbt.TAG_NAMES[self.required_type]} here</span>")
            okb.setEnabled(False)
            return False
        self.status.setText(f"<span style='color:{t.accent}'>✔ Valid {nbt.TAG_NAMES[tag.tag_id]}</span>")
        okb.setEnabled(True)
        self._highlight(None)
        return True

    def _highlight(self, pos):
        sel = []
        if pos is not None:
            from PySide6.QtWidgets import QTextEdit
            cur = self.edit.textCursor()
            cur.setPosition(min(pos, len(self.edit.toPlainText())))
            cur.movePosition(cur.MoveOperation.NextCharacter, cur.MoveMode.KeepAnchor)
            es = QTextEdit.ExtraSelection()
            es.cursor = cur
            f = QTextCharFormat()
            f.setBackground(QColor(theme.current().danger))
            es.format = f
            sel.append(es)
        self.edit.setExtraSelections(sel)

    def _format(self):
        try:
            self.edit.setPlainText(snbt.to_snbt(self._parse(), indent=2))
        except Exception:
            pass

    def _compact(self):
        try:
            self.edit.setPlainText(snbt.to_snbt(self._parse()))
        except Exception:
            pass

    def accept(self) -> None:
        if not self._validate():
            return
        self.result_tag = self._parse()
        super().accept()


class StringDialog(FormDialog):
    def __init__(self, parent, title: str, text: str):
        super().__init__(parent, title, "Apply")
        self.resize(620, 420)
        self.edit = SnbtEdit()
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.edit.setPlainText(text)
        self.lay.addWidget(self.edit, 1)
        self.lay.addWidget(self.buttons)


class ValueDelegate(QStyledItemDelegate):
    def __init__(self, editor: "NbtEditor"):
        super().__init__(editor.tree)
        self.editor = editor

    def createEditor(self, parent, option, index):
        if index.column() == COL_VALUE:
            model = index.model()
            t = model.tag(model.node(index))
            if t.tag_id == TAG_STRING and ("\n" in t or "\r" in t):
                # Multi-line text cannot be edited in a single-line box; use the text dialog.
                QTimer.singleShot(0, lambda i=QModelIndex(index): self.editor.edit_string(i))
                return None
        ed = QLineEdit(parent)
        ed.setFrame(False)
        if index.column() == COL_VALUE:
            ed.setFont(theme.mono_font(9.5))
        return ed

    def setEditorData(self, editor, index):
        editor.setText(str(index.data(Qt.ItemDataRole.EditRole) or ""))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, editor.text(), Qt.ItemDataRole.EditRole)


# --------------------------------------------------------------------------
# Editor widget
# --------------------------------------------------------------------------

class NbtEditor(QWidget):
    dirty_changed = Signal(bool)
    status = Signal(str)

    def __init__(self, document: NbtDocument, saver=None, parent=None):
        super().__init__(parent)
        self.document = document
        # saver(editor, write, on_done): runs write() after backing up the world; None = write directly
        self.saver = saver
        root, name = document.load()
        self.model = NbtModel(root, name, self)
        self.model.changed.connect(self._on_changed)
        self.model.message.connect(self._flash)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(2)
        self.b_save = tool_button("save", "Save (Ctrl+S)", self.save)
        self.b_undo = tool_button("undo", "Undo (Ctrl+Z)", self.undo)
        self.b_redo = tool_button("redo", "Redo (Ctrl+Y)", self.redo)
        bar.setSpacing(0)
        self.b_add = tool_button("plus", "Add tag (Insert)")
        self.b_add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add_menu = QMenu(self)
        self.add_menu.aboutToShow.connect(self._fill_add_menu)
        self.b_add.setMenu(self.add_menu)
        self.b_del = tool_button("trash", "Delete (Del)", self.delete)
        self.b_ren = tool_button("edit", "Rename (F2)", self.rename)
        self.b_dup = tool_button("duplicate", "Duplicate (Ctrl+D)", self.duplicate)
        self.b_up = tool_button("up", "Move up (Alt+Up)", lambda: self.move(-1))
        self.b_down = tool_button("down", "Move down (Alt+Down)", lambda: self.move(1))
        self.b_copy = tool_button("copy", "Copy as SNBT (Ctrl+C)", self.copy)
        self.b_paste = tool_button("paste", "Paste (Ctrl+V)", self.paste)
        self.b_snbt = tool_button("text", "Edit as SNBT text (Ctrl+E)", self.edit_snbt)
        self.b_exp = tool_button("expand", "Expand all below selection", self.expand_all)
        self.b_col = tool_button("collapse", "Collapse all", self.collapse_all)
        for w in (self.b_save, None, self.b_undo, self.b_redo, None, self.b_add, self.b_del, self.b_ren, self.b_dup,
                  self.b_up, self.b_down, None, self.b_copy, self.b_paste, self.b_snbt, None, self.b_exp, self.b_col):
            if w is None:
                sep = QLabel()
                sep.setFixedSize(8, 20)
                bar.addWidget(sep)
            else:
                bar.addWidget(w)
        bar.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find name or value…  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setMinimumWidth(90)
        self.search.setMaximumWidth(260)
        self.search.returnPressed.connect(lambda: self.find_next(1))
        self.search.textChanged.connect(self._search_changed)
        bar.addWidget(self.search)
        self.b_prev = tool_button("up", "Previous match (Shift+F3)", lambda: self.find_next(-1))
        self.b_next = tool_button("down", "Next match (F3)", lambda: self.find_next(1))
        bar.addWidget(self.b_prev)
        bar.addWidget(self.b_next)
        self.match_label = label("", "Muted")
        self.match_label.setMinimumWidth(0)
        bar.addWidget(self.match_label)
        lay.addLayout(bar)

        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setItemDelegate(ValueDelegate(self))
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed |
                                  QAbstractItemView.EditTrigger.SelectedClicked)
        self.tree.setIconSize(QSize(26, 16))
        self.tree.setIndentation(18)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.doubleClicked.connect(self._double_clicked)
        hdr = self.tree.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(COL_VALUE, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(COL_TYPE, QHeaderView.ResizeMode.Interactive)
        hdr.resizeSection(COL_NAME, 300)
        hdr.resizeSection(COL_TYPE, 130)
        self.tree.selectionModel().currentChanged.connect(self._current_changed)
        lay.addWidget(self.tree, 1)

        self.path_label = label("", "Muted")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.path_label)

        self._matches: list[tuple] = []
        self._match_pos = -1
        self._shortcuts()
        if self.model.root_tag.tag_id in CONTAINERS and len(self.model.root_tag) <= 60:
            self.tree.expandToDepth(0)
        self._update_actions()

    # -- plumbing ------------------------------------------------------------
    def _shortcuts(self) -> None:
        def sc(seq, fn):
            s = QShortcut(QKeySequence(seq), self)
            s.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            s.activated.connect(fn)

        sc(QKeySequence.StandardKey.Save, self.save)
        sc(QKeySequence.StandardKey.Undo, self.undo)
        sc("Ctrl+Y", self.redo)
        sc("Ctrl+Shift+Z", self.redo)
        sc(QKeySequence.StandardKey.Find, lambda: (self.search.setFocus(), self.search.selectAll()))
        sc("F3", lambda: self.find_next(1))
        sc("Shift+F3", lambda: self.find_next(-1))
        sc("Ctrl+E", self.edit_snbt)
        sc("Ctrl+D", self.duplicate)
        sc("Alt+Up", lambda: self.move(-1))
        sc("Alt+Down", lambda: self.move(1))
        sc("Insert", lambda: self.add_menu.exec(self.b_add.mapToGlobal(self.b_add.rect().bottomLeft())))
        for seq, fn in (("Delete", self.delete), ("F2", self.rename), ("Ctrl+C", self.copy),
                        ("Ctrl+V", self.paste)):
            s = QShortcut(QKeySequence(seq), self.tree)
            s.setContext(Qt.ShortcutContext.WidgetShortcut)
            s.activated.connect(fn)

    def current(self) -> QModelIndex:
        idx = self.tree.currentIndex()
        return idx.siblingAtColumn(0) if idx.isValid() else idx

    def _flash(self, msg: str) -> None:
        self.status.emit(msg)
        t = theme.current()
        self.path_label.setText(f"<span style='color:{t.danger}'>{msg}</span>")

    def _on_changed(self) -> None:
        self._update_actions()
        self.dirty_changed.emit(self.model.dirty)

    def _current_changed(self, cur: QModelIndex, _prev=None) -> None:
        self._update_actions()
        if cur.isValid():
            node = self.model.node(cur)
            t = self.model.tag(node)
            extra = ""
            if t.tag_id == TAG_LIST and len(t):
                extra = f" of {nbt.TAG_NAMES.get(t.subtype)}"
            self.path_label.setText(f"{self.model.path_text(node)}   ·   {nbt.TAG_NAMES[t.tag_id]}{extra}")
        else:
            self.path_label.setText("")

    def _update_actions(self) -> None:
        idx = self.current()
        has = idx.isValid()
        self.b_save.setEnabled(self.model.dirty)
        self.b_undo.setEnabled(self.model.can_undo())
        self.b_redo.setEnabled(self.model.can_redo())
        self.b_del.setEnabled(has)
        self.b_dup.setEnabled(has)
        self.b_up.setEnabled(has and idx.row() > 0)
        self.b_down.setEnabled(has and idx.row() < self.model.rowCount(idx.parent()) - 1)
        ren = has and self.model.parent_type(self.model.node(idx)) == TAG_COMPOUND
        self.b_ren.setEnabled(ren)

    def _container_for_insert(self) -> tuple[QModelIndex, int]:
        """Where 'Add' / 'Paste' put new tags: inside a selected container, else after the selection."""
        idx = self.current()
        if not idx.isValid():
            return QModelIndex(), self.model.rowCount(QModelIndex())
        t = self.model.tag(self.model.node(idx))
        if t.tag_id in CONTAINERS:
            return idx, self.model.rowCount(idx)
        return idx.parent(), idx.row() + 1

    def select(self, idx: QModelIndex, edit_col: int | None = None) -> None:
        if not idx.isValid():
            return
        self.tree.setCurrentIndex(idx)
        self.tree.scrollTo(idx)
        if edit_col is not None:
            self.tree.edit(idx.siblingAtColumn(edit_col))

    # -- actions ---------------------------------------------------------------
    def _fill_add_menu(self, menu: QMenu | None = None) -> None:
        menu = menu if isinstance(menu, QMenu) else self.add_menu
        menu.clear()
        parent, _row = self._container_for_insert()
        ptag = self.model.tag(self.model.node(parent))
        allowed = ADDABLE
        if ptag.tag_id == TAG_LIST and len(ptag):
            allowed = [ptag.subtype]
        elif ptag.tag_id in ARRAY_TYPES:
            allowed = [ARRAY_ELEMENT[ptag.tag_id]]
        where = "list" if ptag.tag_id == TAG_LIST else ("array" if ptag.tag_id in ARRAY_TYPES else "compound")
        head = menu.addAction(f"Add to {where}")
        head.setEnabled(False)
        for tid in allowed:
            a = menu.addAction(type_badge(tid), nbt.TAG_NAMES[tid])
            a.triggered.connect(lambda _c=False, t=tid: self.add(t))

    def add(self, tag_id: int) -> None:
        parent, row = self._container_for_insert()
        default_names = {nbt.TAG_COMPOUND: "compound", nbt.TAG_LIST: "list", nbt.TAG_STRING: "text"}
        try:
            new_idx = self.model.insert(parent, row, nbt.new_tag(tag_id),
                                        name=default_names.get(tag_id, nbt.TAG_NAMES[tag_id].lower().replace(" ", "_")))
        except ValueError as exc:
            self._flash(str(exc))
            return
        self.tree.expand(parent)
        ptag = self.model.tag(self.model.node(parent))
        self.select(new_idx, COL_NAME if ptag.tag_id == TAG_COMPOUND else
                    (COL_VALUE if tag_id not in CONTAINERS else None))

    def delete(self) -> None:
        idx = self.current()
        if not idx.isValid():
            return
        row, parent = idx.row(), idx.parent()
        self.model.remove(idx)
        n = self.model.rowCount(parent)
        if n:
            self.select(self.model.index(min(row, n - 1), 0, parent))
        elif parent.isValid():
            self.select(parent)

    def rename(self) -> None:
        idx = self.current()
        if idx.isValid() and self.model.parent_type(self.model.node(idx)) == TAG_COMPOUND:
            self.tree.edit(idx.siblingAtColumn(COL_NAME))

    def duplicate(self) -> None:
        idx = self.current()
        if not idx.isValid():
            return
        node = self.model.node(idx)
        tag = nbt.copy_tag(self.model.tag(node))
        name = node.key if isinstance(node.key, str) else None
        try:
            new = self.model.insert(idx.parent(), idx.row() + 1, tag, name=(name + "_copy") if name is not None else None)
        except ValueError as exc:
            self._flash(str(exc))
            return
        self.select(new)

    def move(self, delta: int) -> None:
        idx = self.current()
        if idx.isValid():
            self.select(self.model.move(idx, delta))

    def copy(self) -> None:
        idx = self.current()
        if not idx.isValid():
            tag, name = self.model.root_tag, self.model.root_name
        else:
            node = self.model.node(idx)
            tag, name = self.model.tag(node), node.key if isinstance(node.key, str) else None
        text = snbt.to_snbt(tag)
        md = QMimeData()
        md.setText(text)
        md.setData(MIME, json.dumps({"name": name, "snbt": text}).encode("utf-8"))
        QGuiApplication.clipboard().setMimeData(md)
        self.status.emit(f"Copied {nbt.TAG_NAMES[tag.tag_id]} to the clipboard")

    def paste(self) -> None:
        md = QGuiApplication.clipboard().mimeData()
        name = None
        if md.hasFormat(MIME):
            try:
                info = json.loads(bytes(md.data(MIME)).decode("utf-8"))
                text, name = info["snbt"], info.get("name")
            except (ValueError, KeyError):
                text = md.text()
        else:
            text = md.text()
        if not text.strip():
            self._flash("The clipboard is empty")
            return
        try:
            tag = snbt.parse_snbt(text)
        except (snbt.SNBTError, nbt.NBTError) as exc:
            self._flash(f"Clipboard is not valid SNBT: {exc}")
            return
        parent, row = self._container_for_insert()
        try:
            new = self.model.insert(parent, row, tag, name=name or "pasted")
        except ValueError as exc:
            self._flash(str(exc))
            return
        self.tree.expand(parent)
        self.select(new)

    def edit_snbt(self) -> None:
        idx = self.current()
        node = self.model.node(idx)
        tag = self.model.tag(node)
        where = self.model.path_text(node) if idx.isValid() else "the whole document"
        required = None
        if idx.isValid():
            ptype = self.model.parent_type(node)
            ptag = self.model.tag(node.parent)
            if ptype == TAG_LIST and len(ptag) > 1:
                required = ptag.subtype
            elif ptype in ARRAY_TYPES:
                required = ARRAY_ELEMENT[ptype]
        dlg = SnbtDialog(self, "Edit as SNBT", tag, f"Editing {where}. Changes apply when you press Apply.",
                         required)
        if dlg.exec() and dlg.result_tag is not None:
            if nbt.tags_equal(dlg.result_tag, tag):
                return
            try:
                new = self.model.replace(idx, dlg.result_tag)
            except (ValueError, nbt.NBTError) as exc:
                self._flash(str(exc))
                return
            if new.isValid():
                self.select(new)
                self.tree.expand(new)

    def edit_string(self, idx: QModelIndex) -> None:
        node = self.model.node(idx)
        tag = self.model.tag(node)
        dlg = StringDialog(self, f"Edit text – {self.model.path_text(node)}", str(tag))
        if dlg.exec():
            self.model.setData(idx.siblingAtColumn(COL_VALUE), dlg.edit.toPlainText())

    def change_type(self, tag_id: int) -> None:
        idx = self.current()
        try:
            self.select(self.model.change_type(idx, tag_id))
        except (ValueError, nbt.NBTError) as exc:
            self._flash(str(exc))

    def expand_all(self) -> None:
        idx = self.current()
        if idx.isValid():
            self.tree.expandRecursively(idx)
        else:
            self.tree.expandAll()

    def collapse_all(self) -> None:
        self.tree.collapseAll()

    def undo(self) -> None:
        self._with_state(self.model.undo)

    def redo(self) -> None:
        self._with_state(self.model.redo)

    def _with_state(self, fn) -> None:
        expanded = self._expanded_paths()
        cur = self.current()
        cur_path = self.model.data(cur, PathRole) if cur.isValid() else None
        fn()
        for p in expanded:
            idx = self.model.index_for_path(p)
            if idx.isValid():
                self.tree.expand(idx)
        if cur_path:
            idx = self.model.index_for_path(cur_path)
            if idx.isValid():
                self.select(idx)

    def _expanded_paths(self) -> list[tuple]:
        out = []

        def walk(parent):
            for r in range(self.model.rowCount(parent)):
                idx = self.model.index(r, 0, parent)
                if self.tree.isExpanded(idx):
                    out.append(self.model.data(idx, PathRole))
                    walk(idx)

        walk(QModelIndex())
        return out

    # -- search --------------------------------------------------------------------
    def _search_changed(self, _text: str) -> None:
        self._matches = []
        self._match_pos = -1
        self.match_label.setText("")

    def find_next(self, step: int) -> None:
        text = self.search.text()
        if not text:
            return
        if not self._matches:
            self._matches = self.model.find(text)
            self._match_pos = -1 if step > 0 else 0
        if not self._matches:
            self.match_label.setText("no matches")
            return
        self._match_pos = (self._match_pos + step) % len(self._matches)
        idx = self.model.index_for_path(self._matches[self._match_pos])
        if idx.isValid():
            p = idx.parent()
            while p.isValid():
                self.tree.expand(p)
                p = p.parent()
            self.select(idx)
        self.match_label.setText(f"{self._match_pos + 1} of {len(self._matches)}")

    # -- context menu ----------------------------------------------------------------
    def _context_menu(self, pos) -> None:
        idx = self.tree.indexAt(pos)
        if idx.isValid():
            self.tree.setCurrentIndex(idx)
        idx = self.current()
        m = QMenu(self)
        node = self.model.node(idx)
        t = self.model.tag(node)

        def act(text, icon_name, fn, enabled=True, shortcut=""):
            a = QAction(icons.icon(icon_name, theme.current().text), text, m)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.setEnabled(enabled)
            a.triggered.connect(fn)
            m.addAction(a)
            return a

        add = m.addMenu(icons.icon("plus", theme.current().text), "Add tag")
        self._fill_add_menu(add)
        if idx.isValid():
            if t.tag_id not in CONTAINERS:
                act("Edit value", "edit", lambda: self._edit_value(idx), shortcut="Enter")
            if self.model.parent_type(node) == TAG_COMPOUND:
                act("Rename", "edit", self.rename, shortcut="F2")
            act("Duplicate", "duplicate", self.duplicate, shortcut="Ctrl+D")
            if self.model.parent_type(node) not in (TAG_LIST,) + ARRAY_TYPES:
                conv = m.addMenu("Change type")
                targets = []
                if t.tag_id in NUMERIC:
                    targets = [x for x in NUMERIC if x != t.tag_id] + [TAG_STRING]
                elif t.tag_id == TAG_STRING:
                    targets = list(NUMERIC)
                elif t.tag_id == TAG_LIST:
                    targets = list(ARRAY_TYPES) + ([TAG_COMPOUND] if not len(t) else [])
                elif t.tag_id in ARRAY_TYPES:
                    targets = [x for x in ARRAY_TYPES if x != t.tag_id] + [TAG_LIST]
                elif t.tag_id == TAG_COMPOUND and not len(t):
                    targets = [TAG_LIST]
                for tid in targets:
                    a = conv.addAction(type_badge(tid), nbt.TAG_NAMES[tid])
                    a.triggered.connect(lambda _c=False, x=tid: self.change_type(x))
                conv.setEnabled(bool(targets))
            m.addSeparator()
            act("Move up", "up", lambda: self.move(-1), idx.row() > 0, "Alt+Up")
            act("Move down", "down", lambda: self.move(1), idx.row() < self.model.rowCount(idx.parent()) - 1,
                "Alt+Down")
        if t.tag_id == TAG_COMPOUND and len(t) > 1:
            act("Sort keys A–Z", "text", lambda: self.model.sort_keys(idx))
        m.addSeparator()
        act("Copy as SNBT", "copy", self.copy, shortcut="Ctrl+C")
        act("Paste", "paste", self.paste, shortcut="Ctrl+V")
        act("Edit as SNBT…", "text", self.edit_snbt, shortcut="Ctrl+E")
        if idx.isValid() and t.tag_id == nbt.TAG_INT_ARRAY and len(t) == 4:
            from ..core.world import uuid_from_ints
            u = uuid_from_ints(t)
            act(f"Copy UUID ({u[:8]}…)", "copy", lambda: QGuiApplication.clipboard().setText(u))
        if idx.isValid():
            m.addSeparator()
            act("Expand all below", "expand", self.expand_all)
            act("Delete", "trash", self.delete, shortcut="Del")
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _edit_value(self, idx: QModelIndex) -> None:
        t = self.model.tag(self.model.node(idx))
        if t.tag_id == TAG_STRING and ("\n" in t or len(t) > 120):
            self.edit_string(idx)
        else:
            self.tree.edit(idx.siblingAtColumn(COL_VALUE))

    def _double_clicked(self, idx: QModelIndex) -> None:
        idx0 = idx.siblingAtColumn(0)
        t = self.model.tag(self.model.node(idx0))
        if t.tag_id in CONTAINERS:
            return  # default expand / collapse
        if idx.column() == COL_NAME and self.model.parent_type(self.model.node(idx0)) == TAG_COMPOUND:
            self.tree.edit(idx0)
            return
        self._edit_value(idx0)

    # -- saving ------------------------------------------------------------------------
    def save(self, on_done=None) -> bool:
        """Save (after a full world backup when a saver is set).  ``on_done(ok)`` is called when finished.
        Returns False if the save was refused before it started."""
        if not self.model.dirty:
            if on_done:
                on_done(True)
            return True
        root = find_world_root(self.document.path)
        if root and is_world_locked(root):
            error(self, "World is open in Minecraft",
                  "Minecraft (or a server) has this world open and would overwrite the file. Leave the world "
                  "first, then save again.")
            return False
        if self.document.changed_on_disk():
            if not confirm(self, "File changed on disk",
                           f"{self.document.title} was changed by another program (is Minecraft running?) after "
                           "it was opened here.", "Overwrite anyway", danger=True,
                           detail="Saving now replaces those changes with the version shown in Bonsai."):
                return False
        if self.saver is None:
            try:
                self.write_now()
            except Exception as exc:
                error(self, "Could not save", f"Saving {self.document.title} failed.", str(exc))
                if on_done:
                    on_done(False)
                return False
            if on_done:
                on_done(True)
            return True
        return self.saver(self, self.write_now, on_done)

    def write_now(self) -> None:
        self.document.save(self.model.root_tag, self.model.root_name, None)
        self.model.mark_saved()
        self.status.emit(f"Saved {self.document.title}")

    def reload(self) -> None:
        root, name = self.document.load()
        self.model.reset_root(root, name)
        self.tree.expandToDepth(0)
