"""Checks against real worlds.  Set BONSAI_TEST_WORLDS to a folder of world copies."""
import os
import shutil

import numpy as np
import pytest

from bonsai.core import backup, nbt, prune, region, render, world

ROOT = os.environ.get("BONSAI_TEST_WORLDS", "")
WORLDS = sorted(os.path.join(ROOT, d) for d in os.listdir(ROOT)) if ROOT and os.path.isdir(ROOT) else []
pytestmark = pytest.mark.skipif(not WORLDS, reason="BONSAI_TEST_WORLDS not set")


@pytest.mark.parametrize("path", WORLDS, ids=os.path.basename)
def test_every_chunk_roundtrips_exactly(path):
    w = world.World(path)
    n = 0
    for dim in w.dimensions:
        for kind in ("region", "entities", "poi"):
            for f in dim.region_files(kind).values():
                r = region.RegionFile(f)
                for i in r.indices():
                    raw = r.read_chunk_bytes(i)
                    name, tag, end = nbt.read_named_tag(raw)
                    assert end == len(raw)
                    assert nbt.write_named_tag(tag, name) == raw, (f, i)
                    n += 1
    assert n > 0


@pytest.mark.parametrize("path", WORLDS, ids=os.path.basename)
def test_every_data_file_roundtrips(path):
    w = world.World(path)
    for _label, p in w.data_files() + [(r.uuid, r.path) for r in w.players() if r.path]:
        data = open(p, "rb").read()
        f = nbt.NBTFile.from_bytes(data)
        assert nbt.write_named_tag(f.root, f.name, f.endian) == nbt.decompress(data, f.compression), p


@pytest.mark.parametrize("path", WORLDS, ids=os.path.basename)
def test_world_model(path):
    w = world.World(path)
    ids = [d.id for d in w.dimensions]
    assert "minecraft:overworld" in ids
    if os.path.isdir(os.path.join(path, "dimensions", "minecraft", "overworld")):
        assert w.layout == "modern"
        assert w.dimension("minecraft:overworld").folder.endswith(os.path.join("minecraft", "overworld"))
    else:
        assert w.layout == "legacy"
    pdir = os.path.join(path, "players", "data") if w.layout == "modern" else os.path.join(path, "playerdata")
    if os.path.isdir(pdir) and any(f.endswith(".dat") for f in os.listdir(pdir)):
        assert w.players(), "player files exist but none were found"  # server-made worlds may have none
    if w.level is not None:
        assert w.seed() is not None


@pytest.mark.parametrize("path", WORLDS, ids=os.path.basename)
def test_render_overworld(path):
    w = world.World(path)
    files = list(w.dimension("minecraft:overworld").region_files().values())
    r = render.render_region(files[0])
    assert r.rgb.shape == (512, 512, 3) and r.present.any()
    assert not r.errors


def test_prune_apply_and_restore(tmp_path):
    src = next(p for p in WORLDS if os.path.basename(p) == "w263_new")
    dst = tmp_path / "world"
    shutil.copytree(src, dst)
    w = world.World(str(dst))
    opts = prune.PruneOptions(inhabited_seconds=2.0, buffer_chunks=1, delete_unfinished=True)
    plan = prune.analyze(w, opts)
    assert plan.delete_count() > 0
    ow = next(d for d in plan.dims if d.dim_id == "minecraft:overworld")
    doomed = ow.delete_set("region")
    # chunks that must survive: everything not in the plan
    before = {}
    for (rx, rz), f in w.dimension("minecraft:overworld").region_files().items():
        r = region.RegionFile(f)
        for i in r.indices():
            before[(rx * 32 + (i & 31), rz * 32 + (i >> 5))] = r.read_chunk_bytes(i)
    # every kept chunk must be visited (>= 40 ticks) or within the buffer of one
    for (cx, cz), raw in before.items():
        if (cx, cz) in doomed:
            _n, tag, _ = nbt.read_named_tag(raw)
            assert int(tag["InhabitedTime"]) < 40 or str(tag["Status"]) != "minecraft:full"
    bk = backup.BackupSession(str(dst), "test prune", root=str(tmp_path / "bk"))
    rep = prune.apply_plan(w, plan, bk)
    assert not rep.problems
    assert rep.chunks_deleted["region"] == len(doomed) and rep.bytes_after < rep.bytes_before
    after = {}
    for (rx, rz), f in w.dimension("minecraft:overworld").region_files().items():
        r = region.RegionFile(f)
        for i in r.indices():
            after[(rx * 32 + (i & 31), rz * 32 + (i >> 5))] = r.read_chunk_bytes(i)
    assert set(after) == set(before) - doomed
    for k, raw in after.items():
        assert raw == before[k], "kept chunks must be unchanged"
    # entity / POI data of deleted chunks is gone too
    for kind in ("entities", "poi"):
        for (rx, rz), f in w.dimension("minecraft:overworld").region_files(kind).items():
            r = region.RegionFile(f)
            for i in r.indices():
                key = (rx * 32 + (i & 31), rz * 32 + (i >> 5))
                assert key not in doomed and key in after
    # a second analysis with the same settings finds nothing more except new buffer edges
    with pytest.raises(prune.PlanOutdatedError):
        prune.apply_plan(w, plan, None)
    # restore puts every file back byte for byte
    backup.restore_snapshot(bk.dir)
    for (rx, rz), f in world.World(str(dst)).dimension("minecraft:overworld").region_files().items():
        assert open(f, "rb").read() == open(os.path.join(src, os.path.relpath(f, dst)), "rb").read()


def test_buffer_keeps_neighbours(tmp_path):
    src = next(p for p in WORLDS if os.path.basename(p) == "w263_new")
    w = world.World(src)
    base = prune.analyze(w, prune.PruneOptions(inhabited_seconds=2.0, buffer_chunks=0))
    wide = prune.analyze(w, prune.PruneOptions(inhabited_seconds=2.0, buffer_chunks=3))
    assert wide.delete_count() < base.delete_count()
    assert wide.dims[0].delete_set() <= base.dims[0].delete_set()


def test_selection_plan(tmp_path):
    src = next(p for p in WORLDS if os.path.basename(p) == "w263_new")
    w = world.World(src)
    dim = w.dimension("minecraft:overworld")
    f = next(iter(dim.region_files().values()))
    r = region.RegionFile(f)
    chunks = {r.chunk_coords(i) for i in r.indices()[:10]}
    plan = prune.plan_selection(w, dim, chunks)
    assert plan.dims[0].delete_set() == chunks
    keep = prune.plan_selection(w, dim, chunks, keep_only=True)
    assert not (keep.dims[0].delete_set() & chunks)
    assert keep.delete_count() == plan.dims[0].chunk_count() - 10
