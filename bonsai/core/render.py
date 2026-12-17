"""Top-down map rendering of region files (pure numpy, safe to run in worker processes)."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import zlib
from dataclasses import dataclass, field

import numpy as np

from . import chunk as chunkmod
from . import legacy, nbt, region

KIND_CLEAR, KIND_WATER, KIND_SOLID = 0, 1, 2
WATERY = frozenset({"minecraft:water", "minecraft:bubble_column", "minecraft:seagrass",
                    "minecraft:tall_seagrass", "minecraft:kelp", "minecraft:kelp_plant"})
NO_BLOCK = -32768


def data_dir() -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "bonsai", "data")
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")


_KEYWORD_COLORS = [
    ("leaves", (60, 110, 40)), ("log", (110, 85, 50)), ("wood", (110, 85, 50)), ("planks", (160, 130, 80)),
    ("stone", (125, 125, 125)), ("deepslate", (80, 80, 85)), ("dirt", (130, 95, 65)), ("sand", (215, 200, 150)),
    ("grass", (100, 150, 60)), ("water", (60, 100, 200)), ("lava", (210, 100, 20)), ("ice", (150, 180, 240)),
    ("snow", (240, 245, 245)), ("ore", (120, 120, 120)), ("brick", (150, 90, 70)), ("glass", (200, 220, 230)),
    ("wool", (220, 220, 220)), ("concrete", (180, 180, 180)), ("terracotta", (160, 100, 75)),
    ("netherrack", (100, 40, 40)), ("basalt", (75, 75, 80)), ("moss", (90, 110, 45)), ("clay", (160, 165, 175)),
]


def fallback_color(block_id: str) -> tuple[int, int, int, int, int]:
    name = block_id.split(":", 1)[-1]
    for kw, rgb in _KEYWORD_COLORS:
        if kw in name:
            return (*rgb, 255, 0)
    h = hashlib.md5(block_id.encode()).digest()
    return (90 + h[0] % 120, 90 + h[1] % 120, 90 + h[2] % 120, 255, 0)


class ColorTable:
    """Block and biome colours generated from the game's own textures (see tools/gen_assets.py)."""

    def __init__(self, path: str | None = None):
        path = path or os.path.join(data_dir(), "assets.json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        self.blocks: dict[str, tuple] = {k: tuple(v) for k, v in data.get("blocks", {}).items()}
        self.biomes: dict[str, tuple] = {k: tuple(v) for k, v in data.get("biomes", {}).items()}
        self.items: list[str] = list(data.get("items", []))
        self.version: str = data.get("version", "")
        self._extra: dict[str, tuple] = {}

    def block(self, block_id: str) -> tuple[int, int, int, int, int]:
        c = self.blocks.get(block_id)
        if c is None:
            c = self._extra.get(block_id)
            if c is None:
                c = self._extra[block_id] = fallback_color(block_id)
        return c

    def biome(self, biome_id: str) -> tuple[int, int, int]:
        return self.biomes.get(biome_id) or (0x91BD59, 0x77AB2F, 0x3F76E4)

    def block_ids(self) -> list[str]:
        return sorted(self.blocks)

    def biome_ids(self) -> list[str]:
        return sorted(self.biomes)


_TABLE: ColorTable | None = None


def color_table() -> ColorTable:
    global _TABLE
    if _TABLE is None:
        _TABLE = ColorTable()
    return _TABLE


def _rgb(c: int) -> tuple[int, int, int]:
    return (c >> 16) & 255, (c >> 8) & 255, c & 255


@dataclass
class _PalInfo:
    kind: np.ndarray        # per palette index
    rgb: np.ndarray         # (n, 3) float32 base colours
    tint: np.ndarray        # per palette index tint type


def _palette_info(ids: list[str], table: ColorTable, cache: dict) -> _PalInfo:
    key = tuple(ids)
    info = cache.get(key)
    if info is not None:
        return info
    n = len(ids)
    kind = np.zeros(n, dtype=np.int8)
    rgb = np.zeros((n, 3), dtype=np.float32)
    tint = np.zeros(n, dtype=np.int8)
    for i, bid in enumerate(ids):
        r, g, b, a, t = table.block(bid)
        rgb[i] = (r, g, b)
        tint[i] = t
        if bid in chunkmod.AIR_IDS or a < 40:
            kind[i] = KIND_CLEAR
        elif bid in WATERY:
            kind[i] = KIND_WATER
        else:
            kind[i] = KIND_SOLID
    info = _PalInfo(kind, rgb, tint)
    cache[key] = info
    return info


def render_chunk(chunk, table: ColorTable, y_limit: int | None = None,
                 cache: dict | None = None) -> tuple[np.ndarray, np.ndarray] | None:
    """Return (rgb uint8 16x16x3, top-block height int16 16x16) or None if the chunk has no blocks."""
    cache = cache if cache is not None else {}
    sections = legacy.block_sections(chunk)
    if not sections:
        return None
    sections.sort(key=lambda s: s.y, reverse=True)

    surf_rgb = np.zeros((16, 16, 3), dtype=np.float32)
    height = np.full((16, 16), NO_BLOCK, dtype=np.int32)
    unresolved = np.ones((16, 16), dtype=bool)
    water_pending = np.zeros((16, 16), dtype=bool)
    water_top = np.zeros((16, 16), dtype=np.int32)
    water_rgb = np.zeros((16, 16, 3), dtype=np.float32)
    floor_rgb = np.zeros((16, 16, 3), dtype=np.float32)
    floor_found = np.zeros((16, 16), dtype=bool)
    ys = np.arange(16, dtype=np.int32)[:, None, None]

    for sec in sections:
        base_y = sec.y * 16
        if y_limit is not None and base_y > y_limit:
            continue
        if not unresolved.any() and not water_pending.any():
            break
        info = _palette_info(sec.palette, table, cache)
        if len(sec.palette) == 1 and info.kind[0] == KIND_CLEAR:
            continue
        idx3 = sec.indices().reshape(16, 16, 16)
        kinds = info.kind[idx3]
        if y_limit is not None and base_y + 15 > y_limit:
            kinds = np.where(ys + base_y <= y_limit, kinds, KIND_CLEAR)

        biome_tints = None

        def tint_for(local_y, zz, xx):
            nonlocal biome_tints
            if biome_tints is None:
                b = sec.biome_ids()
                if b is None:
                    biome_tints = (None, None)
                else:
                    bpal, bidx = b
                    cols = np.array([[_rgb(c) for c in table.biome(e)] for e in bpal], dtype=np.float32)
                    biome_tints = (cols, bidx)
            cols, bidx = biome_tints
            if cols is None:
                return np.array([_rgb(c) for c in (0x91BD59, 0x77AB2F, 0x3F76E4)], dtype=np.float32)[None].repeat(
                    len(zz), 0)
            if len(bidx) == 4096:  # 26.4+: one biome per block
                cell = local_y * 256 + zz * 16 + xx
            else:
                cell = (local_y >> 2) * 16 + (zz >> 2) * 4 + (xx >> 2)
            return cols[bidx[cell]]  # (n, 3 tints, 3 rgb)

        def colour(local_y, zz, xx):
            pidx = idx3[local_y, zz, xx]
            rgb = info.rgb[pidx].copy()
            t = info.tint[pidx]
            if (t > 0).any():
                tints = tint_for(local_y, zz, xx)
                sel = t > 0
                tt = tints[np.arange(len(pidx)), np.clip(t - 1, 0, 2)]
                rgb[sel] = rgb[sel] * tt[sel] / 255.0
            return rgb

        # Phase 1: surface of unresolved columns.
        if unresolved.any():
            nonclear = kinds != KIND_CLEAR
            any_col = nonclear.any(axis=0) & unresolved
            if any_col.any():
                top = 15 - np.argmax(nonclear[::-1], axis=0)
                zz, xx = np.nonzero(any_col)
                ly = top[zz, xx]
                rgb = colour(ly, zz, xx)
                surf_rgb[zz, xx] = rgb
                height[zz, xx] = base_y + ly
                unresolved[zz, xx] = False
                is_water = kinds[ly, zz, xx] == KIND_WATER
                if is_water.any():
                    wz, wx = zz[is_water], xx[is_water]
                    water_pending[wz, wx] = True
                    water_top[wz, wx] = base_y + ly[is_water]
                    water_rgb[wz, wx] = rgb[is_water]
        # Phase 2: sea floor under water columns (within 48 blocks).
        if water_pending.any():
            solid = kinds == KIND_SOLID
            below = (ys + base_y) < water_top[None, :, :]
            cand = solid & below & water_pending[None, :, :]
            any_col = cand.any(axis=0)
            if any_col.any():
                top = 15 - np.argmax(cand[::-1], axis=0)
                zz, xx = np.nonzero(any_col)
                ly = top[zz, xx]
                floor_rgb[zz, xx] = colour(ly, zz, xx)
                floor_found[zz, xx] = True
                water_pending[zz, xx] = False
                depth = water_top[zz, xx] - (base_y + ly)
                _blend_water(surf_rgb, zz, xx, water_rgb, floor_rgb, depth)
            too_deep = water_pending & (water_top - base_y > 48)
            water_pending &= ~too_deep

    # Water columns whose floor was never found keep the plain water colour (darkened).
    lost = water_pending
    if lost.any():
        surf_rgb[lost] = water_rgb[lost] * 0.75
    if not (~unresolved).any():
        return None
    out = np.clip(surf_rgb, 0, 255).astype(np.uint8)
    height[unresolved] = NO_BLOCK
    return out, height.astype(np.int16)


def _blend_water(surf_rgb, zz, xx, water_rgb, floor_rgb, depth):
    alpha = np.clip(0.45 + depth.astype(np.float32) * 0.035, 0.45, 0.9)[:, None]
    surf_rgb[zz, xx] = water_rgb[zz, xx] * alpha + floor_rgb[zz, xx] * (1.0 - alpha)


@dataclass
class RegionRender:
    rx: int
    rz: int
    rgb: np.ndarray | None = None          # (512, 512, 3) uint8, None when not rendered
    height: np.ndarray | None = None       # (512, 512) int16
    present: np.ndarray = field(default_factory=lambda: np.zeros((32, 32), dtype=bool))
    inhabited: np.ndarray = field(default_factory=lambda: np.zeros((32, 32), dtype=np.int64))
    last_update: np.ndarray = field(default_factory=lambda: np.zeros((32, 32), dtype=np.int64))
    status: np.ndarray = field(default_factory=lambda: np.full((32, 32), -1, dtype=np.int8))
    data_version: np.ndarray = field(default_factory=lambda: np.zeros((32, 32), dtype=np.int32))
    error: np.ndarray = field(default_factory=lambda: np.zeros((32, 32), dtype=bool))
    errors: list = field(default_factory=list)
    mtime: float = 0.0
    size: int = 0


def summarize_region(path: str) -> RegionRender:
    """Chunk metadata only (fast): used for heat maps and pruning."""
    reg = region.RegionFile(path)
    out = RegionRender(reg.rx, reg.rz)
    st = os.stat(path)
    out.mtime, out.size = st.st_mtime, st.st_size
    for i in reg.indices():
        z, x = divmod(i, 32)
        out.present[z, x] = True
        try:
            raw = reg.read_chunk_bytes(i)
            s = chunkmod.summarize_chunk(raw)
        except (region.ChunkError, nbt.NBTError, zlib.error, ValueError) as exc:
            out.error[z, x] = True
            out.errors.append((i, str(exc)))
            continue
        out.inhabited[z, x] = s.get("InhabitedTime", 0)
        out.last_update[z, x] = s.get("LastUpdate", 0)
        out.status[z, x] = chunkmod.status_code(s.get("Status"))
        out.data_version[z, x] = s.get("DataVersion", 0)
    return out


# Chunk data the map never looks at; skipping it is most of the render time saved.
RENDER_SKIP = frozenset({
    "entities", "Entities", "block_entities", "TileEntities", "Heightmaps", "structures", "Structures",
    "PostProcessing", "Lights", "LiquidsToBeTicked", "ToBeTicked", "block_ticks", "fluid_ticks", "TileTicks",
    "LiquidTicks", "CarvingMasks", "BlockLight", "SkyLight", "blending_data", "UpgradeData",
    "below_zero_retrogen", "Properties", "properties",  # renderer colours by block name only
})


def render_region(path: str, y_limit: int | None = None, shade: bool = True) -> RegionRender:
    """Full terrain render of one region file plus its chunk metadata."""
    table = color_table()
    reg = region.RegionFile(path)
    out = RegionRender(reg.rx, reg.rz)
    st = os.stat(path)
    out.mtime, out.size = st.st_mtime, st.st_size
    rgb = np.zeros((512, 512, 3), dtype=np.uint8)
    height = np.full((512, 512), NO_BLOCK, dtype=np.int16)
    cache: dict = {}
    for i in reg.indices():
        z, x = divmod(i, 32)
        out.present[z, x] = True
        try:
            c = reg.read_chunk(i, RENDER_SKIP)
        except (region.ChunkError, nbt.NBTError) as exc:
            out.error[z, x] = True
            out.errors.append((i, str(exc)))
            continue
        meta = c.get("Level") if "Level" in c and c["Level"].tag_id == nbt.TAG_COMPOUND else c
        out.inhabited[z, x] = int(meta.get("InhabitedTime", 0))
        out.last_update[z, x] = int(meta.get("LastUpdate", 0))
        out.status[z, x] = chunkmod.status_code(chunkmod.chunk_status(meta))
        out.data_version[z, x] = int(c.get("DataVersion", 0))
        try:
            res = render_chunk(c, table, y_limit, cache)
        except Exception as exc:  # a single odd chunk must never stop the map
            out.errors.append((i, f"render failed: {exc}"))
            res = None
        if res is not None:
            rgb[z * 16:(z + 1) * 16, x * 16:(x + 1) * 16] = res[0]
            height[z * 16:(z + 1) * 16, x * 16:(x + 1) * 16] = res[1]
    if shade:
        rgb = shade_relief(rgb, height)
    out.rgb, out.height = rgb, height
    return out


def shade_relief(rgb: np.ndarray, height: np.ndarray) -> np.ndarray:
    """Minecraft-map style shading: brighter where the ground rises towards the south-east."""
    h = height.astype(np.int32)
    valid = h != NO_BLOCK
    north = np.vstack([h[:1], h[:-1]])
    west = np.hstack([h[:, :1], h[:, :-1]])
    north = np.where(north == NO_BLOCK, h, north)
    west = np.where(west == NO_BLOCK, h, west)
    d = (h - north) + (h - west)
    factor = np.clip(1.0 + d * 0.06, 0.72, 1.22)
    factor = np.where(valid, factor, 1.0)[:, :, None]
    return np.clip(rgb.astype(np.float32) * factor, 0, 255).astype(np.uint8)
