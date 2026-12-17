"""Qt item model over an NBT tree, with exact-type editing and snapshot undo/redo."""
from __future__ import annotations

import zlib

import numpy as np
from functools import lru_cache

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap

from ..core import nbt, snbt
from ..core.nbt import (TAG_BYTE, TAG_BYTE_ARRAY, TAG_COMPOUND, TAG_DOUBLE, TAG_FLOAT, TAG_INT, TAG_INT_ARRAY,
                        TAG_LIST, TAG_LONG, TAG_LONG_ARRAY, TAG_SHORT, TAG_STRING)
from ..core.world import uuid_from_ints
from . import theme

ARRAY_TYPES = (TAG_BYTE_ARRAY, TAG_INT_ARRAY, TAG_LONG_ARRAY)
CONTAINERS = (TAG_COMPOUND, TAG_LIST) + ARRAY_TYPES
NUMERIC = (TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG, TAG_FLOAT, TAG_DOUBLE)
ARRAY_ELEMENT = {TAG_BYTE_ARRAY: TAG_BYTE, TAG_INT_ARRAY: TAG_INT, TAG_LONG_ARRAY: TAG_LONG}
SHORT_NAMES = {TAG_BYTE: "B", TAG_SHORT: "S", TAG_INT: "I", TAG_LONG: "L", TAG_FLOAT: "F", TAG_DOUBLE: "D",
               TAG_STRING: "“”", TAG_LIST: "[ ]", TAG_COMPOUND: "{ }", TAG_BYTE_ARRAY: "B[]",
               TAG_INT_ARRAY: "I[]", TAG_LONG_ARRAY: "L[]", 0: "∅"}
TYPE_COLORS = {TAG_BYTE: "#5ba8f5", TAG_SHORT: "#5ba8f5", TAG_INT: "#4f8ff0", TAG_LONG: "#7a7ff7",
               TAG_FLOAT: "#3fc1c9", TAG_DOUBLE: "#36a9b8", TAG_STRING: "#f0a35b", TAG_LIST: "#b07ff0",
               TAG_COMPOUND: "#6ccb8a", TAG_BYTE_ARRAY: "#e0748f", TAG_INT_ARRAY: "#e0748f",
               TAG_LONG_ARRAY: "#e0748f", 0: "#888888"}

COL_NAME, COL_VALUE, COL_TYPE = 0, 1, 2
PathRole = Qt.ItemDataRole.UserRole + 1
TypeRole = Qt.ItemDataRole.UserRole + 2


@lru_cache(maxsize=64)
def type_badge(tag_id: int, dpr: float = 2.0) -> QPixmap:
    w, h = 26, 16
    img = QImage(int(w * dpr), int(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(dpr, dpr)
    col = QColor(TYPE_COLORS.get(tag_id, "#888"))
    bg = QColor(col)
    bg.setAlpha(46)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 4, 4)
    f = QFont(theme.mono_font_family())
    f.setPixelSize(9 if len(SHORT_NAMES.get(tag_id, "?")) > 2 else 10)
    f.setBold(True)
    p.setFont(f)
    p.setPen(col)
    p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, SHORT_NAMES.get(tag_id, "?"))
    p.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(dpr)
    return pm


def value_text(tag) -> str:
    """Exact editable text of a scalar."""
    tid = tag.tag_id
    if tid == TAG_FLOAT:
        return snbt._float_text(float(tag), "", True)
    if tid == TAG_DOUBLE:
        return snbt._float_text(float(tag), "", False)
    if tid == TAG_STRING:
        return str(tag)
    return str(int(tag))


def parse_scalar(tag_id: int, text: str):
    """Text -> tag of the given scalar type.  Raises ValueError with a readable message."""
    if tag_id == TAG_STRING:
        if len(nbt.encode_mutf8(text)) > 0xFFFF:
            raise ValueError("Text is too long (65,535 bytes max)")
        return nbt.String(text)
    t = text.strip().replace("_", "")
    if not t:
        raise ValueError("Enter a value")
    low = t.lower()
    if tag_id in (TAG_FLOAT, TAG_DOUBLE):
        if low[-1:] in ("f", "d") and low not in ("inf", "-inf"):
            t = t[:-1]
        try:
            v = float(t)
        except ValueError:
            raise ValueError(f"'{text}' is not a number") from None
        if tag_id == TAG_FLOAT:
            f = nbt.Float(v)
            if f != f and v == v:
                raise ValueError("Value is out of range for Float")
            if abs(float(f)) == float("inf") and abs(v) != float("inf"):
                raise ValueError("Value is out of range for Float")
            return f
        return nbt.Double(v)
    if tag_id == TAG_BYTE and low in ("true", "false"):
        return nbt.Byte(1 if low == "true" else 0)
    suffix = {TAG_BYTE: "b", TAG_SHORT: "s", TAG_LONG: "l"}.get(tag_id)
    if suffix and low.endswith(suffix) and not low.startswith(("0x", "-0x")):
        t = t[:-1]
    try:
        neg = t.startswith("-")
        body = t[1:] if neg or t.startswith("+") else t
        v = int(body[2:], 16) if body.lower().startswith("0x") else int(body, 10)
        v = -v if neg else v
    except ValueError:
        raise ValueError(f"'{text}' is not a whole number") from None
    cls = nbt.TAG_CLASSES[tag_id]
    try:
        return cls(v)
    except nbt.NBTError as exc:
        raise ValueError(str(exc)) from None


def summary(tag) -> str:
    tid = tag.tag_id
    if tid == TAG_COMPOUND:
        n = len(tag)
        return f"{n} entr{'y' if n == 1 else 'ies'}"
    if tid == TAG_LIST:
        if not len(tag):
            return "empty list"
        return f"{len(tag)} × {nbt.TAG_NAMES.get(tag.subtype, '?')}"
    if tid in ARRAY_TYPES:
        n = len(tag)
        head = ", ".join(str(v) for v in tag.values[:6].tolist())
        more = ", …" if n > 6 else ""
        return f"{n} value{'s' if n != 1 else ''}  [{head}{more}]"
    if tid == TAG_STRING:
        s = str(tag)
        return s.replace("\n", "↵").replace("\r", "")
    return value_text(tag)


class Node:
    __slots__ = ("parent", "key", "row", "children")

    def __init__(self, parent: "Node | None", key, row: int):
        self.parent = parent
        self.key = key          # str (compound), int (list / array index) or None (root)
        self.row = row
        self.children: list[Node] | None = None


class NbtModel(QAbstractItemModel):
    changed = Signal()             # any edit
    message = Signal(str)          # validation problems for the status line

    def __init__(self, root_tag, root_name: str = "", parent=None):
        super().__init__(parent)
        self.root_tag = root_tag
        self.root_name = root_name
        self._root = Node(None, None, 0)
        self._undo: list[bytes] = []
        self._redo: list[bytes] = []
        self._saved_depth = 0

    # -- snapshots ----------------------------------------------------------
    def _snapshot(self) -> bytes:
        return zlib.compress(nbt.write_named_tag(self.root_tag, self.root_name), 1)

    def _checkpoint(self) -> None:
        self._undo.append(self._snapshot())
        if len(self._undo) > 300:
            self._undo.pop(0)
            self._saved_depth -= 1
        if self._saved_depth > len(self._undo) - 1 and self._redo:
            self._saved_depth = -1
        self._redo.clear()

    def _restore(self, snap: bytes) -> None:
        name, tag, _ = nbt.read_named_tag(zlib.decompress(snap))
        self.beginResetModel()
        self.root_tag, self.root_name = tag, name
        self._root = Node(None, None, 0)
        self.endResetModel()
        self.changed.emit()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if self._undo:
            self._redo.append(self._snapshot())
            self._restore(self._undo.pop())

    def redo(self) -> None:
        if self._redo:
            self._undo.append(self._snapshot())
            self._restore(self._redo.pop())

    @property
    def dirty(self) -> bool:
        return len(self._undo) != self._saved_depth

    def mark_saved(self) -> None:
        self._saved_depth = len(self._undo)
        self.changed.emit()

    def reset_root(self, tag, name: str = "") -> None:
        """Replace the whole document (e.g. after reloading from disk)."""
        self.beginResetModel()
        self.root_tag, self.root_name = tag, name
        self._root = Node(None, None, 0)
        self._undo.clear()
        self._redo.clear()
        self._saved_depth = 0
        self.endResetModel()
        self.changed.emit()

    # -- node helpers --------------------------------------------------------
    def node(self, index: QModelIndex) -> Node:
        return index.internalPointer() if index.isValid() else self._root

    def tag(self, node: Node):
        """The tag at ``node`` (for array elements: the element's int value wrapped in its tag type)."""
        if node.parent is None:
            return self.root_tag
        ptag = self.tag(node.parent)
        if ptag.tag_id in ARRAY_TYPES:
            return nbt.TAG_CLASSES[ARRAY_ELEMENT[ptag.tag_id]](ptag[node.key])
        return ptag[node.key]

    def tag_type(self, node: Node) -> int:
        return self.tag(node).tag_id

    def _children(self, node: Node) -> list[Node]:
        if node.children is None:
            t = self.tag(node)
            tid = t.tag_id
            if tid == TAG_COMPOUND:
                node.children = [Node(node, k, i) for i, k in enumerate(t.keys())]
            elif tid == TAG_LIST or tid in ARRAY_TYPES:
                node.children = [Node(node, i, i) for i in range(len(t))]
            else:
                node.children = []
        return node.children

    def _renumber(self, node: Node) -> None:
        if node.children is None:
            return
        t = self.tag(node)
        indexed = t.tag_id != TAG_COMPOUND
        for i, ch in enumerate(node.children):
            ch.row = i
            if indexed:
                ch.key = i

    def path(self, node: Node) -> tuple:
        out = []
        while node.parent is not None:
            out.append(node.key)
            node = node.parent
        return tuple(reversed(out))

    def index_for_path(self, path) -> QModelIndex:
        node = self._root
        idx = QModelIndex()
        for key in path:
            kids = self._children(node)
            found = None
            for ch in kids:
                if ch.key == key:
                    found = ch
                    break
            if found is None:
                return idx
            node = found
            idx = self.createIndex(found.row, 0, found)
        return idx

    def path_text(self, node: Node) -> str:
        parts = []
        for k in self.path(node):
            parts.append(f"[{k}]" if isinstance(k, int) else (k if k else '""'))
        return " › ".join(parts) if parts else (self.root_name or "(root)")

    # -- Qt model API -----------------------------------------------------------
    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        pnode = self.node(parent)
        kids = self._children(pnode)
        if 0 <= row < len(kids):
            return self.createIndex(row, column, kids[row])
        return QModelIndex()

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:
        if not index.isValid():
            return QModelIndex()
        node: Node = index.internalPointer()
        p = node.parent
        if p is None or p.parent is None:
            return QModelIndex()
        return self.createIndex(p.row, 0, p)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.column() > 0:
            return 0
        node = self.node(parent)
        if node.children is not None:
            return len(node.children)
        t = self.tag(node)
        if t.tag_id in CONTAINERS:
            return len(t)
        return 0

    def hasChildren(self, parent: QModelIndex = QModelIndex()) -> bool:
        node = self.node(parent)
        t = self.tag(node)
        return t.tag_id in CONTAINERS and len(t) > 0

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 3

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("Name", "Value", "Type")[section]
        return None

    def parent_type(self, node: Node) -> int | None:
        return self.tag(node.parent).tag_id if node.parent is not None else None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        node: Node = index.internalPointer()
        tid = self.tag_type(node)
        if index.column() == COL_NAME and self.parent_type(node) == TAG_COMPOUND:
            f |= Qt.ItemFlag.ItemIsEditable
        if index.column() == COL_VALUE and tid not in CONTAINERS:
            f |= Qt.ItemFlag.ItemIsEditable
        return f

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        node: Node = index.internalPointer()
        t = self.tag(node)
        tid = t.tag_id
        col = index.column()
        th = theme.current()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_NAME:
                if isinstance(node.key, int):
                    return f"[{node.key}]"
                return node.key if node.key else '""'
            if col == COL_VALUE:
                if tid == TAG_INT_ARRAY and len(t) == 4 and isinstance(node.key, str) and                         ("uuid" in node.key.lower() or node.key in ("Owner", "Target", "Thrower", "owner")):
                    return f"UUID  {uuid_from_ints(t)}"
                return summary(t)
            if col == COL_TYPE:
                if tid == TAG_LIST and len(t):
                    return f"List of {nbt.TAG_NAMES.get(t.subtype, '?')}"
                return nbt.TAG_NAMES.get(tid, "?")
        elif role == Qt.ItemDataRole.EditRole:
            if col == COL_NAME:
                return node.key if isinstance(node.key, str) else ""
            if col == COL_VALUE and tid not in CONTAINERS:
                return value_text(t)
        elif role == Qt.ItemDataRole.DecorationRole and col == COL_NAME:
            return type_badge(tid)
        elif role == Qt.ItemDataRole.ForegroundRole:
            if col == COL_TYPE or (col == COL_VALUE and tid in CONTAINERS):
                return QColor(th.muted)
            if col == COL_NAME and isinstance(node.key, int):
                return QColor(th.muted)
            if col == COL_VALUE and tid == TAG_STRING:
                return QColor(TYPE_COLORS[TAG_STRING])
        elif role == Qt.ItemDataRole.FontRole and col == COL_VALUE:
            return theme.mono_font(9.5)
        elif role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_VALUE:
                if tid == TAG_INT_ARRAY and len(t) == 4:
                    return f"UUID: {uuid_from_ints(t)}"
                if tid == TAG_STRING and (len(t) > 60 or "\n" in t):
                    return str(t)[:2000]
                if tid == TAG_LONG and isinstance(node.key, str) and node.key in ("LastPlayed",):
                    import time
                    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(t) / 1000))
            if col == COL_NAME:
                return self.path_text(node)
        elif role == PathRole:
            return self.path(node)
        elif role == TypeRole:
            return tid
        return None

    def setData(self, index: QModelIndex, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if not index.isValid() or role != Qt.ItemDataRole.EditRole:
            return False
        node: Node = index.internalPointer()
        if index.column() == COL_NAME:
            return self.rename(index, str(value))
        if index.column() != COL_VALUE:
            return False
        old = self.tag(node)
        if old.tag_id in CONTAINERS:
            return False
        try:
            new = parse_scalar(old.tag_id, str(value))
        except ValueError as exc:
            self.message.emit(str(exc))
            return False
        if nbt.tags_equal(new, old) and type(new) is type(old):
            return True
        self._checkpoint()
        self._assign(node, new)
        self.dataChanged.emit(index.siblingAtColumn(0), index.siblingAtColumn(2))
        self._parents_changed(node)
        self.changed.emit()
        return True

    def _assign(self, node: Node, new) -> None:
        ptag = self.tag(node.parent)
        if ptag.tag_id in ARRAY_TYPES:
            ptag[node.key] = int(new)
        else:
            ptag[node.key] = new

    def _parents_changed(self, node: Node) -> None:
        """Refresh summaries of ancestors (e.g. array previews)."""
        p = node.parent
        while p is not None and p.parent is not None:
            idx = self.createIndex(p.row, COL_VALUE, p)
            self.dataChanged.emit(idx, idx)
            p = p.parent

    # -- structural edits --------------------------------------------------------------
    def rename(self, index: QModelIndex, new_name: str) -> bool:
        node: Node = index.internalPointer()
        ptag = self.tag(node.parent)
        if ptag.tag_id != TAG_COMPOUND or new_name == node.key:
            return new_name == node.key
        if new_name in ptag:
            self.message.emit(f"A tag named '{new_name}' already exists here")
            return False
        if len(nbt.encode_mutf8(new_name)) > 0xFFFF:
            self.message.emit("Name is too long")
            return False
        self._checkpoint()
        items = list(ptag.items())
        ptag.clear()
        for k, v in items:
            ptag[new_name if k == node.key else k] = v
        node.key = new_name
        self.dataChanged.emit(index.siblingAtColumn(0), index.siblingAtColumn(0))
        self.changed.emit()
        return True

    def unique_name(self, compound, base: str) -> str:
        if base not in compound:
            return base
        n = 2
        while f"{base}_{n}" in compound:
            n += 1
        return f"{base}_{n}"

    def insert(self, parent: QModelIndex, row: int, tag, name: str | None = None) -> QModelIndex:
        """Insert ``tag`` into the container at ``parent``.  Returns the new index."""
        pnode = self.node(parent)
        ptag = self.tag(pnode)
        kids = self._children(pnode)
        row = max(0, min(row, len(kids)))
        ptid = ptag.tag_id
        if ptid == TAG_COMPOUND:
            name = self.unique_name(ptag, name if name is not None else "new")
        elif ptid == TAG_LIST:
            if len(ptag) and tag.tag_id != ptag.subtype:
                raise ValueError(f"This list holds {nbt.TAG_NAMES[ptag.subtype]} values, not "
                                 f"{nbt.TAG_NAMES[tag.tag_id]}")
        elif ptid in ARRAY_TYPES:
            if tag.tag_id not in (TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG):
                raise ValueError("Arrays can only hold whole numbers")
            info_cls = nbt.TAG_CLASSES[ARRAY_ELEMENT[ptid]]
            try:
                info_cls(int(tag))
            except nbt.NBTError as exc:
                raise ValueError(str(exc)) from None
        else:
            raise ValueError("Only compounds, lists and arrays can hold child tags")
        self._checkpoint()
        self.beginInsertRows(parent, row, row)
        if ptid == TAG_COMPOUND:
            items = list(ptag.items())
            items.insert(row, (name, tag))
            ptag.clear()
            for k, v in items:
                ptag[k] = v
            kids.insert(row, Node(pnode, name, row))
        elif ptid == TAG_LIST:
            if not len(ptag):
                ptag.subtype = tag.tag_id
            list.insert(ptag, row, tag)
            kids.insert(row, Node(pnode, row, row))
        else:
            arr = ptag.values
            ptag._a = np.insert(arr, row, int(tag)).astype(arr.dtype)
            kids.insert(row, Node(pnode, row, row))
        self._renumber(pnode)
        self.endInsertRows()
        self._refresh_container(pnode)
        self.changed.emit()
        return self.createIndex(row, 0, kids[row])

    def remove(self, index: QModelIndex) -> None:
        node: Node = index.internalPointer()
        pnode = node.parent
        ptag = self.tag(pnode)
        kids = self._children(pnode)
        row = node.row
        self._checkpoint()
        self.beginRemoveRows(self.parent(index), row, row)
        if ptag.tag_id == TAG_COMPOUND:
            del ptag[node.key]
        elif ptag.tag_id == TAG_LIST:
            list.pop(ptag, row)
            if not len(ptag):
                ptag.subtype = nbt.TAG_END
        else:
            ptag._a = np.delete(ptag.values, row)
        kids.pop(row)
        self._renumber(pnode)
        self.endRemoveRows()
        self._refresh_container(pnode)
        self.changed.emit()

    def move(self, index: QModelIndex, delta: int) -> QModelIndex:
        node: Node = index.internalPointer()
        pnode = node.parent
        ptag = self.tag(pnode)
        kids = self._children(pnode)
        row = node.row
        new_row = row + delta
        if not 0 <= new_row < len(kids):
            return index
        self._checkpoint()
        parent_idx = self.parent(index)
        dest = new_row + 1 if delta > 0 else new_row
        self.beginMoveRows(parent_idx, row, row, parent_idx, dest)
        if ptag.tag_id == TAG_COMPOUND:
            items = list(ptag.items())
            items.insert(new_row, items.pop(row))
            ptag.clear()
            for k, v in items:
                ptag[k] = v
        elif ptag.tag_id == TAG_LIST:
            v = list.pop(ptag, row)
            list.insert(ptag, new_row, v)
        else:
            a = ptag.values
            val = a[row]
            a2 = np.delete(a, row)
            ptag._a = np.insert(a2, new_row, val).astype(a.dtype)
        kids.insert(new_row, kids.pop(row))
        self._renumber(pnode)
        self.endMoveRows()
        if ptag.tag_id != TAG_COMPOUND:
            self.dataChanged.emit(self.index(min(row, new_row), 0, parent_idx),
                                  self.index(max(row, new_row), 2, parent_idx))
        self._refresh_container(pnode)
        self.changed.emit()
        return self.createIndex(new_row, 0, kids[new_row])

    def replace(self, index: QModelIndex, new_tag) -> QModelIndex:
        """Replace the tag at ``index`` (or the root when invalid) with ``new_tag``."""
        if not index.isValid():
            self._checkpoint()
            self.beginResetModel()
            self.root_tag = new_tag
            self._root = Node(None, None, 0)
            self.endResetModel()
            self.changed.emit()
            return QModelIndex()
        node: Node = index.internalPointer()
        ptag = self.tag(node.parent)
        if ptag.tag_id == TAG_LIST and len(ptag) > 1 and new_tag.tag_id != ptag.subtype:
            raise ValueError(f"This list holds {nbt.TAG_NAMES[ptag.subtype]} values")
        if ptag.tag_id in ARRAY_TYPES:
            if new_tag.tag_id not in (TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG):
                raise ValueError("Arrays can only hold whole numbers")
            nbt.TAG_CLASSES[ARRAY_ELEMENT[ptag.tag_id]](int(new_tag))
        self._checkpoint()
        parent_idx = self.parent(index)
        row = node.row
        # Rebuild the row so its children are re-read.
        self.beginRemoveRows(parent_idx, row, row)
        kids = self._children(node.parent)
        kids.pop(row)
        self.endRemoveRows()
        if ptag.tag_id == TAG_LIST:
            if len(ptag) == 1:
                ptag.subtype = new_tag.tag_id
            ptag[row] = new_tag
        elif ptag.tag_id in ARRAY_TYPES:
            ptag[row] = int(new_tag)
        else:
            ptag[node.key] = new_tag
        self.beginInsertRows(parent_idx, row, row)
        fresh = Node(node.parent, node.key, row)
        kids.insert(row, fresh)
        self.endInsertRows()
        self._refresh_container(node.parent)
        self.changed.emit()
        return self.createIndex(row, 0, fresh)

    def change_type(self, index: QModelIndex, new_type: int) -> QModelIndex:
        node: Node = index.internalPointer()
        old = self.tag(node)
        if self.parent_type(node) in (TAG_LIST,) + ARRAY_TYPES:
            raise ValueError("Items inside lists and arrays share their container's type")
        if old.tag_id == new_type:
            return index
        if old.tag_id in NUMERIC and new_type in NUMERIC:
            v = float(old) if old.tag_id in (TAG_FLOAT, TAG_DOUBLE) else int(old)
            if new_type in (TAG_FLOAT, TAG_DOUBLE):
                new = nbt.TAG_CLASSES[new_type](float(v))
            else:
                if v != int(v):
                    raise ValueError(f"{v} is not a whole number")
                new = parse_scalar(new_type, str(int(v)))
        elif new_type == TAG_STRING and old.tag_id not in CONTAINERS:
            new = nbt.String(value_text(old))
        elif old.tag_id == TAG_STRING and new_type in NUMERIC:
            new = parse_scalar(new_type, str(old))
        elif old.tag_id in CONTAINERS and new_type in CONTAINERS and len(old) == 0:
            new = nbt.new_tag(new_type)
        elif old.tag_id == TAG_LIST and new_type in ARRAY_TYPES and old.subtype in (TAG_BYTE, TAG_SHORT, TAG_INT,
                                                                                         TAG_LONG):
            new = nbt.TAG_CLASSES[new_type]([int(v) for v in old])
        elif old.tag_id in ARRAY_TYPES and new_type == TAG_LIST:
            cls = nbt.TAG_CLASSES[ARRAY_ELEMENT[old.tag_id]]
            new = nbt.List([cls(v) for v in old], subtype=ARRAY_ELEMENT[old.tag_id])
        elif old.tag_id in ARRAY_TYPES and new_type in ARRAY_TYPES:
            try:
                new = nbt.TAG_CLASSES[new_type](old.values)
            except nbt.NBTError as exc:
                raise ValueError(str(exc)) from None
        else:
            raise ValueError(f"Cannot convert {nbt.TAG_NAMES[old.tag_id]} to {nbt.TAG_NAMES[new_type]}")
        return self.replace(index, new)

    def sort_keys(self, index: QModelIndex) -> None:
        node = self.node(index)
        t = self.tag(node)
        if t.tag_id != TAG_COMPOUND:
            return
        self._checkpoint()
        self.beginResetModel()
        items = sorted(t.items(), key=lambda kv: kv[0].lower())
        t.clear()
        for k, v in items:
            t[k] = v
        self._root = Node(None, None, 0)
        self.endResetModel()
        self.changed.emit()

    def _refresh_container(self, pnode: Node) -> None:
        if pnode.parent is not None:
            idx = self.createIndex(pnode.row, COL_VALUE, pnode)
            self.dataChanged.emit(idx, idx.siblingAtColumn(COL_TYPE))
            self._parents_changed(pnode)

    # -- search ----------------------------------------------------------------------
    def find(self, text: str, match_case: bool = False, names: bool = True, values: bool = True,
             limit: int = 5000) -> list[tuple]:
        """Paths of tags whose name or value contains ``text``."""
        needle = text if match_case else text.lower()
        out: list[tuple] = []

        def norm(s: str) -> str:
            return s if match_case else s.lower()

        def walk(tag, path):
            if len(out) >= limit:
                return
            tid = tag.tag_id
            if tid == TAG_COMPOUND:
                for k, v in tag.items():
                    hit = names and needle in norm(k)
                    if not hit and values and v.tag_id not in CONTAINERS:
                        hit = needle in norm(value_text(v))
                    if hit:
                        out.append(path + (k,))
                    if v.tag_id in CONTAINERS:
                        walk(v, path + (k,))
            elif tid == TAG_LIST:
                for i, v in enumerate(tag):
                    if values and v.tag_id not in CONTAINERS and needle in norm(value_text(v)):
                        out.append(path + (i,))
                    if v.tag_id in CONTAINERS:
                        walk(v, path + (i,))
            elif tid in ARRAY_TYPES and values:
                for i, v in enumerate(tag.values.tolist()):
                    if needle in norm(str(v)):
                        out.append(path + (i,))
                        if len(out) >= limit:
                            return

        if text:
            walk(self.root_tag, ())
        return out
