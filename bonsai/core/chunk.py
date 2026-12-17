"""Chunk helpers: block-state palettes, packed index arrays and quick summaries.

Block-state palette encodings
-----------------------------
* Before 26.3 Snapshot 7 (data version 5009): every palette entry is
  ``{Name: "minecraft:x", Properties: {...}}``.
* From data version 5009: a block in its default state is written as just its
  id.  A palette whose entries are all ids is a ``List<String>``.  Otherwise it
  is a ``List<Compound>`` where stateful entries are ``{id: ..., properties: {...}}``
  and bare ids are wrapped as ``{"": "minecraft:x"}`` (NBT's mixed-list form).
Both encodings are read; writes follow whatever the chunk already uses.
"""
from __future__ import annotations

import re
import struct

import numpy as np

from . import nbt

NEW_BLOCKSTATE_FORMAT_VERSION = 5009
AIR_IDS = frozenset({"minecraft:air", "minecraft:cave_air", "minecraft:void_air"})

# noise_biomes and terrain are the 26.4 generation steps; the others are older ones still found in worlds.
STATUS_ORDER = ["minecraft:empty", "minecraft:structure_starts", "minecraft:structure_references",
                "minecraft:biomes", "minecraft:noise_biomes", "minecraft:noise", "minecraft:terrain",
                "minecraft:surface", "minecraft:carvers", "minecraft:features", "minecraft:initialize_light",
                "minecraft:light", "minecraft:spawn", "minecraft:full"]
STATUS_INDEX = {s: i for i, s in enumerate(STATUS_ORDER)}
STATUS_FULL = STATUS_INDEX["minecraft:full"]


def ceil_log2(n: int) -> int:
    return (n - 1).bit_length() if n > 1 else 0


def block_bits(palette_len: int) -> int:
    """Bits per index Minecraft uses when saving a block-state section."""
    return max(4, ceil_log2(palette_len)) if palette_len > 1 else 0


def biome_bits(palette_len: int) -> int:
    return ceil_log2(palette_len) if palette_len > 1 else 0


def packed_length(count: int, bits: int) -> int:
    per = 64 // bits
    return (count + per - 1) // per


def unpack_indices(longs, bits: int, count: int) -> np.ndarray:
    arr = longs.values if isinstance(longs, nbt.LongArray) else np.asarray(longs, dtype=np.int64)
    arr = arr.astype(np.int64, copy=False).view(np.uint64)
    per = 64 // bits
    if arr.size * per < count:
        raise ValueError(f"packed array too short ({arr.size} longs for {count} values at {bits} bits)")
    shifts = np.arange(per, dtype=np.uint64) * np.uint64(bits)
    vals = (arr[:, None] >> shifts[None, :]) & np.uint64((1 << bits) - 1)
    return vals.reshape(-1)[:count].astype(np.int32)


def pack_indices(indices: np.ndarray, bits: int) -> nbt.LongArray:
    per = 64 // bits
    n = int(indices.shape[0])
    nlongs = (n + per - 1) // per
    padded = np.zeros(nlongs * per, dtype=np.uint64)
    padded[:n] = indices.astype(np.uint64)
    shifts = np.arange(per, dtype=np.uint64) * np.uint64(bits)
    longs = np.bitwise_or.reduce(padded.reshape(nlongs, per) << shifts[None, :], axis=1)
    return nbt.LongArray._wrap(longs.view(np.int64).copy())


def bits_for_data(data_len: int, count: int, preferred: int) -> int:
    """Pick the bit width that matches a packed array's length (preferring ``preferred``)."""
    if preferred and packed_length(count, preferred) == data_len:
        return preferred
    for bits in range(1, 33):
        if packed_length(count, bits) == data_len:
            return bits
    raise ValueError(f"no bit width fits {data_len} longs for {count} values")


# --------------------------------------------------------------------------
# Block-state palette entries
# --------------------------------------------------------------------------

def entry_id(entry) -> str:
    tid = entry.tag_id
    if tid == nbt.TAG_STRING:
        return str(entry)
    if tid == nbt.TAG_COMPOUND:
        v = entry.get("Name")
        if v is None:
            v = entry.get("id")
        if v is None and "" in entry:
            inner = entry[""]
            return entry_id(inner) if hasattr(inner, "tag_id") else str(inner)
        if v is not None:
            return str(v)
    return "minecraft:air"


def entry_props(entry) -> dict[str, str]:
    if entry.tag_id != nbt.TAG_COMPOUND:
        return {}
    p = entry.get("Properties")
    if p is None:
        p = entry.get("properties")
    if p is None and "" in entry and getattr(entry[""], "tag_id", None) == nbt.TAG_COMPOUND:
        return entry_props(entry[""])
    if p is None or p.tag_id != nbt.TAG_COMPOUND:
        return {}
    return {str(k): str(v) for k, v in p.items()}


def state_text(entry) -> str:
    props = entry_props(entry)
    bid = entry_id(entry)
    if not props:
        return bid
    return bid + "[" + ",".join(f"{k}={v}" for k, v in props.items()) + "]"


def palette_format(palette) -> str | None:
    """'new' (26.3+), 'old' or None if the palette gives no hint."""
    if palette.subtype == nbt.TAG_STRING:
        return "new"
    for e in palette:
        if e.tag_id == nbt.TAG_COMPOUND:
            if "Name" in e:
                return "old"
            if "id" in e or "" in e:
                return "new"
    return None


def chunk_blockstate_format(chunk) -> str:
    for sec in chunk.get("sections", ()):
        bs = sec.get("block_states")
        if bs is not None and "palette" in bs:
            fmt = palette_format(bs["palette"])
            if fmt:
                return fmt
    dv = int(chunk.get("DataVersion", 0))
    return "new" if dv >= NEW_BLOCKSTATE_FORMAT_VERSION else "old"


def make_palette(states: list[tuple[str, dict[str, str]]], fmt: str) -> nbt.List:
    """Build a palette list from (id, properties) pairs in the given encoding."""
    if fmt == "new":
        if all(not props for _bid, props in states):
            return nbt._make_list(nbt.TAG_STRING, [nbt.String(bid) for bid, _ in states])
        out = []
        for bid, props in states:
            c = nbt.Compound()
            if props:
                c["id"] = nbt.String(bid)
                c["properties"] = nbt.Compound({k: nbt.String(v) for k, v in props.items()})
            else:
                c[""] = nbt.String(bid)
            out.append(c)
        return nbt._make_list(nbt.TAG_COMPOUND, out)
    out = []
    for bid, props in states:
        c = nbt.Compound()
        c["Name"] = nbt.String(bid)
        if props:
            c["Properties"] = nbt.Compound({k: nbt.String(v) for k, v in props.items()})
        out.append(c)
    return nbt._make_list(nbt.TAG_COMPOUND, out)


# --------------------------------------------------------------------------
# Section access
# --------------------------------------------------------------------------

def section_block_indices(section) -> tuple[nbt.List, np.ndarray] | None:
    """(palette, 4096 indices in y*256+z*16+x order) or None if the section has no blocks."""
    bs = section.get("block_states")
    if bs is None or "palette" not in bs or not len(bs["palette"]):
        return None
    pal = bs["palette"]
    data = bs.get("data")
    if len(pal) == 1 or data is None or not len(data):
        return pal, np.zeros(4096, dtype=np.int32)
    bits = bits_for_data(len(data), 4096, block_bits(len(pal)))
    idx = unpack_indices(data, bits, 4096)
    np.minimum(idx, len(pal) - 1, out=idx)  # corrupt data: clamp instead of crashing
    return pal, idx


def section_biome_indices(section) -> tuple[nbt.List, np.ndarray] | None:
    """(palette, indices): 64 indices (4x4x4 cells, before 26.4) or 4096 (one per block, 26.4+)."""
    bi = section.get("biomes")
    if bi is None or "palette" not in bi or not len(bi["palette"]):
        return None
    pal = bi["palette"]
    data = bi.get("data")
    if len(pal) == 1 or data is None or not len(data):
        return pal, np.zeros(64, dtype=np.int32)
    # 64 cells never need more than 7 longs; per-block data always needs at least 64
    count = 64 if len(data) < 64 else 4096
    bits = bits_for_data(len(data), count, biome_bits(len(pal)))
    idx = unpack_indices(data, bits, count)
    np.minimum(idx, len(pal) - 1, out=idx)
    return pal, idx


def set_section_container(section, key: str, palette: nbt.List, indices: np.ndarray, biome: bool) -> None:
    """Store palette + indices, compacting unused palette entries the way Minecraft expects."""
    used = np.unique(indices)
    if len(used) < len(palette):
        remap = np.full(len(palette), -1, dtype=np.int32)
        remap[used] = np.arange(len(used), dtype=np.int32)
        indices = remap[indices]
        palette = nbt._make_list(palette.subtype, [palette[int(i)] for i in used])
        if palette.subtype == nbt.TAG_COMPOUND and key == "block_states":
            states = [(entry_id(e), entry_props(e)) for e in palette]
            fmt = palette_format(palette) or "old"
            palette = make_palette(states, fmt)
    container = nbt.Compound()
    container["palette"] = palette
    bits = biome_bits(len(palette)) if biome else block_bits(len(palette))
    if bits:
        container["data"] = pack_indices(indices, bits)
    section[key] = container


# --------------------------------------------------------------------------
# Fast chunk summaries (no full NBT parse)
# --------------------------------------------------------------------------

_FIELDS = {
    "InhabitedTime": (b"\x04\x00\x0dInhabitedTime", "q"),
    "LastUpdate": (b"\x04\x00\x0aLastUpdate", "q"),
    "DataVersion": (b"\x03\x00\x0bDataVersion", "i"),
    "xPos": (b"\x03\x00\x04xPos", "i"),
    "zPos": (b"\x03\x00\x04zPos", "i"),
}
_STATUS = b"\x08\x00\x06Status"
_STATUS_NEW = b"\x08\x00\x06status"   # renamed in 26.4


def _find_unique(raw: bytes, pattern: bytes) -> int:
    p = raw.find(pattern)
    if p < 0:
        return -1
    if raw.find(pattern, p + 1) >= 0:
        return -2  # ambiguous: a nested tag with the same name exists
    return p


def summarize_chunk(raw: bytes) -> dict:
    """InhabitedTime, LastUpdate, DataVersion, Status, xPos, zPos of an uncompressed chunk.

    Uses a byte search for speed; if any field name occurs more than once (a mod
    or nested tag reusing the name) it falls back to a full parse."""
    out: dict = {}
    for key, (pat, code) in _FIELDS.items():
        p = _find_unique(raw, pat)
        if p == -2:
            return _summarize_full(raw)
        if p >= 0:
            out[key] = struct.unpack_from(">" + code, raw, p + len(pat))[0]
    pat = _STATUS
    p = _find_unique(raw, _STATUS)
    if p == -1:
        pat = _STATUS_NEW
        p = _find_unique(raw, _STATUS_NEW)
    if p == -2:
        return _summarize_full(raw)
    if p >= 0:
        q = p + len(pat)
        n = int.from_bytes(raw[q:q + 2], "big")
        out["Status"] = raw[q + 2:q + 2 + n].decode("utf-8", "replace")
    return out


def _summarize_full(raw: bytes) -> dict:
    _n, tag, _ = nbt.read_named_tag(raw)
    out = {}
    for k in ("InhabitedTime", "LastUpdate", "DataVersion", "xPos", "zPos"):
        if k in tag:
            out[k] = int(tag[k])
    st = chunk_status(tag)
    if st is not None:
        out["Status"] = st
    return out


def chunk_status(tag) -> str | None:
    """Generation status of a chunk (or its pre-1.18 ``Level``): ``Status`` before 26.4, ``status`` since."""
    for k in ("Status", "status"):
        if k in tag:
            return str(tag[k])
    return None


def status_code(status: str | None) -> int:
    if status is None:
        return -1
    if ":" not in status:
        status = "minecraft:" + status
    return STATUS_INDEX.get(status, -1)


_BLOCK_ID_RE = re.compile(r"^[a-z0-9_.\-]+:[a-z0-9_.\-/]+$")


def normalize_id(text: str) -> str:
    text = text.strip().lower()
    if text and ":" not in text:
        text = "minecraft:" + text
    return text


def valid_id(text: str) -> bool:
    return bool(_BLOCK_ID_RE.match(text))
