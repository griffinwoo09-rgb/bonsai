"""Unit tests for the NBT, SNBT, region, chunk and backup layers."""
import gzip
import os
import struct
import zlib

import numpy as np
import pytest

from bonsai.core import backup, chunk, nbt, region, snbt
from bonsai.core.nbt import (Byte, ByteArray, Compound, Double, Float, Int, IntArray, List, Long, LongArray,
                             Short, String)


def sample_tree():
    return Compound({
        "byte": Byte(-128), "short": Short(32767), "int": Int(-2147483648), "long": Long(9223372036854775807),
        "float": Float(0.1), "double": Double(-1.5e300), "string": String("héllo \U0001F333 \x00 end"),
        "bytes": ByteArray([-1, 0, 127]), "ints": IntArray([1, -2, 2147483647]),
        "longs": LongArray([-(1 << 63), 0, (1 << 63) - 1]),
        "empty_list": List([]), "list_c": List([Compound({"a": Int(1)}), Compound()]),
        "list_l": List([List([Short(1)]), List([])]), "nested": Compound({"deep": Compound({"x": String("")})}),
        "list_f": List([Float(1.5), Float(-0.25)]), "unicode key ü": Byte(1),
    })


@pytest.mark.parametrize("endian", ["big", "little"])
def test_nbt_roundtrip(endian):
    t = sample_tree()
    data = nbt.write_named_tag(t, "root", endian)
    name, back, end = nbt.read_named_tag(data, endian)
    assert name == "root" and end == len(data)
    assert nbt.tags_equal(t, back)
    assert nbt.write_named_tag(back, "root", endian) == data


def test_types_are_preserved():
    _n, back, _ = nbt.read_named_tag(nbt.write_named_tag(sample_tree()))
    assert type(back["short"]) is Short and type(back["float"]) is Float
    assert back["list_f"].subtype == nbt.TAG_FLOAT
    assert back["empty_list"].subtype == nbt.TAG_END


def test_modified_utf8():
    s = "a\x00b\U0001F600cé"
    raw = nbt.encode_mutf8(s)
    assert b"\x00" not in raw  # null is 0xC0 0x80 in modified UTF-8
    assert b"\xc0\x80" in raw and b"\xed\xa0\xbd" in raw  # surrogate pair encoding
    assert nbt.decode_mutf8(raw) == s


def test_range_checks():
    with pytest.raises(nbt.NBTError):
        Byte(128)
    with pytest.raises(nbt.NBTError):
        IntArray([1 << 31])
    with pytest.raises(nbt.NBTError):
        List([Int(1), Short(1)])


def test_truncated_data_raises():
    data = nbt.write_named_tag(sample_tree())
    for cut in (1, 5, len(data) // 2, len(data) - 1):
        with pytest.raises(nbt.NBTError):
            nbt.read_named_tag(data[:cut])


def test_file_compressions(tmp_path):
    for comp in ("gzip", "zlib", "none"):
        f = nbt.NBTFile(sample_tree(), "", comp)
        p = tmp_path / f"t_{comp}.dat"
        f.save(p)
        g = nbt.NBTFile.load(p)
        assert g.compression == comp and nbt.tags_equal(g.root, f.root)
    raw = p.read_bytes()
    assert nbt.detect_compression(gzip.compress(raw)) == "gzip"
    assert nbt.detect_compression(zlib.compress(raw)) == "zlib"


def test_bedrock_level_dat(tmp_path):
    body = nbt.write_named_tag(Compound({"LevelName": String("BE")}), "", "little")
    p = tmp_path / "level.dat"
    p.write_bytes(struct.pack("<ii", 10, len(body)) + body)
    f = nbt.NBTFile.load(p)
    assert f.endian == "little" and f.bedrock_header == 10 and f.root["LevelName"] == "BE"
    assert f.to_bytes() == p.read_bytes()


# ---------------------------------------------------------------- SNBT

def test_snbt_roundtrip_compact_and_pretty():
    t = sample_tree()
    for indent in (None, 2):
        text = snbt.to_snbt(t, indent)
        assert nbt.tags_equal(snbt.parse_snbt(text), t), text


@pytest.mark.parametrize("text,expected", [
    ("1b", Byte(1)), ("-5s", Short(-5)), ("7", Int(7)), ("7L", Long(7)), ("1.5f", Float(1.5)),
    ("1.5", Double(1.5)), ("2d", Double(2)), ("true", Byte(1)), ("false", Byte(0)), ("0x7F", Int(127)),
    ("1_000", Int(1000)), ("255ub", Byte(-1)), ("'it''s'", None), ('"a\\"b"', String('a"b')),
    ("abc", String("abc")), ("[B;1b,2b]", ByteArray([1, 2])), ("[I;]", IntArray([])), ("[L;1L,-1L]", LongArray([1, -1])),
    ("[]", List([])), ("{}", Compound()), ("1e3", Double(1000.0)), ("-.5f", Float(-0.5)),
])
def test_snbt_values(text, expected):
    if expected is None:
        with pytest.raises(snbt.SNBTError):
            snbt.parse_snbt(text)
        return
    got = snbt.parse_snbt(text)
    assert nbt.tags_equal(got, expected), (text, got)


@pytest.mark.parametrize("bad", ["{a:1", "[1,2b]", "{a 1}", "128b", "[B;1L]", "\"open", "{a:1}}", ""])
def test_snbt_errors(bad):
    with pytest.raises(snbt.SNBTError):
        snbt.parse_snbt(bad)


def test_snbt_strings_escape():
    s = String("line1\nline2\t'q'\"dq\"\\ \x01")
    assert snbt.parse_snbt(snbt.to_snbt(s)) == s


# ---------------------------------------------------------------- chunk helpers

@pytest.mark.parametrize("bits", [1, 2, 4, 5, 6, 7, 8, 9, 12, 15])
def test_pack_unpack(bits):
    rng = np.random.default_rng(bits)
    vals = rng.integers(0, 1 << bits, 4096)
    packed = chunk.pack_indices(vals, bits)
    assert len(packed) == chunk.packed_length(4096, bits)
    assert np.array_equal(chunk.unpack_indices(packed, bits, 4096), vals)


def test_bit_rules():
    assert chunk.block_bits(1) == 0 and chunk.block_bits(2) == 4 and chunk.block_bits(17) == 5
    assert chunk.block_bits(300) == 9 and chunk.biome_bits(2) == 1 and chunk.biome_bits(5) == 3


def test_palette_formats():
    states = [("minecraft:stone", {}), ("minecraft:oak_log", {"axis": "y"})]
    new = chunk.make_palette(states, "new")
    assert new.subtype == nbt.TAG_COMPOUND and "" in new[0] and new[1]["id"] == "minecraft:oak_log"
    assert chunk.make_palette([("minecraft:stone", {})], "new").subtype == nbt.TAG_STRING
    old = chunk.make_palette(states, "old")
    for pal in (new, old):
        assert [chunk.entry_id(e) for e in pal] == ["minecraft:stone", "minecraft:oak_log"]
        assert chunk.entry_props(pal[1]) == {"axis": "y"}
    assert chunk.palette_format(new) == "new" and chunk.palette_format(old) == "old"


def test_summarize_chunk_fast_and_fallback():
    c = Compound({"DataVersion": Int(5023), "InhabitedTime": Long(1234), "LastUpdate": Long(99),
                  "Status": String("minecraft:full"), "xPos": Int(-3), "zPos": Int(7)})
    raw = nbt.write_named_tag(c)
    s = chunk.summarize_chunk(raw)
    assert s == {"InhabitedTime": 1234, "LastUpdate": 99, "DataVersion": 5023, "xPos": -3, "zPos": 7,
                 "Status": "minecraft:full"}
    c["nested"] = Compound({"InhabitedTime": Long(5)})  # ambiguous -> full parse must still be right
    assert chunk.summarize_chunk(nbt.write_named_tag(c))["InhabitedTime"] == 1234


# ---------------------------------------------------------------- region files

def make_chunk(cx, cz, inhabited=0, status="minecraft:full", payload=0):
    c = Compound({"DataVersion": Int(5023), "xPos": Int(cx), "zPos": Int(cz), "yPos": Int(-4),
                  "Status": String(status), "InhabitedTime": Long(inhabited), "LastUpdate": Long(1)})
    if payload:
        c["junk"] = ByteArray(np.frombuffer(os.urandom(payload), dtype=np.int8))
    return c


def test_region_write_read_delete(tmp_path):
    p = tmp_path / "r.1.-1.mca"
    chunks = {i: make_chunk(32 + (i & 31), -32 + (i >> 5), inhabited=i) for i in range(0, 1024, 7)}
    region.write_region(p, chunks)
    r = region.RegionFile(p)
    assert r.rx == 1 and r.rz == -1 and set(r.indices()) == set(chunks)
    for i, c in chunks.items():
        assert nbt.tags_equal(r.read_chunk(i), c)
    size_before = os.path.getsize(p)
    ed = region.RegionEditor(r)
    for i in list(chunks)[::2]:
        ed.delete(i)
    ed.save()
    r2 = region.RegionFile(p)
    assert set(r2.indices()) == set(list(chunks)[1::2])
    assert os.path.getsize(p) < size_before
    for i in r2.indices():
        assert nbt.tags_equal(r2.read_chunk(i), chunks[i])


def test_region_external_chunks(tmp_path):
    p = tmp_path / "r.0.0.mca"
    region.write_region(p, {0: make_chunk(0, 0)})
    ed = region.RegionEditor(p)
    big = make_chunk(1, 0, payload=1_200_000)  # random bytes: does not compress below 255 sectors
    ed.put(1, big)
    ed.save()
    r = region.RegionFile(p)
    assert r.compression_of(1) & region.EXTERNAL_FLAG
    assert os.path.exists(tmp_path / "c.1.0.mcc")
    assert nbt.tags_equal(r.read_chunk(1), big)
    ed = region.RegionEditor(r)
    ed.delete(1)
    ed.save()
    assert not os.path.exists(tmp_path / "c.1.0.mcc")
    assert region.RegionFile(p).indices() == [0]


def test_region_all_deleted_removes_file(tmp_path):
    p = tmp_path / "r.0.0.mca"
    region.write_region(p, {5: make_chunk(5, 0)})
    ed = region.RegionEditor(p)
    ed.delete(5)
    assert ed.save() == 0 and not p.exists()


def test_lz4_chunks(tmp_path):
    import lz4.block
    c = make_chunk(0, 0, payload=3000)
    c["text"] = String("x" * 50000)
    raw = nbt.write_named_tag(c)
    blocks = bytearray()
    for start in range(0, len(raw), 65536):
        part = raw[start:start + 65536]
        comp = lz4.block.compress(part, store_size=False)
        blocks += b"LZ4Block" + bytes([0x20 | 6]) + struct.pack("<iii", len(comp), len(part), 0) + comp
    blocks += b"LZ4Block" + bytes([0x10]) + struct.pack("<iii", 0, 0, 0)
    assert region.lz4_stream_decompress(bytes(blocks)) == raw
    # pure-python fallback must agree with the C implementation
    first = bytes(blocks[21:21 + struct.unpack_from("<i", blocks, 9)[0]])
    olen = struct.unpack_from("<i", blocks, 13)[0]
    assert region._lz4_block_decompress_py(first, olen) == raw[:olen]
    # a region holding an LZ4 chunk
    p = tmp_path / "r.0.0.mca"
    blob = struct.pack(">iB", len(blocks) + 1, region.COMP_LZ4) + bytes(blocks)
    n = (len(blob) + 4095) // 4096
    header = np.zeros(1024, np.uint32)
    header[0] = (2 << 8) | n
    p.write_bytes(header.astype(">u4").tobytes() + bytes(4096) + blob + bytes(n * 4096 - len(blob)))
    assert region.RegionFile(p).read_chunk_bytes(0) == raw


def test_corrupt_chunk_is_reported_not_crash(tmp_path):
    p = tmp_path / "r.0.0.mca"
    region.write_region(p, {0: make_chunk(0, 0), 1: make_chunk(1, 0)})
    data = bytearray(p.read_bytes())
    loc = struct.unpack_from(">I", data, 4)[0]
    off = (loc >> 8) * 4096
    data[off + 10:off + 30] = b"\xff" * 20  # garble the zlib stream of chunk 1
    p.write_bytes(bytes(data))
    r = region.RegionFile(p)
    assert nbt.tags_equal(r.read_chunk(0), make_chunk(0, 0))
    with pytest.raises(region.ChunkError):
        r.read_chunk(1)
    # rewriting keeps the unreadable chunk's bytes untouched
    ed = region.RegionEditor(r)
    ed.put(0, make_chunk(0, 0, inhabited=5))
    ed.save()
    assert region.RegionFile(p).stored_blob(1) == r.stored_blob(1)


# ---------------------------------------------------------------- backups

def test_snapshot_restore(tmp_path):
    world = tmp_path / "world"
    (world / "sub").mkdir(parents=True)
    a = world / "sub" / "a.bin"
    a.write_bytes(b"original")
    b = world / "b.bin"
    s = backup.BackupSession(str(world), "test", root=str(tmp_path / "bk"))
    s.protect(str(a))
    s.protect(str(b))  # does not exist yet
    a.write_bytes(b"changed")
    b.write_bytes(b"new file")
    s.finish()
    backup.restore_snapshot(s.dir)
    assert a.read_bytes() == b"original" and not b.exists()


def make_world(tmp_path, name="w"):
    world = tmp_path / name
    (world / "region").mkdir(parents=True)
    (world / "level.dat").write_bytes(b"abc")
    (world / "session.lock").write_bytes(b"x")
    (world / "region" / "r.0.0.mca").write_bytes(os.urandom(20000))
    return world


def test_zip_backup_roundtrip(tmp_path):
    world = make_world(tmp_path)
    original = (world / "region" / "r.0.0.mca").read_bytes()
    z = backup.zip_world(str(world), root=str(tmp_path / "bk"), label="Before prune", auto=True)
    import zipfile
    zf = zipfile.ZipFile(z)
    names = zf.namelist()
    assert "w/level.dat" in names and "w/region/r.0.0.mca" in names
    assert not any("session.lock" in n for n in names)
    assert zf.getinfo("w/region/r.0.0.mca").compress_type == zipfile.ZIP_STORED
    info = backup.list_backups(str(world), root=str(tmp_path / "bk"))
    assert len(info) == 1 and info[0].label == "Before prune" and info[0].auto
    # break the world, add a stray file, then restore
    (world / "level.dat").write_bytes(b"broken")
    (world / "region" / "r.0.0.mca").write_bytes(b"x")
    (world / "region" / "r.5.5.mca").write_bytes(b"new")
    backup.restore_zip(z, str(world))
    assert (world / "level.dat").read_bytes() == b"abc"
    assert (world / "region" / "r.0.0.mca").read_bytes() == original
    assert not (world / "region" / "r.5.5.mca").exists()
    assert (world / "session.lock").exists()
    # nothing is left next to the world (Minecraft would show it as a world)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bk", "w"]


def test_backup_expiry_keeps_manual_and_newest(tmp_path):
    import time as _t
    world = make_world(tmp_path)
    root = str(tmp_path / "bk")
    manual = backup.zip_world(str(world), root=root, label="Manual", auto=False)
    autos = []
    for i in range(3):
        _t.sleep(0.01)
        autos.append(backup.zip_world(str(world), root=root, label=f"auto {i}", auto=True))
    now = _t.time()
    assert backup.expire_auto_backups(str(world), 30, root, now=now) == 0          # all fresh
    assert backup.expire_auto_backups(str(world), 0, root, now=now + 1e9) == 0     # 0 = never
    # 40 days later: old automatic ones go, the manual one and the newest stay
    assert backup.expire_all_auto_backups(30, root, now=now + 40 * 86400) == 2
    left = {b.path for b in backup.list_backups(str(world), root)}
    assert left == {manual, autos[-1]}


def test_backup_dirs_differ_for_same_named_worlds(tmp_path):
    a = backup.world_backup_dir(str(tmp_path / "x" / "New World"))
    b = backup.world_backup_dir(str(tmp_path / "y" / "New World"))
    assert a != b and os.path.basename(a).startswith("New World")


def test_restore_rejects_damaged_zip(tmp_path):
    world = make_world(tmp_path)
    z = backup.zip_world(str(world), root=str(tmp_path / "bk"))
    data = bytearray(open(z, "rb").read())
    pos = data.find(b"abc")
    data[pos:pos + 3] = b"xyz"
    open(z, "wb").write(bytes(data))
    with pytest.raises(Exception):
        backup.restore_zip(z, str(world))
    assert (world / "level.dat").read_bytes() == b"abc"  # untouched
