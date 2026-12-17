"""26.4 chunk format (per-block biomes, lowercase status) and the supported-version gate."""
import numpy as np

from bonsai.core import chunk, legacy, nbt, render, world
from bonsai.core.nbt import Compound, Int, List, Long, String


def chunk_264(biome_idx, biome_pal, status="minecraft:full"):
    sec = Compound({
        "Y": nbt.Byte(4),
        "block_states": Compound({"palette": List([String("minecraft:grass_block")])}),
        "biomes": Compound({"palette": List([String(b) for b in biome_pal]),
                            "data": chunk.pack_indices(biome_idx, chunk.biome_bits(len(biome_pal)))}),
    })
    return Compound({"DataVersion": Int(5141), "status": String(status), "InhabitedTime": Long(40),
                     "xPos": Int(0), "zPos": Int(0), "sections": List([sec])})


def test_per_block_biomes_read_render_and_repack():
    pal = ["minecraft:plains", "minecraft:swamp", "minecraft:ice_caves"]
    idx = (np.arange(4096) % 3).astype(np.int32)
    c = chunk_264(idx, pal)
    sec = c["sections"][0]
    got_pal, got = chunk.section_biome_indices(sec)
    assert len(got) == 4096 and np.array_equal(got, idx)
    assert len(sec["biomes"]["data"]) == 128          # 2 bits per block, like the real game writes
    old = sec["biomes"]["data"].values.copy()
    chunk.set_section_container(sec, "biomes", got_pal, got, biome=True)
    assert np.array_equal(sec["biomes"]["data"].values, old)
    rgb, height = render.render_chunk(c, render.color_table())
    assert (height == 4 * 16 + 15).all()              # top of the section everywhere
    # neighbouring blocks in one 4x4x4 cell can now have different biomes (and tints)
    assert legacy.block_sections(c)[0].biome_ids()[1].shape == (4096,)


def test_old_64_cell_biomes_still_read():
    sec = Compound({"biomes": Compound({"palette": List([String("a"), String("b")]),
                                        "data": chunk.pack_indices(np.arange(64) % 2, 1)})})
    _pal, idx = chunk.section_biome_indices(sec)
    assert len(idx) == 64


def test_lowercase_status_is_read_everywhere():
    c = chunk_264(np.zeros(4096, np.int32), ["minecraft:plains", "minecraft:swamp"], "minecraft:terrain")
    raw = nbt.write_named_tag(c)
    assert chunk.summarize_chunk(raw)["Status"] == "minecraft:terrain"
    assert chunk.chunk_status(c) == "minecraft:terrain"
    assert chunk.status_code("minecraft:noise_biomes") >= 0 and chunk.status_code("minecraft:terrain") >= 0


def test_version_gate():
    assert world.version_problem(world.MAX_DATA_VERSION) is None
    assert world.version_problem(5141) is None
    assert "newer" in world.version_problem(5142)
    assert "1.2.1" in world.version_problem(0, 19132)           # McRegion (pre-Anvil) world
    assert world.version_problem(0, 19133) is None               # 1.2.1 Anvil world without DataVersion
    assert world.world_problem(Compound({"DataVersion": Int(9999)}))


def test_file_gate(tmp_path):
    p = tmp_path / "future.dat"
    nbt.NBTFile(Compound({"DataVersion": Int(6000)})).save(str(p))
    assert world.file_problem(str(p))
    nbt.NBTFile(Compound({"DataVersion": Int(5141)})).save(str(p))
    assert world.file_problem(str(p)) is None
