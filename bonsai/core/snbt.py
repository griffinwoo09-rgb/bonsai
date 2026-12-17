"""SNBT (stringified NBT) - the text form of NBT used by Minecraft commands.

``to_snbt`` writes compact or indented text; ``parse_snbt`` reads it back with
exact tag types.  The parser accepts the modern (1.21.5+) syntax as well:
``true``/``false``, hex/binary integers, ``_`` digit separators, signedness
suffixes and escape sequences.
"""
from __future__ import annotations

import math
import re

from . import nbt
from .nbt import (TAG_BYTE, TAG_BYTE_ARRAY, TAG_COMPOUND, TAG_DOUBLE, TAG_FLOAT, TAG_INT,
                  TAG_INT_ARRAY, TAG_LIST, TAG_LONG, TAG_LONG_ARRAY, TAG_SHORT, TAG_STRING)

_BARE_KEY = re.compile(r"^[A-Za-z0-9._+\-]+$")
_ESCAPES = {"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}


class SNBTError(ValueError):
    def __init__(self, message: str, text: str = "", pos: int = 0):
        self.pos = pos
        if text:
            line = text.count("\n", 0, pos) + 1
            col = pos - (text.rfind("\n", 0, pos) + 1) + 1
            snippet = text[max(0, pos - 25):pos] + "<--HERE"
            message = f"{message} at line {line}, column {col}: ...{snippet}"
        super().__init__(message)


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def quote_string(s: str) -> str:
    q = "'" if ('"' in s and "'" not in s) else '"'
    out = [q]
    for ch in s:
        if ch == q:
            out.append("\\" + q)
        elif ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(ch)
    out.append(q)
    return "".join(out)


def format_key(k: str) -> str:
    return k if _BARE_KEY.match(k) else quote_string(k)


def _float_text(v: float, suffix: str, as32: bool) -> str:
    if math.isnan(v):
        return "NaN" + suffix
    if math.isinf(v):
        return ("Infinity" if v > 0 else "-Infinity") + suffix
    text = nbt.format_float32(v) if as32 else nbt.format_float64(v)
    return text + suffix


def scalar_text(tag) -> str:
    tid = tag.tag_id
    if tid == TAG_BYTE:
        return f"{int(tag)}b"
    if tid == TAG_SHORT:
        return f"{int(tag)}s"
    if tid == TAG_INT:
        return str(int(tag))
    if tid == TAG_LONG:
        return f"{int(tag)}L"
    if tid == TAG_FLOAT:
        return _float_text(float(tag), "f", True)
    if tid == TAG_DOUBLE:
        return _float_text(float(tag), "d", False)
    if tid == TAG_STRING:
        return quote_string(str(tag))
    raise TypeError(tid)


def _array_text(tag) -> str:
    tid = tag.tag_id
    vals = tag.values.tolist()
    if tid == TAG_BYTE_ARRAY:
        return "[B;" + ",".join(f"{v}b" for v in vals) + "]"
    if tid == TAG_INT_ARRAY:
        return "[I;" + ",".join(str(v) for v in vals) + "]"
    return "[L;" + ",".join(f"{v}L" for v in vals) + "]"


def to_snbt(tag, indent: int | None = None) -> str:
    """Serialize a tag.  ``indent`` = None gives one compact line."""
    parts: list[str] = []
    _write(tag, parts, indent, 0)
    return "".join(parts)


def _write(tag, out: list[str], indent: int | None, level: int) -> None:
    tid = tag.tag_id
    if tid == TAG_COMPOUND:
        if not tag:
            out.append("{}")
            return
        if indent is None:
            out.append("{")
            first = True
            for k, v in tag.items():
                if not first:
                    out.append(",")
                first = False
                out.append(format_key(k))
                out.append(":")
                _write(v, out, None, level)
            out.append("}")
            return
        pad = " " * (indent * (level + 1))
        out.append("{\n")
        items = list(tag.items())
        for n, (k, v) in enumerate(items):
            out.append(pad + format_key(k) + ": ")
            _write(v, out, indent, level + 1)
            out.append(",\n" if n < len(items) - 1 else "\n")
        out.append(" " * (indent * level) + "}")
        return
    if tid == TAG_LIST:
        if not tag:
            out.append("[]")
            return
        nested = tag.subtype in (TAG_COMPOUND, TAG_LIST)
        if indent is None or not nested:
            out.append("[")
            for n, v in enumerate(tag):
                if n:
                    out.append(", " if indent is not None else ",")
                _write(v, out, None, level)
            out.append("]")
            return
        pad = " " * (indent * (level + 1))
        out.append("[\n")
        for n, v in enumerate(tag):
            out.append(pad)
            _write(v, out, indent, level + 1)
            out.append(",\n" if n < len(tag) - 1 else "\n")
        out.append(" " * (indent * level) + "]")
        return
    if tid in (TAG_BYTE_ARRAY, TAG_INT_ARRAY, TAG_LONG_ARRAY):
        out.append(_array_text(tag))
        return
    out.append(scalar_text(tag))


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

_BARE_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._+-")

# The signedness marker (u/s) only counts when a type suffix follows it, so "5s" is a Short
# while "5sb" is a signed Byte and "255ub" an unsigned Byte.
_INT_RE = re.compile(r"^([+-]?)(0x[0-9a-f_]+|0b[01_]+|[0-9][0-9_]*)(?:([us])(?=[bsil]$))?([bsil]?)$", re.I)
_FLOAT_RE = re.compile(r"^[+-]?(?:[0-9][0-9_]*\.?[0-9_]*|\.[0-9][0-9_]*)(?:e[+-]?[0-9][0-9_]*)?[fd]?$", re.I)
_SPECIAL_FLOAT_RE = re.compile(r"^([+-]?)(nan|infinity|inf)([fd])$", re.I)

_INT_TYPES = {"b": (nbt.Byte, 8), "s": (nbt.Short, 16), "": (nbt.Int, 32), "i": (nbt.Int, 32),
              "l": (nbt.Long, 64)}


def _parse_number(token: str):
    """Return a numeric tag for ``token`` or None if it is not a number."""
    low = token.lower()
    if low == "true":
        return nbt.Byte(1)
    if low == "false":
        return nbt.Byte(0)
    m = _INT_RE.match(token)
    if m:
        sign, digits, signed, suffix = m.group(1), m.group(2).replace("_", ""), (m.group(3) or "").lower(), \
            m.group(4).lower()
        if digits.lower().startswith("0x"):
            value, based = int(digits[2:], 16), True
        elif digits.lower().startswith("0b") and len(digits) > 2:
            value, based = int(digits[2:], 2), True
        else:
            value, based = int(digits, 10), False
        if sign == "-":
            value = -value
        cls, bits = _INT_TYPES[suffix]
        lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
        if signed == "u" or (based and signed != "s"):
            if 0 <= value < (1 << bits):
                if value > hi:
                    value -= 1 << bits
            elif signed == "u":
                raise ValueError(f"{token} is out of range for an unsigned {bits}-bit number")
        if not lo <= value <= hi:
            raise ValueError(f"{token} is out of range for {nbt.TAG_NAMES[cls.tag_id]}")
        return cls(value)
    m = _SPECIAL_FLOAT_RE.match(token)
    if m:
        val = math.nan if m.group(2).lower() == "nan" else math.inf
        if m.group(1) == "-":
            val = -val
        return nbt.Float(val) if m.group(3).lower() == "f" else nbt.Double(val)
    if _FLOAT_RE.match(token) and any(c.isdigit() for c in token):
        suffix = token[-1].lower()
        body = token[:-1] if suffix in "fd" else token
        try:
            val = float(body.replace("_", ""))
        except ValueError:
            return None
        if suffix == "f":
            if math.isinf(float(nbt.Float(val))) and not math.isinf(val):
                raise ValueError(f"{token} is too large for a Float")
            return nbt.Float(val)
        return nbt.Double(val)
    return None


class _Parser:
    def __init__(self, text: str):
        self.s = text
        self.i = 0
        self.n = len(text)

    def error(self, msg: str):
        raise SNBTError(msg, self.s, self.i)

    def ws(self):
        s, i, n = self.s, self.i, self.n
        while i < n and s[i] in " \t\r\n":
            i += 1
        self.i = i

    def peek(self) -> str:
        self.ws()
        return self.s[self.i] if self.i < self.n else ""

    def expect(self, ch: str):
        if self.peek() != ch:
            self.error(f"Expected '{ch}'")
        self.i += 1

    def parse(self):
        v = self.value()
        self.ws()
        if self.i != self.n:
            self.error("Unexpected text after the value")
        return v

    def value(self, depth: int = 0):
        if depth > nbt.MAX_DEPTH:
            self.error("Too deeply nested")
        c = self.peek()
        if c == "{":
            return self.compound(depth)
        if c == "[":
            return self.list_or_array(depth)
        if c in ("'", '"'):
            return nbt.String(self.quoted())
        if not c:
            self.error("Expected a value")
        start = self.i
        token = self.bare()
        if not token:
            self.error("Expected a value")
        try:
            num = _parse_number(token)
        except (ValueError, nbt.NBTError) as exc:
            self.i = start
            self.error(str(exc))
        return num if num is not None else nbt.String(token)

    def bare(self) -> str:
        s, i, n = self.s, self.i, self.n
        start = i
        while i < n and s[i] in _BARE_CHARS:
            i += 1
        self.i = i
        return s[start:i]

    def quoted(self) -> str:
        q = self.s[self.i]
        self.i += 1
        out = []
        s, n = self.s, self.n
        while True:
            if self.i >= n:
                self.error("Unterminated string")
            ch = s[self.i]
            self.i += 1
            if ch == q:
                return "".join(out)
            if ch != "\\":
                out.append(ch)
                continue
            if self.i >= n:
                self.error("Unterminated escape")
            e = s[self.i]
            self.i += 1
            simple = {"\\": "\\", "'": "'", '"': '"', "n": "\n", "r": "\r", "t": "\t", "b": "\b",
                      "f": "\f", "s": " "}
            if e in simple:
                out.append(simple[e])
            elif e in "xuU":
                width = {"x": 2, "u": 4, "U": 8}[e]
                hexd = s[self.i:self.i + width]
                if len(hexd) != width or any(c not in "0123456789abcdefABCDEF" for c in hexd):
                    self.error(f"Invalid \\{e} escape")
                self.i += width
                out.append(chr(int(hexd, 16)))
            elif e == "N":
                end = s.find("}", self.i)
                if s[self.i:self.i + 1] != "{" or end < 0:
                    self.error("Invalid \\N{...} escape")
                import unicodedata
                try:
                    out.append(unicodedata.lookup(s[self.i + 1:end]))
                except KeyError:
                    self.error("Unknown character name")
                self.i = end + 1
            else:
                self.i -= 1
                self.error(f"Invalid escape \\{e}")

    def key(self) -> str:
        c = self.peek()
        if c in ("'", '"'):
            return self.quoted()
        k = self.bare()
        if not k:
            self.error("Expected a key")
        return k

    def compound(self, depth: int):
        self.i += 1
        c = nbt.Compound()
        if self.peek() == "}":
            self.i += 1
            return c
        while True:
            k = self.key()
            self.expect(":")
            c[k] = self.value(depth + 1)
            p = self.peek()
            if p == ",":
                self.i += 1
                if self.peek() == "}":
                    self.i += 1
                    return c
                continue
            if p == "}":
                self.i += 1
                return c
            self.error("Expected ',' or '}'")

    def list_or_array(self, depth: int):
        self.i += 1
        self.ws()
        m = re.match(r"([BILbil])\s*;", self.s[self.i:self.i + 4])
        if m:
            self.i += m.end()
            return self.array(m.group(1).upper())
        items = []
        if self.peek() == "]":
            self.i += 1
            return nbt._make_list(nbt.TAG_END, [])
        while True:
            pos = self.i
            v = self.value(depth + 1)
            if items and v.tag_id != items[0].tag_id:
                self.i = pos
                self.ws()
                self.error(f"List items must all be the same type (found {nbt.TAG_NAMES[v.tag_id]} "
                           f"after {nbt.TAG_NAMES[items[0].tag_id]})")
            items.append(v)
            p = self.peek()
            if p == ",":
                self.i += 1
                if self.peek() == "]":
                    self.i += 1
                    break
                continue
            if p == "]":
                self.i += 1
                break
            self.error("Expected ',' or ']'")
        return nbt._make_list(items[0].tag_id, items)

    def array(self, kind: str):
        cls = {"B": nbt.ByteArray, "I": nbt.IntArray, "L": nbt.LongArray}[kind]
        want = {"B": TAG_BYTE, "I": TAG_INT, "L": TAG_LONG}[kind]
        vals: list[int] = []
        if self.peek() == "]":
            self.i += 1
            return cls([])
        while True:
            self.ws()
            start = self.i
            token = self.bare()
            if not token:
                self.error("Expected a number")
            try:
                num = _parse_number(token)
            except (ValueError, nbt.NBTError) as exc:
                self.i = start
                self.error(str(exc))
            if num is None or num.tag_id not in (TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG):
                self.i = start
                self.error("Arrays can only hold whole numbers")
            if num.tag_id != want and not (num.tag_id == TAG_INT and token.lower()[-1:] not in "bsli"):
                self.i = start
                self.error(f"[{kind};] arrays need {nbt.TAG_NAMES[want]} values")
            vals.append(int(num))
            p = self.peek()
            if p == ",":
                self.i += 1
                if self.peek() == "]":
                    self.i += 1
                    break
                continue
            if p == "]":
                self.i += 1
                break
            self.error("Expected ',' or ']'")
        try:
            return cls(vals)
        except nbt.NBTError as exc:
            self.error(str(exc))


def parse_snbt(text: str):
    """Parse SNBT text into a tag.  Raises SNBTError with a position on bad input."""
    return _Parser(text).parse()
