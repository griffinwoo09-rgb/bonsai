"""Edit tools, player data and settings against copies of real worlds."""
import os
import shutil

import numpy as np
import pytest

from bonsai.core import backup, chunk, edits, nbt, players, region, settings, world

ROOT = os.environ.get("BONSAI_TEST_WORLDS", "")
pytestmark = pytest.mark.skipif(not (ROOT and os.path.isdir(ROOT)), reason="BONSAI_TEST_WORLDS not set")


@pytest.fixture(params=["w263_new", "w262_desert"])
def wcopy(request, tmp_path):
    dst = tmp_path / request.param
    shutil.copytree(os.path.join(ROOT, request.param), dst)
    return world.World(str(dst))


def full_chunks(dim, limit=40):
    out = []
    for (rx, rz), f in sorted(dim.region_files().items()):
        r = region.RegionFile(f)
        for i in r.indices():
            c = r.read_chunk(i)
            if str(c.get("Status")) == "minecraft:full":
                out.append(r.chunk_coords(i))
                if len(out) >= limit:
                    return out
    return out


def read(dim, cx, cz, kind="region"):
    f = dim.region_files(kind)[(cx >> 5, cz >> 5)]
    return region.RegionFile(f).read_chunk(edits.chunk_index(cx, cz))


def test_replace_blocks_keeps_format_and_counts(wcopy, tmp_path):
    dim = wcopy.dimension("minecraft:overworld")
    sel = full_chunks(dim)
    stats_before, _ = edits.block_statistics(dim, sel)
    n_stone = stats_before["minecraft:stone"]
    assert n_stone > 0
    fmt_before = chunk.chunk_blockstate_format(read(dim, *sel[0]))
    bk = backup.BackupSession(wcopy.path, "replace", root=str(tmp_path / "bk"))
    rep = edits.replace_blocks(wcopy, dim, "stone", "minecraft:oak_log[axis=x]", sel, backup=bk)
    assert rep.items == n_stone and not rep.problems
    stats_after, _ = edits.block_statistics(dim, sel)
    assert stats_after["minecraft:stone"] == 0
    assert stats_after["minecraft:oak_log"] == stats_before["minecraft:oak_log"] + n_stone
    total_before = sum(stats_before.values())
    assert sum(stats_after.values()) == total_before
    c = read(dim, *sel[0])
    assert chunk.chunk_blockstate_format(c) == fmt_before
    assert "Heightmaps" not in c and "isLightOn" not in c
    # every section is valid by Minecraft's rules: bit width and data length match the palette
    for sec in c["sections"]:
        bs = sec["block_states"]
        n = len(bs["palette"])
        bits = chunk.block_bits(n)
        if bits:
            assert len(bs["data"]) == chunk.packed_length(4096, bits)
            assert chunk.unpack_indices(bs["data"], bits, 4096).max() < n
        else:
            assert "data" not in bs
        ids = [chunk.entry_id(e) for e in bs["palette"]]
        assert len(ids) == len(set(map(str, (chunk.state_text(e) for e in bs["palette"])))), "no duplicate states"
    backup.restore_snapshot(bk.dir)
    stats_restored, _ = edits.block_statistics(dim, sel)
    assert stats_restored == stats_before


def test_set_and_replace_biome(wcopy):
    dim = wcopy.dimension("minecraft:overworld")
    sel = full_chunks(dim, 10)
    edits.set_biome(wcopy, dim, sel[:5], "minecraft:mushroom_fields")
    for cx, cz in sel[:5]:
        for sec in read(dim, cx, cz)["sections"]:
            assert [str(x) for x in sec["biomes"]["palette"]] == ["minecraft:mushroom_fields"]
            assert "data" not in sec["biomes"]
    edits.replace_biome(wcopy, dim, "minecraft:mushroom_fields", "minecraft:plains", sel)
    for cx, cz in sel[:5]:
        for sec in read(dim, cx, cz)["sections"]:
            assert [str(x) for x in sec["biomes"]["palette"]] == ["minecraft:plains"]


def test_remove_entities(wcopy):
    dim = wcopy.dimension("minecraft:overworld")
    counts = edits.count_entities(dim)
    if not counts:
        pytest.skip("no entities")
    target, n = counts.most_common(1)[0]
    rep = edits.remove_entities(wcopy, dim, [target], keep_named=False, keep_tamed=False)
    assert rep.items == n
    after = edits.count_entities(dim)
    assert after[target] == 0
    for k, v in counts.items():
        if k != target:
            assert after[k] == v


def test_players(wcopy):
    refs = wcopy.players()
    assert refs
    p = players.PlayerData(wcopy, refs[0])
    p.game_mode = 1
    p.position = (10.5, 80, -3.5)
    p.set_slot("inv", 4, players.make_item("minecraft:diamond", 12))
    p.set_slot("equip", "head", players.make_item("minecraft:diamond_helmet", 1))
    p.set_slot("ender", 0, players.make_item("minecraft:apple", 3))
    p.save(None)
    q = players.PlayerData(wcopy, world.World(wcopy.path).players()[0])
    assert q.game_mode == 1 and q.position == (10.5, 80.0, -3.5)
    assert players.item_id(q.get_slot("inv", 4)) == "minecraft:diamond" and players.item_count(q.get_slot("inv", 4)) == 12
    assert players.item_id(q.get_slot("equip", "head")) == "minecraft:diamond_helmet"
    assert "Slot" not in q.tag["equipment"]["head"]
    assert players.item_count(q.get_slot("ender", 0)) == 3
    assert os.path.exists(q.path + "_old")
    q.set_slot("inv", 4, None)
    assert q.get_slot("inv", 4) is None


def test_settings_roundtrip(wcopy):
    s = settings.WorldSettings(wcopy)
    rules = s.game_rules()
    assert rules
    name, kind, val = next(r for r in rules if r[1] == "bool")
    s.set_game_rule(name, not val)
    s.difficulty = 3
    s.hardcore = False
    s.level_name = "Renamed é"
    s.set_weather("raining", 1)
    s.set_spawn(1, 70, 2)
    seed = s.seed
    saved = s.save(None)
    assert saved
    t = settings.WorldSettings(world.World(wcopy.path))
    assert dict((n, v) for n, _k, v in t.game_rules())[name] == (not val)
    assert t.difficulty == 3 and t.level_name == "Renamed é" and t.weather("raining") == 1
    assert t.spawn[:3] == (1, 70, 2) and t.seed == seed
    if wcopy.is_modern:
        assert "difficulty_settings" in t.data and str(t.data["difficulty_settings"]["difficulty"]) == "hard"


def test_remove_empty_region_files(tmp_path):
    w = tmp_path / "w"
    shutil.copytree(os.path.join(ROOT, "w263_new"), w)
    wo = world.World(str(w))
    dim = wo.dimension("minecraft:overworld")
    empty = os.path.join(dim.dir("region"), "r.40.40.mca")
    with open(empty, "wb") as fh:
        fh.write(bytes(8192))
    assert edits.remove_empty_region_files(wo, dim) == 1 and not os.path.exists(empty)
