"""World check, map export, copying chunks between worlds and the update check."""
import os

import numpy as np
import pytest

from bonsai.core import export, health, nbt, region, transfer, updates, world
from bonsai.core.nbt import Compound, Int, List, Long, String

OW = "minecraft:overworld"


def terrain(cx, cz, block="minecraft:stone", version=4000, pad=0):
    sec = Compound({"Y": nbt.Byte(4), "block_states": Compound({"palette": List([Compound({"Name": String(block)})])})})
    c = Compound({"DataVersion": Int(version), "Status": String("minecraft:full"), "InhabitedTime": Long(9),
                  "xPos": Int(cx), "zPos": Int(cz), "sections": List([sec])})
    if pad:
        c["pad"] = nbt.ByteArray(np.random.default_rng(1).integers(-128, 127, pad).tolist())
    return c


def entities(cx, cz, n=1):
    return Compound({"DataVersion": Int(4000), "Position": nbt.IntArray([cx, cz]),
                     "Entities": List([Compound({"id": String("minecraft:cow")}) for _ in range(n)])})


def make_world(root, name, version=4000, **kinds):
    """``kinds``: region / entities / poi -> {(rx, rz): {index: chunk}}"""
    p = root / name
    p.mkdir()
    nbt.NBTFile(Compound({"Data": Compound({"LevelName": String(name), "DataVersion": Int(version)})}), "",
                "gzip").save(p / "level.dat")
    (p / "region").mkdir()
    for kind, regions in kinds.items():
        (p / kind).mkdir(exist_ok=True)
        for key, chunks in regions.items():
            region.write_region(p / kind / region.region_name(*key), chunks)
    return world.World(str(p))


def clip(w, *chunks):
    return transfer.Clip(w.path, w.name, OW, "Overworld", frozenset(chunks))


def raw(w, kind, key, i):
    return region.RegionFile(w.dimension(OW).region_files(kind)[key]).read_chunk_bytes(i)


# ---------------------------------------------------------------- copy

def test_paste_replaces_all_three_kinds_and_leaves_neighbours_alone(tmp_path):
    a = make_world(tmp_path, "a", region={(0, 0): {0: terrain(0, 0, "minecraft:gold_block"), 1: terrain(1, 0)},
                                          (-1, 0): {31: terrain(-1, 0)}},
                   entities={(0, 0): {1: entities(1, 0)}})
    b = make_world(tmp_path, "b", region={(0, 0): {0: terrain(0, 0), 2: terrain(2, 0)}},
                   entities={(0, 0): {0: entities(0, 0, 5), 2: entities(2, 0)}},
                   poi={(0, 0): {0: Compound({"DataVersion": Int(4000)})}})
    before = raw(b, "region", (0, 0), 2), raw(b, "entities", (0, 0), 2)
    rep = transfer.paste(b, clip(a, (0, 0), (1, 0), (-1, 0), (9, 9)))
    assert rep.copied == 3 and not rep.problems
    for key, i in (((0, 0), 0), ((0, 0), 1), ((-1, 0), 31)):          # (-1, 0) had no region file before
        assert raw(b, "region", key, i) == raw(a, "region", key, i)
    ents = region.RegionFile(b.dimension(OW).region_files("entities")[(0, 0)])
    assert not ents.has_chunk(0)                                       # old cows don't stay behind
    assert ents.read_chunk_bytes(1) == raw(a, "entities", (0, 0), 1)
    assert (0, 0) not in b.dimension(OW).region_files("poi")
    assert (raw(b, "region", (0, 0), 2), raw(b, "entities", (0, 0), 2)) == before


def test_paste_oversized_chunk(tmp_path):
    a = make_world(tmp_path, "a")
    p = os.path.join(a.path, "region", "r.0.0.mca")
    nbt.atomic_write(p, bytes(8192))
    ed = region.RegionEditor(p)
    ed.put(3, terrain(3, 0, pad=1_400_000))
    ed.save()
    assert os.path.exists(os.path.join(a.path, "region", "c.3.0.mcc"))
    b = make_world(tmp_path, "b")
    assert transfer.paste(b, clip(a, (3, 0))).copied == 1
    assert os.path.exists(os.path.join(b.path, "region", "c.3.0.mcc"))
    assert raw(b, "region", (0, 0), 3) == raw(a, "region", (0, 0), 3)


def test_paste_refusals_write_nothing(tmp_path, monkeypatch):
    a = make_world(tmp_path, "a", 5000, region={(0, 0): {0: terrain(0, 0)}, (1, 0): {0: terrain(32, 0, version=5000)}})
    b = make_world(tmp_path, "b")
    with pytest.raises(transfer.TransferError, match="newer"):
        transfer.paste(b, clip(a, (0, 0), (32, 0)))
    with pytest.raises(transfer.TransferError, match="this world"):
        transfer.paste(a, clip(a, (0, 0)))
    for locked in (a.path, b.path):
        monkeypatch.setattr(world, "is_world_locked", lambda p, locked=locked: p == locked)
        with pytest.raises(RuntimeError, match="open in Minecraft"):
            transfer.paste(b, clip(a, (0, 0)))
    assert not b.dimension(OW).region_files()


def damage(w, kind, i):
    p = w.dimension(OW).region_files(kind)[(0, 0)]
    data = bytearray(open(p, "rb").read())
    start = region.RegionFile(p).location(i).sector * 4096
    data[start + 5:start + 25] = b"\xff" * 20
    open(p, "wb").write(data)


def test_paste_skips_unreadable_chunks(tmp_path):
    a = make_world(tmp_path, "a", region={(0, 0): {0: terrain(0, 0), 1: terrain(1, 0)}})
    damage(a, "region", 0)
    b = make_world(tmp_path, "b", region={(0, 0): {0: terrain(0, 0)}})
    before = raw(b, "region", (0, 0), 0)
    rep = transfer.paste(b, clip(a, (0, 0), (1, 0)))
    assert rep.copied == 1 and len(rep.problems) == 1
    assert raw(b, "region", (0, 0), 0) == before


# ---------------------------------------------------------------- health

def test_health_finds_and_fixes(tmp_path):
    w = make_world(tmp_path, "w", region={(0, 0): {0: terrain(0, 0), 1: terrain(1, 0), 2: terrain(2, 0)}, (5, 5): {}},
                   entities={(0, 0): {1: entities(1, 0, health.CROWDED), 2: entities(2, 0), 7: entities(7, 0)}})
    damage(w, "region", 0)
    damage(w, "entities", 2)
    found = {f.kind: f for f in health.check_world(w)}
    assert {k: f.chunks for k, f in found.items()} == {
        "unreadable": {(0, 0)}, "unreadable_entities": {(2, 0)}, "crowded": {(1, 0)}, "orphans": {(7, 0)},
        "empty": set()}
    assert found["empty"].count == 1
    for kind in ("unreadable", "unreadable_entities", "orphans", "empty"):
        assert health.fix(w, found[kind]) == []
    assert [f.kind for f in health.check_world(w)] == ["crowded"]
    left = region.RegionFile(w.dimension(OW).region_files()[(0, 0)])
    assert left.indices() == [1, 2]                                   # terrain of the bad-entities chunk survives


# ---------------------------------------------------------------- export

def test_export_crops_masks_and_scales(tmp_path, monkeypatch):
    w = make_world(tmp_path, "w", region={(-1, 0): {31: terrain(-1, 0, "minecraft:gold_block")},
                                          (0, 0): {0: terrain(0, 0), 34: terrain(2, 1)}})
    dim = w.dimension(OW)
    img, s = export.draw(dim)
    assert s == 1 and img.shape == (32, 64, 4)
    assert (img[:16, :32, 3] == 255).all() and not img[16:, :32, 3].any() and (img[16:, 48:, 3] == 255).all()
    assert tuple(img[5, 5, :3]) != tuple(img[5, 20, :3])
    only, _ = export.draw(dim, {(-1, 0)})
    assert only.shape == (16, 16, 4) and np.array_equal(only, img[:16, :16])
    monkeypatch.setattr(export, "MAX_SIDE", 20)
    small, s = export.draw(dim)
    assert s == 4 and small.shape == (8, 16, 4) and (small[:4, :8, 3] == 255).all()
    with pytest.raises(ValueError):
        export.draw(dim, {(500, 500)})


# ---------------------------------------------------------------- updates

@pytest.mark.parametrize("tag,current,newer", [("v2.0.1", "2.0.0", True), ("v2.10.0", "2.9.0", True),
                                               ("v2.0", "2.0.0", False), ("v1.9.9", "2.0.0", False),
                                               ("nightly", "2.0.0", False), ("", "2.0.0", False)])
def test_is_newer(tag, current, newer):
    assert updates.is_newer(tag, current) is newer
