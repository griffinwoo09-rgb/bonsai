"""Named Binary Tag (NBT) reading and writing.

Supports Java Edition (big-endian) and Bedrock Edition (little-endian) NBT,
gzip / zlib / uncompressed files, Bedrock's 8-byte level.dat header and
Java's "modified UTF-8" string encoding.  Every tag type keeps its exact NBT
type, so a file that is read and written back without edits is byte-identical.
"""
from __future__ import annotations

import gzip
import os
import struct
import zlib
from typing import Any, Iterable

import numpy as np

TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11
TAG_LONG_ARRAY = 12

TAG_NAMES = {
    TAG_END: "End",
    TAG_BYTE: "Byte",
    TAG_SHORT: "Short",
    TAG_INT: "Int",
    TAG_LONG: "Long",
    TAG_FLOAT: "Float",
    TAG_DOUBLE: "Double",
    TAG_BYTE_ARRAY: "Byte Array",
    TAG_STRING: "String",
    TAG_LIST: "List",
    TAG_COMPOUND: "Compound",
    TAG_INT_ARRAY: "Int Array",
    TAG_LONG_ARRAY: "Long Array",
}

MAX_DEPTH = 512


class NBTError(Exception):
    """Raised when NBT data is malformed or a value cannot be represented."""


# --------------------------------------------------------------------------
# Tag types
# --------------------------------------------------------------------------

class _IntTag(int):
    __slots__ = ()
    tag_id = -1
    MIN = 0
    MAX = 0

    def __new__(cls, value: Any = 0):
        v = int(value)
        if not cls.MIN <= v <= cls.MAX:
            raise NBTError(f"{v} is out of range for {TAG_NAMES[cls.tag_id]} ({cls.MIN} to {cls.MAX})")
        return int.__new__(cls, v)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({int(self)})"


class Byte(_IntTag):
    __slots__ = ()
    tag_id = TAG_BYTE
    MIN, MAX = -(1 << 7), (1 << 7) - 1


class Short(_IntTag):
    __slots__ = ()
    tag_id = TAG_SHORT
    MIN, MAX = -(1 << 15), (1 << 15) - 1


class Int(_IntTag):
    __slots__ = ()
    tag_id = TAG_INT
    MIN, MAX = -(1 << 31), (1 << 31) - 1


class Long(_IntTag):
    __slots__ = ()
    tag_id = TAG_LONG
    MIN, MAX = -(1 << 63), (1 << 63) - 1


class Float(float):
    """32-bit float.  The value is rounded to float32 precision on creation."""
    __slots__ = ()
    tag_id = TAG_FLOAT

    def __new__(cls, value: Any = 0.0):
        return float.__new__(cls, float(np.float32(float(value))))

    def __repr__(self) -> str:
        return f"Float({format_float32(self)})"


class Double(float):
    __slots__ = ()
    tag_id = TAG_DOUBLE

    def __new__(cls, value: Any = 0.0):
        return float.__new__(cls, float(value))

    def __repr__(self) -> str:
        return f"Double({float(self)!r})"


class String(str):
    __slots__ = ()
    tag_id = TAG_STRING

    def __repr__(self) -> str:
        return f"String({str.__repr__(self)})"


class _ArrayTag:
    """Base class for the three array tags; values live in a 1-D numpy array."""
    __slots__ = ("_a",)
    tag_id = -1
    dtype: Any = None

    def __init__(self, values: Iterable[int] | np.ndarray = ()):
        if isinstance(values, _ArrayTag):
            values = values._a
        if isinstance(values, np.ndarray):
            if values.dtype != self.dtype:
                info = np.iinfo(self.dtype)
                if values.size and (values.min() < info.min or values.max() > info.max):
                    raise NBTError(f"value out of range for {TAG_NAMES[self.tag_id]}")
            arr = np.array(values, dtype=self.dtype).reshape(-1)
        else:
            vals = [int(v) for v in values]
            info = np.iinfo(self.dtype)
            for v in vals:
                if not info.min <= v <= info.max:
                    raise NBTError(f"{v} is out of range for {TAG_NAMES[self.tag_id]}")
            arr = np.array(vals, dtype=self.dtype)
        self._a = arr

    @classmethod
    def _wrap(cls, arr: np.ndarray):
        obj = cls.__new__(cls)
        obj._a = arr
        return obj

    @property
    def values(self) -> np.ndarray:
        return self._a

    def __len__(self) -> int:
        return int(self._a.shape[0])

    def __getitem__(self, i):
        if isinstance(i, slice):
            return type(self)._wrap(self._a[i].copy())
        return int(self._a[i])

    def __setitem__(self, i, v) -> None:
        info = np.iinfo(self.dtype)
        v = int(v)
        if not info.min <= v <= info.max:
            raise NBTError(f"{v} is out of range for {TAG_NAMES[self.tag_id]}")
        self._a[i] = v

    def __iter__(self):
        return iter(self._a.tolist())

    def __eq__(self, other) -> bool:
        return type(other) is type(self) and np.array_equal(self._a, other._a)

    def __ne__(self, other) -> bool:
        return not self.__eq__(other)

    __hash__ = None  # mutable

    def tolist(self) -> list[int]:
        return self._a.tolist()

    def copy(self):
        return type(self)._wrap(self._a.copy())

    def __repr__(self) -> str:
        items = self._a[:8].tolist()
        more = ", ..." if len(self) > 8 else ""
        return f"{type(self).__name__}([{', '.join(map(str, items))}{more}] len={len(self)})"


class ByteArray(_ArrayTag):
    __slots__ = ()
    tag_id = TAG_BYTE_ARRAY
    dtype = np.int8


class IntArray(_ArrayTag):
    __slots__ = ()
    tag_id = TAG_INT_ARRAY
    dtype = np.int32


class LongArray(_ArrayTag):
    __slots__ = ()
    tag_id = TAG_LONG_ARRAY
    dtype = np.int64


class List(list):
    """A homogeneous NBT list.  ``subtype`` is the tag id shared by every element."""
    __slots__ = ("subtype",)
    tag_id = TAG_LIST

    def __init__(self, items: Iterable[Any] = (), subtype: int | None = None):
        tags = [to_tag(v) for v in items]
        if subtype is None:
            subtype = tags[0].tag_id if tags else TAG_END
        for t in tags:
            if t.tag_id != subtype:
                raise NBTError(
                    f"List of {TAG_NAMES.get(subtype, subtype)} cannot hold a {TAG_NAMES[t.tag_id]}")
        super().__init__(tags)
        self.subtype = subtype

    def __repr__(self) -> str:
        return f"List[{TAG_NAMES.get(self.subtype, self.subtype)}]({list.__repr__(self)})"

    def copy(self):  # shallow copy that keeps the subtype
        return _make_list(self.subtype, list(self))


class Compound(dict):
    """An NBT compound.  Insertion order is kept so files round-trip exactly."""
    __slots__ = ()
    tag_id = TAG_COMPOUND

    def __repr__(self) -> str:
        return f"Compound({dict.__repr__(self)})"

    def copy(self):
        return Compound(self)


def _make_list(subtype: int, values: list) -> List:
    lst = list.__new__(List)
    list.extend(lst, values)
    lst.subtype = subtype
    return lst


TAG_CLASSES = {
    TAG_BYTE: Byte,
    TAG_SHORT: Short,
    TAG_INT: Int,
    TAG_LONG: Long,
    TAG_FLOAT: Float,
    TAG_DOUBLE: Double,
    TAG_BYTE_ARRAY: ByteArray,
    TAG_STRING: String,
    TAG_LIST: List,
    TAG_COMPOUND: Compound,
    TAG_INT_ARRAY: IntArray,
    TAG_LONG_ARRAY: LongArray,
}

Tag = Any  # any of the classes above


def format_float32(value: float) -> str:
    """Shortest decimal text that reads back as the same float32."""
    return np.format_float_positional(np.float32(value), unique=True, trim="-") \
        if abs(value) < 1e16 and (value == 0 or abs(value) >= 1e-5) \
        else np.format_float_scientific(np.float32(value), unique=True, trim="-")


def format_float64(value: float) -> str:
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text


def to_tag(value: Any) -> Tag:
    """Coerce a plain Python value to an NBT tag (tags are returned unchanged)."""
    if hasattr(value, "tag_id"):
        return value
    if isinstance(value, bool):
        return Byte(1 if value else 0)
    if isinstance(value, int):
        return Int(value) if Int.MIN <= value <= Int.MAX else Long(value)
    if isinstance(value, float):
        return Double(value)
    if isinstance(value, str):
        return String(value)
    if isinstance(value, dict):
        c = Compound()
        for k, v in value.items():
            c[str(k)] = to_tag(v)
        return c
    if isinstance(value, (list, tuple)):
        return List(value)
    if isinstance(value, np.ndarray):
        if value.dtype == np.int8:
            return ByteArray(value)
        if value.dtype == np.int32:
            return IntArray(value)
        if value.dtype == np.int64:
            return LongArray(value)
    raise NBTError(f"cannot convert {type(value).__name__} to an NBT tag")


def new_tag(tag_id: int) -> Tag:
    """A default (zero / empty) value of the given tag type."""
    if tag_id == TAG_LIST:
        return _make_list(TAG_END, [])
    if tag_id in TAG_CLASSES:
        return TAG_CLASSES[tag_id]()
    raise NBTError(f"unknown tag type {tag_id}")


def copy_tag(tag: Tag) -> Tag:
    """Deep copy of a tag tree."""
    tid = tag.tag_id
    if tid == TAG_COMPOUND:
        c = Compound()
        for k, v in tag.items():
            c[k] = copy_tag(v)
        return c
    if tid == TAG_LIST:
        return _make_list(tag.subtype, [copy_tag(v) for v in tag])
    if tid in (TAG_BYTE_ARRAY, TAG_INT_ARRAY, TAG_LONG_ARRAY):
        return tag.copy()
    return tag  # immutable scalar


def tags_equal(a: Tag, b: Tag) -> bool:
    """Strict structural equality, including tag types."""
    if a.tag_id != b.tag_id:
        return False
    tid = a.tag_id
    if tid == TAG_COMPOUND:
        return a.keys() == b.keys() and all(tags_equal(a[k], b[k]) for k in a)
    if tid == TAG_LIST:
        return a.subtype == b.subtype and len(a) == len(b) and all(
            tags_equal(x, y) for x, y in zip(a, b))
    if tid in (TAG_FLOAT, TAG_DOUBLE):
        fa, fb = float(a), float(b)
        return fa == fb or (fa != fa and fb != fb)
    return a == b


# --------------------------------------------------------------------------
# Modified UTF-8 (Java DataOutput.writeUTF)
# --------------------------------------------------------------------------

def decode_mutf8(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    data = raw.replace(b"\xc0\x80", b"\x00")
    try:
        s = data.decode("utf-8", "surrogatepass")
    except UnicodeDecodeError:
        return data.decode("utf-8", "replace")
    # Join CESU-8 surrogate pairs into real characters.
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def encode_mutf8(text: str) -> bytes:
    if "\x00" not in text and text.isascii():
        return text.encode("ascii")
    out = []
    for ch in text:
        o = ord(ch)
        if o > 0xFFFF:
            o -= 0x10000
            out.append(chr(0xD800 + (o >> 10)))
            out.append(chr(0xDC00 + (o & 0x3FF)))
        else:
            out.append(ch)
    return "".join(out).encode("utf-8", "surrogatepass").replace(b"\x00", b"\xc0\x80")


# --------------------------------------------------------------------------
# Binary codec
# --------------------------------------------------------------------------

class _Codec:
    def __init__(self, big_endian: bool):
        e = ">" if big_endian else "<"
        self.e = e
        sb = struct.Struct(e + "b")
        sh = struct.Struct(e + "h")
        sH = struct.Struct(e + "H")
        si = struct.Struct(e + "i")
        sq = struct.Struct(e + "q")
        sf = struct.Struct(e + "f")
        sd = struct.Struct(e + "d")
        self.sb, self.sh, self.sH, self.si, self.sq, self.sf, self.sd = sb, sh, sH, si, sq, sf, sd
        dt_i1 = np.dtype("i1")
        dt_i4 = np.dtype(e + "i4")
        dt_i8 = np.dtype(e + "i8")

        ub, uh, uH, ui, uq, uf, ud = (sb.unpack_from, sh.unpack_from, sH.unpack_from, si.unpack_from,
                                     sq.unpack_from, sf.unpack_from, sd.unpack_from)
        int_new, float_new, str_new = int.__new__, float.__new__, str.__new__
        frombuffer = np.frombuffer
        native_i4, native_i8 = np.dtype(np.int32), np.dtype(np.int64)

        def r_byte(buf, pos):
            return int_new(Byte, ub(buf, pos)[0]), pos + 1

        def r_short(buf, pos):
            return int_new(Short, uh(buf, pos)[0]), pos + 2

        def r_int(buf, pos):
            return int_new(Int, ui(buf, pos)[0]), pos + 4

        def r_long(buf, pos):
            return int_new(Long, uq(buf, pos)[0]), pos + 8

        def r_float(buf, pos):
            return float_new(Float, uf(buf, pos)[0]), pos + 4

        def r_double(buf, pos):
            return float_new(Double, ud(buf, pos)[0]), pos + 8

        def r_string(buf, pos):
            n = uH(buf, pos)[0]
            pos += 2
            end = pos + n
            if end > len(buf):
                raise NBTError("string runs past end of data")
            raw = buf[pos:end]
            try:
                s = raw.decode("utf-8")
            except UnicodeDecodeError:
                s = decode_mutf8(raw)
            return str_new(String, s), end

        def _count(buf, pos, size):
            n = ui(buf, pos)[0]
            pos += 4
            if n < 0 or pos + n * size > len(buf):
                raise NBTError("array length is invalid")
            return n, pos

        def r_byte_array(buf, pos):
            n, pos = _count(buf, pos, 1)
            arr = frombuffer(buf, dt_i1, n, pos).copy()
            return ByteArray._wrap(arr), pos + n

        def r_int_array(buf, pos):
            n, pos = _count(buf, pos, 4)
            arr = frombuffer(buf, dt_i4, n, pos).astype(native_i4)
            return IntArray._wrap(arr), pos + 4 * n

        def r_long_array(buf, pos):
            n, pos = _count(buf, pos, 8)
            arr = frombuffer(buf, dt_i8, n, pos).astype(native_i8)
            return LongArray._wrap(arr), pos + 8 * n

        prim_fmt = {TAG_BYTE: ("b", 1, Byte, int_new), TAG_SHORT: ("h", 2, Short, int_new),
                    TAG_INT: ("i", 4, Int, int_new), TAG_LONG: ("q", 8, Long, int_new),
                    TAG_FLOAT: ("f", 4, Float, float_new), TAG_DOUBLE: ("d", 8, Double, float_new)}

        def r_list(buf, pos):
            t = buf[pos]
            n = ui(buf, pos + 1)[0]
            pos += 5
            if n <= 0:
                return _make_list(t, []), pos
            if t in prim_fmt:
                code, size, cls, new = prim_fmt[t]
                if pos + n * size > len(buf):
                    raise NBTError("list runs past end of data")
                vals = struct.unpack_from(f"{e}{n}{code}", buf, pos)
                return _make_list(t, [new(cls, v) for v in vals]), pos + n * size
            reader = readers[t] if 0 < t < len(readers) else None
            if reader is None:
                raise NBTError(f"list has unknown element type {t}")
            out = []
            append = out.append
            for _ in range(n):
                v, pos = reader(buf, pos)
                append(v)
            return _make_list(t, out), pos

        def r_compound(buf, pos):
            c = Compound()
            nbuf = len(buf)
            while True:
                if pos >= nbuf:
                    raise NBTError("compound runs past end of data")
                t = buf[pos]
                if t == 0:
                    return c, pos + 1
                n = uH(buf, pos + 1)[0]
                pos += 3
                raw = buf[pos:pos + n]
                pos += n
                try:
                    name = raw.decode("utf-8")
                except UnicodeDecodeError:
                    name = decode_mutf8(raw)
                if t >= len(readers) or readers[t] is None:
                    raise NBTError(f"unknown tag type {t} in compound")
                c[name], pos = readers[t](buf, pos)

        readers = [None, r_byte, r_short, r_int, r_long, r_float, r_double, r_byte_array,
                   r_string, r_list, r_compound, r_int_array, r_long_array]
        self.readers = readers

        # ---------------- skipping (walks a tag without building it) ----------------
        fixed = {TAG_BYTE: 1, TAG_SHORT: 2, TAG_INT: 4, TAG_LONG: 8, TAG_FLOAT: 4, TAG_DOUBLE: 8}
        arr_size = {TAG_BYTE_ARRAY: 1, TAG_INT_ARRAY: 4, TAG_LONG_ARRAY: 8}

        def skip(buf, pos, t):
            if t in fixed:
                return pos + fixed[t]
            if t in arr_size:
                n = ui(buf, pos)[0]
                if n < 0:
                    raise NBTError("array length is invalid")
                return pos + 4 + n * arr_size[t]
            if t == TAG_STRING:
                return pos + 2 + uH(buf, pos)[0]
            if t == TAG_LIST:
                et, n = buf[pos], ui(buf, pos + 1)[0]
                pos += 5
                if n <= 0:
                    return pos
                if et in fixed:
                    return pos + n * fixed[et]
                for _ in range(n):
                    pos = skip(buf, pos, et)
                return pos
            if t == TAG_COMPOUND:
                nbuf = len(buf)
                get_fixed = fixed.get
                while True:  # hot loop (tick lists): numbers and strings are skipped inline
                    if pos >= nbuf:
                        raise NBTError("compound runs past end of data")
                    ct = buf[pos]
                    if ct == 0:
                        return pos + 1
                    pos += 3 + uH(buf, pos + 1)[0]
                    sz = get_fixed(ct)
                    if sz:
                        pos += sz
                    elif ct == TAG_STRING:
                        pos += 2 + uH(buf, pos)[0]
                    else:
                        pos = skip(buf, pos, ct)
            raise NBTError(f"unknown tag type {t}")

        self._skip = skip
        self._skipping: dict[frozenset, list] = {}

        # ---------------- writers ----------------
        pb, ph, pH, pi, pq, pf, pd = sb.pack, sh.pack, sH.pack, si.pack, sq.pack, sf.pack, sd.pack

        def w_string_raw(s, out):
            raw = encode_mutf8(s)
            if len(raw) > 0xFFFF:
                raise NBTError("string is longer than 65535 bytes")
            out += pH(len(raw))
            out += raw

        def w_list(lst, out):
            t = lst.subtype if len(lst) else (lst.subtype if lst.subtype is not None else 0)
            out += pb(t) if t < 128 else bytes([t])
            out += pi(len(lst))
            if not len(lst):
                return
            if t in prim_fmt:
                code = prim_fmt[t][0]
                out += struct.pack(f"{e}{len(lst)}{code}", *lst)
                return
            w = writers[t]
            for v in lst:
                if v.tag_id != t:
                    raise NBTError(f"List of {TAG_NAMES.get(t, t)} contains a {TAG_NAMES[v.tag_id]}")
                w(v, out)

        def w_compound(c, out):
            for k, v in c.items():
                tid = v.tag_id
                out.append(tid)
                w_string_raw(k, out)
                writers[tid](v, out)
            out.append(0)

        def w_byte_array(a, out):
            out += pi(len(a))
            out += a._a.astype(dt_i1, copy=False).tobytes()

        def w_int_array(a, out):
            out += pi(len(a))
            out += a._a.astype(dt_i4, copy=False).tobytes()

        def w_long_array(a, out):
            out += pi(len(a))
            out += a._a.astype(dt_i8, copy=False).tobytes()

        writers = [None,
                   lambda v, out: out.extend(pb(v)),
                   lambda v, out: out.extend(ph(v)),
                   lambda v, out: out.extend(pi(v)),
                   lambda v, out: out.extend(pq(v)),
                   lambda v, out: out.extend(pf(v)),
                   lambda v, out: out.extend(pd(v)),
                   w_byte_array,
                   w_string_raw,
                   w_list,
                   w_compound,
                   w_int_array,
                   w_long_array]
        self.writers = writers
        self.w_string_raw = w_string_raw
        self.r_string = r_string

    def skipping_readers(self, names: frozenset) -> list:
        """Readers that leave out every compound entry named in ``names``, at any depth."""
        got = self._skipping.get(names)
        if got is not None:
            return got
        base, skip, uH = self.readers, self._skip, self.sH.unpack_from
        readers = list(base)

        def r_list(buf, pos):
            t = buf[pos]
            if t not in (TAG_LIST, TAG_COMPOUND):
                return base[TAG_LIST](buf, pos)
            n = self.si.unpack_from(buf, pos + 1)[0]
            pos += 5
            out = []
            for _ in range(max(n, 0)):
                v, pos = readers[t](buf, pos)
                out.append(v)
            return _make_list(t, out), pos

        def r_compound(buf, pos):
            c = Compound()
            nbuf = len(buf)
            while True:
                if pos >= nbuf:
                    raise NBTError("compound runs past end of data")
                t = buf[pos]
                if t == 0:
                    return c, pos + 1
                n = uH(buf, pos + 1)[0]
                pos += 3
                raw = buf[pos:pos + n]
                pos += n
                try:
                    name = raw.decode("utf-8")
                except UnicodeDecodeError:
                    name = decode_mutf8(raw)
                if t >= len(readers) or readers[t] is None:
                    raise NBTError(f"unknown tag type {t} in compound")
                if name in names:
                    pos = skip(buf, pos, t)
                    if pos > nbuf:
                        raise NBTError(f"{name} runs past end of data")
                else:
                    c[name], pos = readers[t](buf, pos)

        readers[TAG_LIST], readers[TAG_COMPOUND] = r_list, r_compound
        self._skipping[names] = readers
        return readers


_BE = _Codec(True)
_LE = _Codec(False)


def _codec(endian: str) -> _Codec:
    return _BE if endian == "big" else _LE


def read_named_tag(data: bytes, endian: str = "big", offset: int = 0,
                   skip: frozenset | None = None) -> tuple[str, Tag, int]:
    """Parse one named tag (the usual root of an NBT file).  Returns (name, tag, end_offset).

    ``skip``: compound entry names to leave out at any depth (read-only callers that need less)."""
    codec = _codec(endian)
    readers = codec.skipping_readers(skip) if skip else codec.readers
    if offset >= len(data):
        raise NBTError("no NBT data")
    t = data[offset]
    if t == TAG_END or t >= len(codec.readers):
        raise NBTError(f"invalid root tag type {t}")
    try:
        name, pos = codec.r_string(data, offset + 1)
        tag, pos = readers[t](data, pos)
    except (struct.error, IndexError, ValueError) as exc:
        raise NBTError(f"truncated or corrupt NBT data ({exc})") from exc
    except RecursionError as exc:
        raise NBTError("NBT nesting is too deep") from exc
    return str(name), tag, pos


def read_tag_payload(data: bytes, tag_id: int, endian: str = "big", offset: int = 0) -> tuple[Tag, int]:
    codec = _codec(endian)
    try:
        return codec.readers[tag_id](data, offset)
    except (struct.error, IndexError, ValueError) as exc:
        raise NBTError(f"truncated or corrupt NBT data ({exc})") from exc


def write_named_tag(tag: Tag, name: str = "", endian: str = "big") -> bytes:
    codec = _codec(endian)
    out = bytearray()
    out.append(tag.tag_id)
    codec.w_string_raw(name, out)
    try:
        codec.writers[tag.tag_id](tag, out)
    except struct.error as exc:
        raise NBTError(str(exc)) from exc
    return bytes(out)


def write_tag_payload(tag: Tag, endian: str = "big") -> bytes:
    codec = _codec(endian)
    out = bytearray()
    codec.writers[tag.tag_id](tag, out)
    return bytes(out)


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------

def detect_compression(data: bytes) -> str:
    if data[:2] == b"\x1f\x8b":
        return "gzip"
    if len(data) >= 2 and data[0] & 0x0F == 8 and ((data[0] << 8) | data[1]) % 31 == 0:
        return "zlib"
    return "none"


def decompress(data: bytes, compression: str) -> bytes:
    if compression == "gzip":
        return gzip.decompress(data)
    if compression == "zlib":
        return zlib.decompress(data)
    return data


def compress(data: bytes, compression: str) -> bytes:
    if compression == "gzip":
        return gzip.compress(data, compresslevel=6, mtime=0)
    if compression == "zlib":
        return zlib.compress(data, 6)
    return data


class NBTFile:
    """An NBT document plus everything needed to write it back the same way."""

    def __init__(self, root: Tag | None = None, name: str = "", compression: str = "gzip",
                 endian: str = "big", bedrock_header: int | None = None):
        self.root = root if root is not None else Compound()
        self.name = name
        self.compression = compression
        self.endian = endian
        self.bedrock_header = bedrock_header  # storage version from a Bedrock level.dat header

    @classmethod
    def from_bytes(cls, data: bytes) -> "NBTFile":
        if not data:
            raise NBTError("file is empty")
        compression = detect_compression(data)
        if compression != "none":
            try:
                raw = decompress(data, compression)
            except (OSError, zlib.error, EOFError):
                compression, raw = "none", data
        else:
            raw = data
        # Bedrock level.dat: int32 storage version + int32 length, little-endian.
        if len(raw) >= 9 and raw[8] == TAG_COMPOUND:
            ver, length = struct.unpack_from("<ii", raw, 0)
            if length == len(raw) - 8:
                name, tag, _ = read_named_tag(raw, "little", 8)
                return cls(tag, name, compression, "little", ver)
        try:
            name, tag, end = read_named_tag(raw, "big")
            return cls(tag, name, compression, "big")
        except NBTError as big_error:
            try:
                name, tag, end = read_named_tag(raw, "little")
            except NBTError:
                raise big_error
            return cls(tag, name, compression, "little")

    @classmethod
    def load(cls, path: str | os.PathLike) -> "NBTFile":
        with open(path, "rb") as fh:
            return cls.from_bytes(fh.read())

    def to_bytes(self) -> bytes:
        body = write_named_tag(self.root, self.name, self.endian)
        if self.bedrock_header is not None:
            body = struct.pack("<ii", self.bedrock_header, len(body)) + body
        return compress(body, self.compression)

    def save(self, path: str | os.PathLike) -> None:
        atomic_write(path, self.to_bytes())


def atomic_write(path: str | os.PathLike, data: bytes) -> None:
    """Write to a temporary file in the same folder, flush to disk, then swap it in."""
    path = os.fspath(path)
    tmp = path + ".bonsai-tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def load(path: str | os.PathLike) -> NBTFile:
    return NBTFile.load(path)
