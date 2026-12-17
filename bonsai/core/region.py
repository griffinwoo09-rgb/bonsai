"""Anvil region files (``r.X.Z.mca``) used for terrain, entity and POI storage.

Layout: a 4 KiB table of chunk locations (3-byte sector offset + 1-byte sector
count), a 4 KiB table of timestamps, then 4 KiB sectors.  Each chunk starts with
a 4-byte length and a 1-byte compression id.  Chunks over 255 sectors are kept
in a separate ``c.X.Z.mcc`` file and flagged with bit 128 of the compression id.
"""
from __future__ import annotations

import os
import re
import struct
import time
import zlib
from dataclasses import dataclass

import numpy as np

from . import nbt

SECTOR = 4096
HEADER_BYTES = 2 * SECTOR

COMP_GZIP = 1
COMP_ZLIB = 2
COMP_NONE = 3
COMP_LZ4 = 4
COMP_CUSTOM = 127
EXTERNAL_FLAG = 128

COMPRESSION_NAMES = {COMP_GZIP: "GZip", COMP_ZLIB: "Zlib", COMP_NONE: "None",
                     COMP_LZ4: "LZ4", COMP_CUSTOM: "Custom"}

REGION_RE = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.mca$")

try:  # optional fast path
    import lz4.block as _lz4block
except Exception:  # pragma: no cover - fallback is tested separately
    _lz4block = None


class ChunkError(Exception):
    """A chunk exists in the header but its data cannot be read."""


def parse_region_name(name: str) -> tuple[int, int] | None:
    m = REGION_RE.match(name)
    return (int(m.group(1)), int(m.group(2))) if m else None


def region_name(rx: int, rz: int) -> str:
    return f"r.{rx}.{rz}.mca"


def chunk_index(cx: int, cz: int) -> int:
    return (cx & 31) + (cz & 31) * 32


# --------------------------------------------------------------------------
# LZ4 (lz4-java LZ4BlockOutputStream framing, used by region-file-compression=lz4)
# --------------------------------------------------------------------------

_LZ4_MAGIC = b"LZ4Block"
_LZ4_RAW = 0x10
_LZ4_COMPRESSED = 0x20


def _lz4_block_decompress_py(src: bytes, out_len: int) -> bytes:
    dst = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        dst += src[i:i + lit]
        i += lit
        if i >= n:
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0:
            raise ChunkError("corrupt LZ4 data (zero offset)")
        ml = token & 15
        if ml == 15:
            while True:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        start = len(dst) - off
        if start < 0:
            raise ChunkError("corrupt LZ4 data (offset before start)")
        if off >= ml:
            dst += dst[start:start + ml]
        else:
            for k in range(ml):
                dst.append(dst[start + k])
    if len(dst) != out_len:
        raise ChunkError("corrupt LZ4 data (wrong length)")
    return bytes(dst)


def lz4_stream_decompress(data: bytes) -> bytes:
    out = bytearray()
    pos = 0
    while pos < len(data):
        if data[pos:pos + 8] != _LZ4_MAGIC or pos + 21 > len(data):
            raise ChunkError("corrupt LZ4 stream header")
        token = data[pos + 8]
        clen, olen, _check = struct.unpack_from("<iii", data, pos + 9)
        pos += 21
        if olen == 0:
            break  # end-of-stream marker
        if clen < 0 or pos + clen > len(data):
            raise ChunkError("truncated LZ4 stream")
        block = data[pos:pos + clen]
        pos += clen
        method = token & 0xF0
        if method == _LZ4_RAW:
            out += block
        elif method == _LZ4_COMPRESSED:
            if _lz4block is not None:
                out += _lz4block.decompress(block, uncompressed_size=olen)
            else:
                out += _lz4_block_decompress_py(block, olen)
        else:
            raise ChunkError(f"unknown LZ4 block method 0x{method:02x}")
    return bytes(out)


def decompress_chunk(ctype: int, payload: bytes) -> bytes:
    if ctype == COMP_ZLIB:
        return zlib.decompress(payload)
    if ctype == COMP_GZIP:
        return zlib.decompress(payload, 31)
    if ctype == COMP_NONE:
        return bytes(payload)
    if ctype == COMP_LZ4:
        return lz4_stream_decompress(payload)
    if ctype == COMP_CUSTOM:
        n = int.from_bytes(payload[:2], "big")
        algo = payload[2:2 + n].decode("utf-8", "replace")
        raise ChunkError(f"chunk uses custom compression '{algo}', which only its mod can read")
    raise ChunkError(f"unknown compression type {ctype}")


def compress_chunk(ctype: int, raw: bytes) -> tuple[int, bytes]:
    """Compress NBT bytes for storage.  LZ4 / custom chunks are re-saved as zlib,
    which every Minecraft version since 1.2 reads regardless of server settings."""
    if ctype == COMP_GZIP:
        return COMP_GZIP, nbt.compress(raw, "gzip")
    if ctype == COMP_NONE:
        return COMP_NONE, raw
    return COMP_ZLIB, zlib.compress(raw, 6)


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

@dataclass
class ChunkLocation:
    index: int
    sector: int
    count: int
    timestamp: int


class RegionFile:
    """Read access to one region file.  The whole file is read into memory."""

    def __init__(self, path: str | os.PathLike):
        self.path = os.fspath(path)
        name = os.path.basename(self.path)
        coords = parse_region_name(name)
        self.rx, self.rz = coords if coords else (0, 0)
        with open(self.path, "rb") as fh:
            self.data = fh.read()
        self.truncated_header = len(self.data) < HEADER_BYTES
        if self.truncated_header:
            self.locations = np.zeros(1024, dtype=np.uint32)
            self.timestamps = np.zeros(1024, dtype=np.int64)
        else:
            self.locations = np.frombuffer(self.data, ">u4", 1024, 0).astype(np.uint32)
            self.timestamps = np.frombuffer(self.data, ">i4", 1024, SECTOR).astype(np.int64)

    # -- header -----------------------------------------------------------
    def present_mask(self) -> np.ndarray:
        return self.locations != 0

    def indices(self) -> list[int]:
        return np.nonzero(self.locations)[0].tolist()

    def has_chunk(self, index: int) -> bool:
        return bool(self.locations[index])

    def location(self, index: int) -> ChunkLocation:
        packed = int(self.locations[index])
        return ChunkLocation(index, packed >> 8, packed & 0xFF, int(self.timestamps[index]))

    def chunk_coords(self, index: int) -> tuple[int, int]:
        return self.rx * 32 + (index & 31), self.rz * 32 + (index >> 5)

    def external_path(self, index: int) -> str:
        cx, cz = self.chunk_coords(index)
        return os.path.join(os.path.dirname(self.path), f"c.{cx}.{cz}.mcc")

    # -- data -------------------------------------------------------------
    def stored_blob(self, index: int) -> bytes | None:
        """The bytes stored in the sectors for this chunk (length prefix included), or None."""
        packed = int(self.locations[index])
        if not packed:
            return None
        sector, count = packed >> 8, packed & 0xFF
        start = sector * SECTOR
        if sector < 2 or start >= len(self.data):
            return None
        end = min(start + count * SECTOR, len(self.data))
        blob = self.data[start:end]
        if len(blob) >= 5:
            length = int.from_bytes(blob[:4], "big")
            if 0 < length <= len(blob) - 4:
                blob = blob[:4 + length]
        return blob

    def read_raw(self, index: int) -> tuple[int, bytes, bool]:
        """Return (compression id, compressed payload, is_external)."""
        packed = int(self.locations[index])
        if not packed:
            raise ChunkError("chunk does not exist")
        sector, count = packed >> 8, packed & 0xFF
        start = sector * SECTOR
        if sector < 2:
            raise ChunkError("chunk points into the region header")
        if start + 5 > len(self.data):
            raise ChunkError("chunk header is outside the file (file truncated)")
        length = int.from_bytes(self.data[start:start + 4], "big")
        ctype = self.data[start + 4]
        if length == 0:
            raise ChunkError("chunk is allocated but its data is missing")
        if ctype & EXTERNAL_FLAG:
            ext = self.external_path(index)
            if not os.path.exists(ext):
                raise ChunkError(f"external chunk file {os.path.basename(ext)} is missing")
            with open(ext, "rb") as fh:
                return ctype & 0x7F, fh.read(), True
        payload_len = length - 1
        avail = min(count * SECTOR, len(self.data) - start) - 5
        if payload_len > avail:
            raise ChunkError(f"chunk data is truncated (expected {payload_len} bytes, found {avail})")
        if payload_len < 0:
            raise ChunkError("chunk has a negative length")
        return ctype, self.data[start + 5:start + 5 + payload_len], False

    def read_chunk_bytes(self, index: int) -> bytes:
        ctype, payload, _ = self.read_raw(index)
        try:
            return decompress_chunk(ctype, payload)
        except (zlib.error, ValueError, IndexError, RuntimeError) as exc:
            raise ChunkError(f"chunk data is corrupt ({exc})") from exc

    def read_chunk(self, index: int, skip: frozenset | None = None) -> nbt.Compound:
        raw = self.read_chunk_bytes(index)
        try:
            _name, tag, _ = nbt.read_named_tag(raw, skip=skip)
        except nbt.NBTError as exc:
            raise ChunkError(f"chunk NBT is corrupt ({exc})") from exc
        if tag.tag_id != nbt.TAG_COMPOUND:
            raise ChunkError("chunk root is not a compound")
        return tag

    def compression_of(self, index: int) -> int | None:
        packed = int(self.locations[index])
        if not packed:
            return None
        start = (packed >> 8) * SECTOR
        if start + 5 > len(self.data):
            return None
        return self.data[start + 4]


def read_header(path: str | os.PathLike) -> tuple[np.ndarray, int]:
    """(location table as uint32[1024], file size) without reading chunk data."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(SECTOR)
    if len(head) < SECTOR:
        return np.zeros(1024, dtype=np.uint32), size
    return np.frombuffer(head, ">u4", 1024).astype(np.uint32), size


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

class RegionEditor:
    """Collects chunk deletions / replacements and rewrites the file compactly.

    Unchanged chunks are copied byte-for-byte (no recompression).  The file is
    rebuilt without gaps, so deleting chunks really frees disk space.
    """

    def __init__(self, region: RegionFile | str | os.PathLike):
        self.region = region if isinstance(region, RegionFile) else RegionFile(region)
        self._deleted: set[int] = set()
        self._replaced: dict[int, bytes] = {}  # index -> uncompressed NBT bytes

    @property
    def dirty(self) -> bool:
        return bool(self._deleted or self._replaced)

    def delete(self, index: int) -> None:
        self._replaced.pop(index, None)
        if self.region.has_chunk(index):
            self._deleted.add(index)

    def put(self, index: int, chunk: nbt.Compound | bytes) -> None:
        raw = chunk if isinstance(chunk, (bytes, bytearray)) else nbt.write_named_tag(chunk, "")
        self._deleted.discard(index)
        self._replaced[index] = bytes(raw)

    def remaining_count(self) -> int:
        present = set(self.region.indices()) - self._deleted
        return len(present | set(self._replaced))

    def save(self, path: str | os.PathLike | None = None) -> int:
        """Write the region.  Returns the new file size (0 if the file was removed
        because no chunks are left)."""
        reg = self.region
        target = os.fspath(path) if path else reg.path
        target_dir = os.path.dirname(target)
        now = int(time.time())
        locations = np.zeros(1024, dtype=np.uint32)
        stamps = reg.timestamps.astype(np.int64).copy()
        body = bytearray()
        next_sector = 2
        ext_to_write: dict[str, bytes] = {}
        ext_to_remove: list[str] = []

        def ext_path(idx: int) -> str:
            cx, cz = reg.chunk_coords(idx)
            return os.path.join(target_dir, f"c.{cx}.{cz}.mcc")

        order = sorted(set(reg.indices()) | set(self._replaced),
                       key=lambda i: (int(reg.locations[i]) >> 8) if reg.locations[i] else 1 << 30)
        for idx in order:
            if idx in self._deleted:
                if reg.compression_of(idx) is not None and reg.compression_of(idx) & EXTERNAL_FLAG:
                    ext_to_remove.append(ext_path(idx))
                stamps[idx] = 0
                continue
            if idx in self._replaced:
                old_ctype = reg.compression_of(idx)
                old_ctype = (old_ctype & 0x7F) if old_ctype else COMP_ZLIB
                ctype, payload = compress_chunk(old_ctype, self._replaced[idx])
                blob = struct.pack(">iB", len(payload) + 1, ctype) + payload
                if (len(blob) + SECTOR - 1) // SECTOR > 255:
                    ext_to_write[ext_path(idx)] = payload
                    blob = struct.pack(">iB", 1, ctype | EXTERNAL_FLAG)
                else:
                    ext_to_remove.append(ext_path(idx))
                stamps[idx] = now
            else:
                blob = reg.stored_blob(idx)
                if not blob:
                    stamps[idx] = 0
                    continue  # header pointed outside the file: Minecraft treats it as missing
                if path and blob[4:5] and blob[4] & EXTERNAL_FLAG:
                    src = reg.external_path(idx)
                    if os.path.exists(src):
                        with open(src, "rb") as fh:
                            ext_to_write[ext_path(idx)] = fh.read()
            sectors = (len(blob) + SECTOR - 1) // SECTOR
            locations[idx] = (next_sector << 8) | sectors
            body += blob
            pad = sectors * SECTOR - len(blob)
            if pad:
                body += b"\x00" * pad
            next_sector += sectors

        if not locations.any():
            for p in ext_to_remove:
                _remove_quiet(p)
            if os.path.exists(target):
                os.remove(target)
            if path is None:
                reg.data = b""
                reg.locations = locations
            return 0

        header = locations.astype(">u4").tobytes() + stamps.astype(">i4").tobytes()
        for p, data in ext_to_write.items():
            nbt.atomic_write(p, data)
        nbt.atomic_write(target, header + bytes(body))
        for p in ext_to_remove:
            if p not in ext_to_write:
                _remove_quiet(p)
        size = HEADER_BYTES + len(body)
        if path is None:
            self.region = RegionFile(target)
            self._deleted.clear()
            self._replaced.clear()
        return size


def _remove_quiet(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def write_region(path: str | os.PathLike, chunks: dict[int, nbt.Compound],
                 compression: int = COMP_ZLIB) -> None:
    """Create a brand-new region file from chunk compounds (used by tests and tools)."""
    locations = np.zeros(1024, dtype=np.uint32)
    stamps = np.zeros(1024, dtype=np.int64)
    body = bytearray()
    sector = 2
    now = int(time.time())
    for idx in sorted(chunks):
        ctype, payload = compress_chunk(compression, nbt.write_named_tag(chunks[idx], ""))
        blob = struct.pack(">iB", len(payload) + 1, ctype) + payload
        n = (len(blob) + SECTOR - 1) // SECTOR
        if n > 255:
            raise ChunkError("chunk too large for write_region")
        locations[idx] = (sector << 8) | n
        stamps[idx] = now
        body += blob + b"\x00" * (n * SECTOR - len(blob))
        sector += n
    nbt.atomic_write(path, locations.astype(">u4").tobytes() + stamps.astype(">i4").tobytes() + bytes(body))
