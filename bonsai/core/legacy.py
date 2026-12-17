"""Block sections of every Anvil chunk generation, behind one interface.

* 1.18+      : root ``sections`` with ``block_states`` / ``biomes`` palettes
* 1.13-1.17  : ``Level.Sections`` with ``Palette`` + ``BlockStates`` (values span
               long boundaries before data version 2529 / 20w17a)
* before 1.13: ``Level.Sections`` with numeric ``Blocks`` / ``Add`` / ``Data`` arrays
"""
from __future__ import annotations

import numpy as np

from . import chunk as chunkmod
from . import nbt

SPANNING_BEFORE = 2529   # 20w17a stopped packing values across long boundaries
FLATTENING = 1451        # 17w47a introduced named block states

COLORS16 = ["white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray", "cyan",
            "purple", "blue", "brown", "green", "red", "black"]
WOODS = ["oak", "spruce", "birch", "jungle"]

LEGACY_IDS = {
    0: "air", 1: "stone", 2: "grass_block", 3: "dirt", 4: "cobblestone", 5: "oak_planks", 6: "oak_sapling",
    7: "bedrock", 8: "water", 9: "water", 10: "lava", 11: "lava", 12: "sand", 13: "gravel", 14: "gold_ore",
    15: "iron_ore", 16: "coal_ore", 17: "oak_log", 18: "oak_leaves", 19: "sponge", 20: "glass", 21: "lapis_ore",
    22: "lapis_block", 23: "dispenser", 24: "sandstone", 25: "note_block", 26: "red_bed", 27: "powered_rail",
    28: "detector_rail", 29: "sticky_piston", 30: "cobweb", 31: "short_grass", 32: "dead_bush", 33: "piston",
    34: "piston_head", 35: "white_wool", 37: "dandelion", 38: "poppy", 39: "brown_mushroom", 40: "red_mushroom",
    41: "gold_block", 42: "iron_block", 43: "smooth_stone", 44: "stone_slab", 45: "bricks", 46: "tnt",
    47: "bookshelf", 48: "mossy_cobblestone", 49: "obsidian", 50: "torch", 51: "fire", 52: "spawner",
    53: "oak_stairs", 54: "chest", 55: "redstone_wire", 56: "diamond_ore", 57: "diamond_block",
    58: "crafting_table", 59: "wheat", 60: "farmland", 61: "furnace", 62: "furnace", 63: "oak_sign",
    64: "oak_door", 65: "ladder", 66: "rail", 67: "cobblestone_stairs", 68: "oak_wall_sign", 69: "lever",
    70: "stone_pressure_plate", 71: "iron_door", 72: "oak_pressure_plate", 73: "redstone_ore", 74: "redstone_ore",
    75: "redstone_torch", 76: "redstone_torch", 77: "stone_button", 78: "snow", 79: "ice", 80: "snow_block",
    81: "cactus", 82: "clay", 83: "sugar_cane", 84: "jukebox", 85: "oak_fence", 86: "carved_pumpkin",
    87: "netherrack", 88: "soul_sand", 89: "glowstone", 90: "nether_portal", 91: "jack_o_lantern", 92: "cake",
    93: "repeater", 94: "repeater", 95: "white_stained_glass", 96: "oak_trapdoor", 97: "infested_stone",
    98: "stone_bricks", 99: "brown_mushroom_block", 100: "red_mushroom_block", 101: "iron_bars", 102: "glass_pane",
    103: "melon", 104: "pumpkin_stem", 105: "melon_stem", 106: "vine", 107: "oak_fence_gate", 108: "brick_stairs",
    109: "stone_brick_stairs", 110: "mycelium", 111: "lily_pad", 112: "nether_bricks", 113: "nether_brick_fence",
    114: "nether_brick_stairs", 115: "nether_wart", 116: "enchanting_table", 117: "brewing_stand", 118: "cauldron",
    119: "end_portal", 120: "end_portal_frame", 121: "end_stone", 122: "dragon_egg", 123: "redstone_lamp",
    124: "redstone_lamp", 125: "oak_planks", 126: "oak_slab", 127: "cocoa", 128: "sandstone_stairs",
    129: "emerald_ore", 130: "ender_chest", 131: "tripwire_hook", 132: "tripwire", 133: "emerald_block",
    134: "spruce_stairs", 135: "birch_stairs", 136: "jungle_stairs", 137: "command_block", 138: "beacon",
    139: "cobblestone_wall", 140: "flower_pot", 141: "carrots", 142: "potatoes", 143: "oak_button",
    144: "skeleton_skull", 145: "anvil", 146: "trapped_chest", 147: "light_weighted_pressure_plate",
    148: "heavy_weighted_pressure_plate", 149: "comparator", 150: "comparator", 151: "daylight_detector",
    152: "redstone_block", 153: "nether_quartz_ore", 154: "hopper", 155: "quartz_block", 156: "quartz_stairs",
    157: "activator_rail", 158: "dropper", 159: "white_terracotta", 160: "white_stained_glass_pane",
    161: "acacia_leaves", 162: "acacia_log", 163: "acacia_stairs", 164: "dark_oak_stairs", 165: "slime_block",
    166: "barrier", 167: "iron_trapdoor", 168: "prismarine", 169: "sea_lantern", 170: "hay_block",
    171: "white_carpet", 172: "terracotta", 173: "coal_block", 174: "packed_ice", 175: "sunflower",
    176: "white_banner", 177: "white_wall_banner", 178: "daylight_detector", 179: "red_sandstone",
    180: "red_sandstone_stairs", 181: "red_sandstone", 182: "red_sandstone_slab", 183: "spruce_fence_gate",
    184: "birch_fence_gate", 185: "jungle_fence_gate", 186: "dark_oak_fence_gate", 187: "acacia_fence_gate",
    188: "spruce_fence", 189: "birch_fence", 190: "jungle_fence", 191: "dark_oak_fence", 192: "acacia_fence",
    193: "spruce_door", 194: "birch_door", 195: "jungle_door", 196: "acacia_door", 197: "dark_oak_door",
    198: "end_rod", 199: "chorus_plant", 200: "chorus_flower", 201: "purpur_block", 202: "purpur_pillar",
    203: "purpur_stairs", 204: "purpur_slab", 205: "purpur_slab", 206: "end_stone_bricks", 207: "beetroots",
    208: "dirt_path", 209: "end_gateway", 210: "repeating_command_block", 211: "chain_command_block",
    212: "frosted_ice", 213: "magma_block", 214: "nether_wart_block", 215: "red_nether_bricks", 216: "bone_block",
    217: "structure_void", 218: "observer", 251: "white_concrete", 252: "white_concrete_powder",
    255: "structure_block",
}
for _i, _c in enumerate(COLORS16):
    LEGACY_IDS[219 + _i] = f"{_c}_shulker_box"
    LEGACY_IDS[235 + _i] = f"{_c}_glazed_terracotta"

_COLORED = {35: "wool", 95: "stained_glass", 159: "terracotta", 160: "stained_glass_pane", 171: "carpet",
            251: "concrete", 252: "concrete_powder"}


def legacy_name(block_id: int, data: int) -> str:
    """Modern block id for a pre-1.13 numeric block (good enough for colours and statistics)."""
    if block_id in _COLORED:
        return f"minecraft:{COLORS16[data & 15]}_{_COLORED[block_id]}"
    if block_id == 1:
        return "minecraft:" + ["stone", "granite", "polished_granite", "diorite", "polished_diorite", "andesite",
                               "polished_andesite"][min(data, 6)]
    if block_id == 3:
        return "minecraft:" + ["dirt", "coarse_dirt", "podzol"][min(data, 2)]
    if block_id == 12:
        return "minecraft:" + ("red_sand" if data == 1 else "sand")
    if block_id in (5, 125, 126):
        woods = WOODS + ["acacia", "dark_oak"]
        return f"minecraft:{woods[data & 7 if (data & 7) < 6 else 0]}_planks"
    if block_id in (17, 18):
        return f"minecraft:{WOODS[data & 3]}_{'log' if block_id == 17 else 'leaves'}"
    if block_id in (161, 162):
        return f"minecraft:{['acacia', 'dark_oak'][data & 1]}_{'leaves' if block_id == 161 else 'log'}"
    name = LEGACY_IDS.get(block_id)
    return f"minecraft:{name}" if name else f"legacy:{block_id}"


def unpack_spanning(longs, bits: int, count: int) -> np.ndarray:
    """Values packed back-to-back across long boundaries (before 20w17a)."""
    arr = (longs.values if isinstance(longs, nbt.LongArray) else np.asarray(longs, np.int64)).astype(np.int64)
    a = arr.view(np.uint64)
    if a.size * 64 < count * bits:
        raise ValueError("packed array too short")
    a = np.concatenate([a, np.zeros(1, np.uint64)])
    start = np.arange(count, dtype=np.int64) * bits
    word = start >> 6
    off = (start & 63).astype(np.uint64)
    lo = a[word] >> off
    spill = (off.astype(np.int64) + bits) > 64
    shift_hi = np.where(spill, np.uint64(64) - off, np.uint64(0))
    hi = np.where(spill, a[word + 1] << shift_hi, np.uint64(0))
    mask = np.uint64((1 << bits) - 1)
    return ((lo | hi) & mask).astype(np.int32)


class BlockSection:
    """One 16x16x16 section: ``palette`` (block ids), ``indices()`` (4096, y*256+z*16+x)
    and ``biome_ids()`` ((palette, 64 or 4096 indices) or None)."""
    __slots__ = ("y", "palette", "_get", "_idx", "_biomes")

    def __init__(self, y: int, palette: list[str], getter, biomes=None):
        self.y = y
        self.palette = palette
        self._get = getter
        self._idx = None
        self._biomes = biomes

    def indices(self) -> np.ndarray:
        if self._idx is None:
            self._idx = self._get()
        return self._idx

    def biome_ids(self):
        return self._biomes() if self._biomes else None


def chunk_format(chunk) -> str:
    if "sections" in chunk:
        return "modern"
    level = chunk.get("Level")
    if level is not None and level.tag_id == nbt.TAG_COMPOUND:
        secs = level.get("Sections")
        if secs is not None and secs.tag_id == nbt.TAG_LIST and len(secs):
            if any("Palette" in s for s in secs if s.tag_id == nbt.TAG_COMPOUND):
                return "flattened"
            if any("Blocks" in s for s in secs if s.tag_id == nbt.TAG_COMPOUND):
                return "numeric"
        return "flattened" if int(chunk.get("DataVersion", 0)) >= FLATTENING else "numeric"
    return "unknown"


def block_sections(chunk) -> list[BlockSection]:
    fmt = chunk_format(chunk)
    out: list[BlockSection] = []
    if fmt == "modern":
        for sec in chunk.get("sections", ()):
            if sec.tag_id != nbt.TAG_COMPOUND or "Y" not in sec:
                continue
            bs = sec.get("block_states")
            if bs is None or "palette" not in bs or not len(bs["palette"]):
                continue
            ids = [chunkmod.entry_id(e) for e in bs["palette"]]
            out.append(BlockSection(int(sec["Y"]), ids,
                                    lambda s=sec: chunkmod.section_block_indices(s)[1],
                                    lambda s=sec: _modern_biomes(s)))
        return out
    level = chunk.get("Level")
    if level is None:
        return out
    dv = int(chunk.get("DataVersion", 0))
    for sec in level.get("Sections", ()):
        if sec.tag_id != nbt.TAG_COMPOUND or "Y" not in sec:
            continue
        y = int(sec["Y"])
        if fmt == "flattened":
            pal = sec.get("Palette")
            states = sec.get("BlockStates")
            if pal is None or not len(pal):
                continue
            ids = [chunkmod.entry_id(e) for e in pal]

            def get(states=states, n=len(pal)):
                if states is None or not len(states) or n == 1:
                    return np.zeros(4096, np.int32)
                bits = max(4, chunkmod.ceil_log2(n))
                if dv < SPANNING_BEFORE:
                    idx = unpack_spanning(states, bits, 4096)
                else:
                    bits = chunkmod.bits_for_data(len(states), 4096, bits)
                    idx = chunkmod.unpack_indices(states, bits, 4096)
                return np.minimum(idx, n - 1)
            out.append(BlockSection(y, ids, get))
        else:
            blocks = sec.get("Blocks")
            if blocks is None or len(blocks) != 4096:
                continue
            raw = blocks.values.astype(np.int32) & 0xFF
            add = sec.get("Add")
            if add is not None and len(add) == 2048:
                nib = _nibbles(add.values)
                raw = raw | (nib << 8)
            data = sec.get("Data")
            dat = _nibbles(data.values) if data is not None and len(data) == 2048 else np.zeros(4096, np.int32)
            keys = raw * 16 + dat
            uniq, inv = np.unique(keys, return_inverse=True)
            ids = [legacy_name(int(k) >> 4, int(k) & 15) for k in uniq]
            out.append(BlockSection(y, ids, lambda inv=inv: inv.astype(np.int32)))
    return out


def _nibbles(b: np.ndarray) -> np.ndarray:
    u = b.astype(np.uint8)
    out = np.empty(4096, np.int32)
    out[0::2] = u & 0x0F
    out[1::2] = u >> 4
    return out


def _modern_biomes(sec):
    got = chunkmod.section_biome_indices(sec)
    if got is None:
        return None
    pal, idx = got
    return [str(e) for e in pal], idx
