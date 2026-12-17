"""Build-time generator for Bonsai's map colour tables and id lists.

Reads a Minecraft client jar and writes bonsai/data/assets.json with:
  blocks : {block_id: [r, g, b, a, tint]}   tint 0=none 1=grass 2=foliage 3=water
  biomes : {biome_id: [grass_rgb, foliage_rgb, water_rgb]}
  items  : sorted list of item ids
Only average colours and ids are stored - no textures are copied.

Usage:  python tools/gen_assets.py <minecraft-client.jar> [version-name]
"""
from __future__ import annotations

import json
import os
import re
import sys
import zipfile

from PySide6.QtGui import QImage

GRASS_TINTED = {"grass_block", "short_grass", "tall_grass", "fern", "large_fern", "sugar_cane",
                "potted_fern", "bush"}
FOLIAGE_TINTED = {"oak_leaves", "jungle_leaves", "acacia_leaves", "dark_oak_leaves", "mangrove_leaves",
                  "vine"}
WATER_TINTED = {"water", "bubble_column", "water_cauldron"}
FIXED_TINT = {"spruce_leaves": 0x619961, "birch_leaves": 0x80A755, "lily_pad": 0x208030,
              "melon_stem": 0xE0C71C, "pumpkin_stem": 0xE0C71C, "attached_melon_stem": 0xE0C71C,
              "attached_pumpkin_stem": 0xE0C71C, "redstone_wire": 0xB01010}
TEXTURE_PRIORITY = ("top", "up", "end", "all", "texture", "cross", "plant", "particle", "side", "front")
OVERRIDES = {  # blocks whose model gives a misleading top texture
    "water": "block/water_still", "lava": "block/lava_still", "bubble_column": "block/water_still",
    "fire": "block/fire_0", "soul_fire": "block/soul_fire_0", "nether_portal": "block/nether_portal",
    "end_portal": None, "end_gateway": None,
}
FIXED_COLORS = {"end_portal": (16, 16, 24, 255), "end_gateway": (16, 16, 24, 255),
                "barrier": (0, 0, 0, 0), "light": (0, 0, 0, 0), "structure_void": (0, 0, 0, 0),
                "air": (0, 0, 0, 0), "cave_air": (0, 0, 0, 0), "void_air": (0, 0, 0, 0),
                "moving_piston": (0, 0, 0, 0)}


def read_json(z: zipfile.ZipFile, name: str):
    try:
        return json.loads(z.read(name))
    except KeyError:
        return None


def strip_ns(ref: str) -> str:
    return ref.split(":", 1)[1] if ":" in ref else ref


def model_textures(z: zipfile.ZipFile, model_ref: str, depth: int = 0) -> dict[str, str]:
    if depth > 20:
        return {}
    model = read_json(z, f"assets/minecraft/models/{strip_ns(model_ref)}.json")
    if model is None:
        return {}
    textures = {}
    if "parent" in model:
        textures.update(model_textures(z, model["parent"], depth + 1))
    textures.update(model.get("textures", {}))
    return textures


def resolve(textures: dict[str, str], key: str) -> str | None:
    seen = set()
    val = textures.get(key)
    while isinstance(val, str) and val.startswith("#"):
        if val in seen:
            return None
        seen.add(val)
        val = textures.get(val[1:])
    return val


def first_model(state: dict) -> str | None:
    if "variants" in state:
        variants = state["variants"]
        v = variants.get("") or variants.get("normal") or next(iter(variants.values()), None)
        if isinstance(v, list):
            v = v[0]
        return v.get("model") if v else None
    if "multipart" in state:
        parts = state["multipart"]
        for part in parts:
            if "when" not in part:
                a = part["apply"]
                return (a[0] if isinstance(a, list) else a).get("model")
        a = parts[0]["apply"] if parts else None
        if a:
            return (a[0] if isinstance(a, list) else a).get("model")
    return None


def texture_color(z: zipfile.ZipFile, tex_ref: str) -> tuple[int, int, int, int] | None:
    try:
        data = z.read(f"assets/minecraft/textures/{strip_ns(tex_ref)}.png")
    except KeyError:
        return None
    img = QImage.fromData(data)
    if img.isNull():
        return None
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w = img.width()
    h = min(img.height(), w)  # animated textures: first frame only
    r = g = b = a_sum = 0
    count = 0
    for y in range(h):
        for x in range(w):
            c = img.pixelColor(x, y)
            a = c.alpha()
            count += 1
            if a == 0:
                continue
            r += c.red() * a
            g += c.green() * a
            b += c.blue() * a
            a_sum += a
    if a_sum == 0:
        return (0, 0, 0, 0)
    return (round(r / a_sum), round(g / a_sum), round(b / a_sum), round(a_sum / count))


def colormap(z: zipfile.ZipFile, name: str) -> QImage | None:
    try:
        img = QImage.fromData(z.read(f"assets/minecraft/textures/colormap/{name}.png"))
    except KeyError:
        return None
    return img.convertToFormat(QImage.Format.Format_RGB32)


def parse_color(v) -> int | None:
    if isinstance(v, int):
        return v & 0xFFFFFF
    if isinstance(v, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", v):
        return int(v.lstrip("#"), 16)
    if isinstance(v, list) and len(v) >= 3 and all(isinstance(x, (int, float)) for x in v[:3]):
        return (int(v[0] * 255) << 16) | (int(v[1] * 255) << 8) | int(v[2] * 255)
    return None


def find_key(obj, key):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key or k.endswith("/" + key) or k.endswith(":" + key):
                return v
            r = find_key(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_key(v, key)
            if r is not None:
                return r
    return None


def colormap_lookup(img: QImage | None, temp: float, down: float, fallback: int) -> int:
    if img is None:
        return fallback
    t = min(max(temp, 0.0), 1.0)
    d = min(max(down, 0.0), 1.0) * t
    x = int((1.0 - t) * 255)
    y = int((1.0 - d) * 255)
    return img.pixel(x, y) & 0xFFFFFF


def main() -> None:
    jar = sys.argv[1]
    version = sys.argv[2] if len(sys.argv) > 2 else "unknown"
    out_path = os.path.join(os.path.dirname(__file__), "..", "bonsai", "data", "assets.json")
    z = zipfile.ZipFile(jar)
    names = z.namelist()

    blocks: dict[str, list[int]] = {}
    for name in names:
        m = re.fullmatch(r"assets/minecraft/blockstates/([a-z0-9_./-]+)\.json", name)
        if not m:
            continue
        bid = m.group(1)
        if bid in FIXED_COLORS:
            blocks["minecraft:" + bid] = list(FIXED_COLORS[bid]) + [0]
            continue
        tex = None
        if bid in OVERRIDES:
            tex = OVERRIDES[bid]
        else:
            state = read_json(z, name) or {}
            model = first_model(state)
            if model:
                textures = model_textures(z, model)
                for key in TEXTURE_PRIORITY:
                    tex = resolve(textures, key)
                    if tex:
                        break
                if not tex:
                    for key in textures:
                        tex = resolve(textures, key)
                        if tex:
                            break
        color = texture_color(z, tex) if tex else None
        if color is None:
            color = (128, 128, 128, 255)
        tint = 0
        r, g, b, a = color
        if bid in GRASS_TINTED:
            tint = 1
        elif bid in FOLIAGE_TINTED:
            tint = 2
        elif bid in WATER_TINTED:
            tint = 3
        elif bid in FIXED_TINT:
            t = FIXED_TINT[bid]
            r, g, b = r * (t >> 16) // 255, g * ((t >> 8) & 255) // 255, b * (t & 255) // 255
        blocks["minecraft:" + bid] = [r, g, b, a, tint]

    grass_map = colormap(z, "grass")
    foliage_map = colormap(z, "foliage")
    biomes: dict[str, list[int]] = {}
    for name in names:
        m = re.fullmatch(r"data/minecraft/worldgen/biome/([a-z0-9_./-]+)\.json", name)
        if not m:
            continue
        data = read_json(z, name) or {}
        temp = float(data.get("temperature", 0.8))
        down = float(data.get("downfall", 0.4))
        grass = parse_color(find_key(data, "grass_color"))
        foliage = parse_color(find_key(data, "foliage_color"))
        water = parse_color(find_key(data, "water_color"))
        modifier = find_key(data, "grass_color_modifier")
        if grass is None:
            grass = colormap_lookup(grass_map, temp, down, 0x91BD59)
            if modifier == "swamp":
                grass = 0x6A7039
            elif modifier == "dark_forest":
                grass = (((grass & 0xFEFEFE) + 0x28340A) >> 1)
        if foliage is None:
            foliage = colormap_lookup(foliage_map, temp, down, 0x77AB2F)
        if water is None:
            water = 0x3F76E4
        biomes["minecraft:" + m.group(1)] = [grass, foliage, water]

    items = sorted("minecraft:" + re.fullmatch(r"assets/minecraft/items/([a-z0-9_./-]+)\.json", n).group(1)
                   for n in names if re.fullmatch(r"assets/minecraft/items/([a-z0-9_./-]+)\.json", n))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"version": version, "blocks": blocks, "biomes": biomes, "items": items}, fh,
                  separators=(",", ":"), sort_keys=True)
    print(f"blocks={len(blocks)} biomes={len(biomes)} items={len(items)} -> {os.path.normpath(out_path)}")


if __name__ == "__main__":
    main()
