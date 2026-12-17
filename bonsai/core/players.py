"""Player data access: stats, position, abilities and inventories."""
from __future__ import annotations

import os
import shutil

from . import nbt
from .backup import BackupSession
from .world import PlayerRef, World

GAME_MODES = ["Survival", "Creative", "Adventure", "Spectator"]
EQUIPMENT_SLOTS = [("head", 103, "Head"), ("chest", 102, "Chest"), ("legs", 101, "Legs"),
                   ("feet", 100, "Feet"), ("offhand", -106, "Off")]
EQUIPMENT_VERSION = 4325  # 1.21.5 moved armour/off-hand into the "equipment" compound
LEGACY_DIMS = {0: "minecraft:overworld", -1: "minecraft:the_nether", 1: "minecraft:the_end"}


def save_with_old(nbtfile: nbt.NBTFile, path: str, backup: BackupSession | None) -> None:
    """Save like Minecraft does: the previous file becomes ``<name>_old``."""
    if backup:
        backup.protect(path)
        backup.protect(path + "_old")
    if os.path.exists(path):
        shutil.copy2(path, path + "_old")
    nbtfile.save(path)


class PlayerData:
    def __init__(self, world: World, ref: PlayerRef):
        self.world = world
        self.ref = ref
        if ref.in_level_dat:
            self.file = world.level
            self.tag: nbt.Compound = world.data["Player"]
            self.path = os.path.join(world.path, "level.dat")
        else:
            self.file = nbt.NBTFile.load(ref.path)
            self.tag = self.file.root
            self.path = ref.path
        self.mtime = os.path.getmtime(self.path)

    def changed_on_disk(self) -> bool:
        return os.path.exists(self.path) and os.path.getmtime(self.path) != self.mtime

    def save(self, backup: BackupSession | None) -> None:
        save_with_old(self.file, self.path, backup)
        self.mtime = os.path.getmtime(self.path)

    # -- simple fields ----------------------------------------------------
    def _num(self, key, default=0):
        v = self.tag.get(key)
        return v if v is not None else default

    @property
    def data_version(self) -> int:
        return int(self.tag.get("DataVersion", self.world.data_version))

    @property
    def game_mode(self) -> int:
        return int(self._num("playerGameType", 0))

    @game_mode.setter
    def game_mode(self, v: int) -> None:
        # Mirrors GameType.updatePlayerAbilities in the game.
        self.tag["playerGameType"] = nbt.Int(v)
        ab = self.abilities()
        creative, spectator = v == 1, v == 3
        ab["mayfly"] = nbt.Byte(creative or spectator)
        ab["instabuild"] = nbt.Byte(creative)
        ab["invulnerable"] = nbt.Byte(creative or spectator)
        ab["mayBuild"] = nbt.Byte(v in (0, 1))
        if spectator:
            ab["flying"] = nbt.Byte(1)
        elif not creative:
            ab["flying"] = nbt.Byte(0)

    def abilities(self) -> nbt.Compound:
        ab = self.tag.get("abilities")
        if ab is None or ab.tag_id != nbt.TAG_COMPOUND:
            ab = self.tag["abilities"] = nbt.Compound()
        return ab

    def get_float(self, key: str, default: float = 0.0) -> float:
        return float(self.tag.get(key, default))

    def set_float(self, key: str, v: float) -> None:
        self.tag[key] = nbt.Float(v)

    def get_int(self, key: str, default: int = 0) -> int:
        return int(self.tag.get(key, default))

    def set_int(self, key: str, v: int) -> None:
        self.tag[key] = nbt.Int(v)

    @property
    def position(self) -> tuple[float, float, float]:
        p = self.tag.get("Pos")
        if p is None or len(p) != 3:
            return (0.0, 0.0, 0.0)
        return float(p[0]), float(p[1]), float(p[2])

    @position.setter
    def position(self, xyz) -> None:
        self.tag["Pos"] = nbt.List([nbt.Double(v) for v in xyz])
        self.tag["Motion"] = nbt.List([nbt.Double(0), nbt.Double(0), nbt.Double(0)])
        self.tag["fall_distance"] = nbt.Double(0)

    @property
    def dimension(self) -> str:
        d = self.tag.get("Dimension", "minecraft:overworld")
        if getattr(d, "tag_id", None) == nbt.TAG_STRING:
            return str(d)
        return LEGACY_DIMS.get(int(d), "minecraft:overworld")

    @dimension.setter
    def dimension(self, dim_id: str) -> None:
        old = self.tag.get("Dimension")
        if old is not None and old.tag_id != nbt.TAG_STRING:
            inv = {v: k for k, v in LEGACY_DIMS.items()}
            if dim_id in inv:
                self.tag["Dimension"] = nbt.Int(inv[dim_id])
                return
        self.tag["Dimension"] = nbt.String(dim_id)

    # -- inventory --------------------------------------------------------
    @property
    def uses_equipment(self) -> bool:
        return "equipment" in self.tag or self.data_version >= EQUIPMENT_VERSION

    def _list(self, key: str) -> nbt.List:
        lst = self.tag.get(key)
        if lst is None or lst.tag_id != nbt.TAG_LIST:
            lst = self.tag[key] = nbt._make_list(nbt.TAG_END, [])
        return lst

    def get_slot(self, container: str, slot) -> nbt.Compound | None:
        """container: 'inv' (slot 0-35), 'ender' (0-26) or 'equip' (slot name)."""
        if container == "equip":
            if self.uses_equipment:
                eq = self.tag.get("equipment")
                if eq is not None and eq.tag_id == nbt.TAG_COMPOUND:
                    it = eq.get(slot)
                    return it if it is not None and it.tag_id == nbt.TAG_COMPOUND else None
                return None
            number = dict((n, s) for n, s, _l in EQUIPMENT_SLOTS)[slot]
            return self._find(self.tag.get("Inventory"), number)
        key = "Inventory" if container == "inv" else "EnderItems"
        return self._find(self.tag.get(key), slot)

    @staticmethod
    def _find(lst, number: int):
        if lst is None or lst.tag_id != nbt.TAG_LIST:
            return None
        for it in lst:
            if it.tag_id == nbt.TAG_COMPOUND and "Slot" in it and int(it["Slot"]) == number:
                return it
        return None

    def set_slot(self, container: str, slot, item: nbt.Compound | None) -> None:
        if container == "equip" and self.uses_equipment:
            eq = self.tag.get("equipment")
            if eq is None or eq.tag_id != nbt.TAG_COMPOUND:
                eq = self.tag["equipment"] = nbt.Compound()
            if item is None:
                eq.pop(slot, None)
                if not eq:
                    del self.tag["equipment"]
            else:
                clean = nbt.Compound((k, v) for k, v in item.items() if k != "Slot")
                eq[slot] = clean
            return
        if container == "equip":
            number = dict((n, s) for n, s, _l in EQUIPMENT_SLOTS)[slot]
            key = "Inventory"
        else:
            number = slot
            key = "Inventory" if container == "inv" else "EnderItems"
        lst = self._list(key)
        kept = [it for it in lst if not (it.tag_id == nbt.TAG_COMPOUND and "Slot" in it and int(it["Slot"]) == number)]
        if item is not None:
            new = nbt.Compound({"Slot": nbt.Byte(number)})
            for k, v in item.items():
                if k != "Slot":
                    new[k] = v
            kept.append(new)
            kept.sort(key=lambda it: int(it["Slot"]) if "Slot" in it else 999)
        self.tag[key] = nbt._make_list(nbt.TAG_COMPOUND if kept else nbt.TAG_END, kept)

    def clear_inventory(self) -> None:
        self.tag["Inventory"] = nbt._make_list(nbt.TAG_END, [])
        self.tag.pop("equipment", None)


def item_id(item) -> str:
    return str(item.get("id", "?")) if item is not None else ""


def item_count(item) -> int:
    if item is None:
        return 0
    if "count" in item:
        return int(item["count"])
    if "Count" in item:
        return int(item["Count"])
    return 1


def set_item_count(item: nbt.Compound, n: int) -> None:
    if "Count" in item and "count" not in item:
        item["Count"] = nbt.Byte(max(-128, min(127, n)))
    else:
        item["count"] = nbt.Int(n)


def make_item(item_id_: str, count: int, legacy: bool = False) -> nbt.Compound:
    if legacy:
        return nbt.Compound({"id": nbt.String(item_id_), "Count": nbt.Byte(max(-128, min(127, count)))})
    return nbt.Compound({"id": nbt.String(item_id_), "count": nbt.Int(count)})


def item_label(item) -> str:
    """Readable name: custom name if any, else the id without namespace."""
    if item is None:
        return ""
    comps = item.get("components")
    if comps is not None and comps.tag_id == nbt.TAG_COMPOUND:
        name = comps.get("minecraft:custom_name")
        text = _text_component(name)
        if text:
            return text
    iid = item_id(item)
    return iid.split(":", 1)[-1].replace("_", " ").title()


def _text_component(v) -> str:
    if v is None:
        return ""
    if v.tag_id == nbt.TAG_STRING:
        s = str(v)
        if s.startswith("{") or s.startswith('"'):
            import json
            try:
                return _json_text(json.loads(s))
            except ValueError:
                return s
        return s
    if v.tag_id == nbt.TAG_COMPOUND:
        out = str(v.get("text", ""))
        extra = v.get("extra")
        if extra is not None and extra.tag_id == nbt.TAG_LIST:
            out += "".join(_text_component(e) for e in extra)
        return out
    if v.tag_id == nbt.TAG_LIST:
        return "".join(_text_component(e) for e in v)
    return ""


def _json_text(j) -> str:
    if isinstance(j, str):
        return j
    if isinstance(j, list):
        return "".join(_json_text(e) for e in j)
    if isinstance(j, dict):
        return str(j.get("text", "")) + "".join(_json_text(e) for e in j.get("extra", []))
    return ""


def enchantment_summary(item) -> str:
    if item is None:
        return ""
    comps = item.get("components")
    if comps is None or comps.tag_id != nbt.TAG_COMPOUND:
        return ""
    ench = comps.get("minecraft:enchantments")
    if ench is None or ench.tag_id != nbt.TAG_COMPOUND:
        return ""
    levels = ench.get("levels", ench) if "levels" in ench else ench
    parts = []
    for k, v in levels.items():
        if getattr(v, "tag_id", None) in (nbt.TAG_INT, nbt.TAG_SHORT, nbt.TAG_BYTE):
            parts.append(f"{k.split(':', 1)[-1].replace('_', ' ').title()} {int(v)}")
    return ", ".join(parts)
