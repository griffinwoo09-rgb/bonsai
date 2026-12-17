"""Old chunk formats (1.13-1.17 and pre-1.13) and launcher / installation discovery."""
import json
import os

import numpy as np

from bonsai.core import edits, legacy, launchers, nbt, region, render, world
from bonsai.core.nbt import Byte, ByteArray, Compound, Int, IntArray, List, Long, LongArray, String


def pack_spanning_reference(values, bits):
    """Straightforward big-integer packer (the pre-20w17a layout)."""
    total = 0
    for i, v in enumerate(values):
        total |= int(v) << (i * bits)
    n = (len(values) * bits + 63) // 64
    out = []
    for w in range(n):
        u = (total >> (64 * w)) & ((1 << 64) - 1)
        out.append(u - (1 << 64) if u >= 1 << 63 else u)
    return out


def test_unpack_spanning_matches_reference():
    rng = np.random.default_rng(5)
    for bits in (4, 5, 6, 7, 9, 13):
        vals = rng.integers(0, 1 << bits, 4096)
        packed = pack_spanning_reference(vals.tolist(), bits)
        assert np.array_equal(legacy.unpack_spanning(LongArray(packed), bits, 4096), vals)


def flattened_chunk(data_version, spanning):
    pal = List([Compound({"Name": String("minecraft:air")}), Compound({"Name": String("minecraft:stone")}),
                Compound({"Name": String("minecraft:grass_block"), "Properties": Compound({"snowy": String("false")})}),
                Compound({"Name": String("minecraft:water")}), Compound({"Name": String("minecraft:sand")})])
    idx = np.zeros(4096, dtype=np.int64)
    idx[: 256 * 4] = 1          # y 0-3 stone
    idx[256 * 4: 256 * 5] = 2   # y 4 grass
    idx[256 * 5] = 4            # one sand block at y 5, x 0 z 0
    bits = 4
    if spanning:
        states = pack_spanning_reference(idx.tolist(), bits)
    else:
        from bonsai.core import chunk
        states = chunk.pack_indices(idx, bits).tolist()
    sec = Compound({"Y": Byte(0), "Palette": pal, "BlockStates": LongArray(states)})
    level = Compound({"xPos": Int(0), "zPos": Int(0), "Status": String("full"), "InhabitedTime": Long(1234),
                      "LastUpdate": Long(5), "Sections": List([sec]), "Biomes": IntArray([1] * 1024)})
    return Compound({"DataVersion": Int(data_version), "Level": level}), idx


def test_flattened_formats_render_and_count():
    table = render.color_table()
    for dv, spanning in ((2230, True), (2586, False)):   # 1.15 and 1.16.5
        c, idx = flattened_chunk(dv, spanning)
        secs = legacy.block_sections(c)
        assert len(secs) == 1 and np.array_equal(secs[0].indices(), idx)
        rgb, height = render.render_chunk(c, table)
        assert height[0, 0] == 5 and height[0, 1] == 4      # sand on top at x0z0, grass elsewhere
        assert legacy.chunk_format(c) == "flattened"


def test_numeric_format():
    blocks = np.zeros(4096, dtype=np.int8)
    blocks[:256] = 1      # stone
    blocks[256:512] = 2   # grass
    data = np.zeros(2048, dtype=np.int8)
    blocks[512] = 35      # wool, colour 14 (red) at index 512 (even -> low nibble)
    data[256] = 14
    sec = Compound({"Y": Byte(0), "Blocks": ByteArray(blocks), "Data": ByteArray(data)})
    c = Compound({"DataVersion": Int(1343), "Level": Compound({"Sections": List([sec])})})
    secs = legacy.block_sections(c)
    ids = [secs[0].palette[i] for i in secs[0].indices()[[0, 256, 512, 600]]]
    assert ids == ["minecraft:stone", "minecraft:grass_block", "minecraft:red_wool", "minecraft:air"]
    _rgb, height = render.render_chunk(c, render.color_table())
    assert height[0, 0] == 2 and height[0, 1] == 1


def test_old_chunks_counted_and_reported(tmp_path):
    w = tmp_path / "w"
    (w / "region").mkdir(parents=True)
    c, _ = flattened_chunk(2586, False)
    ents = List([Compound({"id": String("minecraft:item")}), Compound({"id": String("minecraft:cow")})])
    c["Level"]["Entities"] = ents
    region.write_region(str(w / "region" / "r.0.0.mca"), {0: c})
    (w / "level.dat").write_bytes(nbt.NBTFile(Compound({"Data": Compound({"DataVersion": Int(2586)})})).to_bytes())
    wo = world.World(str(w))
    dim = wo.dimension("minecraft:overworld")
    counts, scanned = edits.block_statistics(dim)
    assert scanned == 1 and counts["minecraft:stone"] == 1024 and counts["minecraft:sand"] == 1
    assert edits.count_entities(dim)["minecraft:item"] == 1
    rep = edits.remove_entities(wo, dim, ["minecraft:item"])
    assert rep.items == 1 and edits.count_entities(dim) == {"minecraft:cow": 1}
    rep = edits.replace_blocks(wo, dim, "minecraft:stone", "minecraft:dirt")
    assert rep.items == 0 and rep.problems and "pre-1.18" in rep.problems[0]


# ---------------------------------------------------------------- launchers

def make_world_dir(saves, name, version, last_played):
    d = saves / name
    d.mkdir(parents=True)
    data = Compound({"LevelName": String(name), "Version": Compound({"Name": String(version)}),
                     "DataVersion": Int(5023), "LastPlayed": Long(last_played), "GameType": Int(1)})
    (d / "level.dat").write_bytes(nbt.NBTFile(Compound({"Data": data})).to_bytes())
    return d


def test_find_installations(tmp_path, monkeypatch):
    appdata = tmp_path / "AppData" / "Roaming"
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    # Prism instance on 26.3
    inst = appdata / "PrismLauncher" / "instances" / "My Pack"
    make_world_dir(inst / "minecraft" / "saves", "Pack World", "26.3", 3000)
    (inst / "mmc-pack.json").write_text(json.dumps({"components": [{"uid": "net.minecraft", "version": "26.3"}]}))
    (inst / "instance.cfg").write_text("name=My Pack\n")
    # official launcher: shared .minecraft with two versions, plus a profile with its own game dir
    mc = appdata / ".minecraft"
    make_world_dir(mc / "saves", "Old", "1.21.4", 1000)
    make_world_dir(mc / "saves", "Newer", "26.2", 2000)
    custom = tmp_path / "games" / "survival"
    make_world_dir(custom / "saves", "Profile World", "26.1", 4000)
    (mc / "launcher_profiles.json").write_text(json.dumps({"profiles": {"a": {"name": "Survival",
                                                                             "gameDir": str(custom)}}}))
    found = launchers.find_installations()
    labels = [(i.launcher, i.version, [w.name for w in i.worlds]) for i in found]
    assert labels[0] == ("Minecraft Launcher (Survival)", "26.1", ["Profile World"])   # most recently played first
    assert ("Prism", "26.3", ["Pack World"]) in labels
    assert ("Minecraft Launcher", "26.2", ["Newer"]) in labels
    assert ("Minecraft Launcher", "1.21.4", ["Old"]) in labels
    # a folder the user adds by hand
    extra = tmp_path / "server"
    make_world_dir(extra, "world", "26.3", 10)
    assert launchers.resolve_saves(str(extra)) == str(extra)
    found2 = launchers.find_installations([str(extra)])
    assert any(i.custom and i.saves == str(extra) for i in found2)
