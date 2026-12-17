"""One view of world settings across both save layouts.

26.1+ keeps game rules, weather, clocks and world-gen settings in separate
files under ``data/minecraft``; older worlds keep them in ``level.dat``.  This
class reads and writes whichever applies, and saves only the files changed.
"""
from __future__ import annotations

import os

from . import nbt
from .backup import BackupSession
from .players import save_with_old
from .world import World

DIFFICULTIES = ["peaceful", "easy", "normal", "hard"]


class WorldSettings:
    def __init__(self, world: World):
        if world.level is None:
            raise ValueError(world.level_error or "This world has no level.dat")
        self.world = world
        self.modern = world.is_modern
        self.level = world.level
        self.data: nbt.Compound = world.data
        self.files: dict[str, nbt.NBTFile] = {}
        self.dirty: set[str] = set()
        if self.modern:
            for name in ("game_rules", "world_gen_settings", "weather", "world_clocks"):
                f = world.load_data_file(name)
                if f is not None:
                    self.files[name] = f
        self.mtimes = {k: os.path.getmtime(p) for k, p in self._paths().items() if os.path.exists(p)}

    def _paths(self) -> dict[str, str]:
        out = {"level": os.path.join(self.world.path, "level.dat")}
        for name in self.files:
            out[name] = self.world.data_path(name)
        return out

    def _payload(self, name: str) -> nbt.Compound | None:
        f = self.files.get(name)
        if f is None:
            return None
        d = f.root.get("data")
        return d if d is not None and d.tag_id == nbt.TAG_COMPOUND else None

    def _mark(self, name: str) -> None:
        self.dirty.add(name)

    def changed_on_disk(self) -> list[str]:
        out = []
        for k, p in self._paths().items():
            if k in self.mtimes and os.path.exists(p) and os.path.getmtime(p) != self.mtimes[k]:
                out.append(os.path.basename(p))
        return out

    # -- identity -----------------------------------------------------------
    @property
    def level_name(self) -> str:
        return str(self.data.get("LevelName", ""))

    @level_name.setter
    def level_name(self, v: str) -> None:
        self.data["LevelName"] = nbt.String(v)
        self._mark("level")

    @property
    def game_type(self) -> int:
        return int(self.data.get("GameType", 0))

    @game_type.setter
    def game_type(self, v: int) -> None:
        self.data["GameType"] = nbt.Int(v)
        self._mark("level")

    @property
    def allow_commands(self) -> bool:
        return bool(self.data.get("allowCommands", 0))

    @allow_commands.setter
    def allow_commands(self, v: bool) -> None:
        self.data["allowCommands"] = nbt.Byte(1 if v else 0)
        self._mark("level")

    # -- difficulty -----------------------------------------------------------
    def _diff(self) -> nbt.Compound | None:
        d = self.data.get("difficulty_settings")
        return d if d is not None and d.tag_id == nbt.TAG_COMPOUND else None

    @property
    def difficulty(self) -> int:
        d = self._diff()
        if d is not None:
            v = d.get("difficulty")
            if v is not None and v.tag_id == nbt.TAG_STRING:
                return DIFFICULTIES.index(str(v)) if str(v) in DIFFICULTIES else 2
            return int(v) if v is not None else 2
        return int(self.data.get("Difficulty", 2))

    @difficulty.setter
    def difficulty(self, v: int) -> None:
        d = self._diff()
        if d is not None:
            d["difficulty"] = nbt.String(DIFFICULTIES[v])
        else:
            self.data["Difficulty"] = nbt.Byte(v)
        self._mark("level")

    @property
    def hardcore(self) -> bool:
        d = self._diff()
        return bool(d.get("hardcore", 0)) if d is not None else bool(self.data.get("hardcore", 0))

    @hardcore.setter
    def hardcore(self, v: bool) -> None:
        d = self._diff()
        (d if d is not None else self.data)["hardcore"] = nbt.Byte(1 if v else 0)
        self._mark("level")

    @property
    def difficulty_locked(self) -> bool:
        d = self._diff()
        return bool(d.get("locked", 0)) if d is not None else bool(self.data.get("DifficultyLocked", 0))

    @difficulty_locked.setter
    def difficulty_locked(self, v: bool) -> None:
        d = self._diff()
        if d is not None:
            d["locked"] = nbt.Byte(1 if v else 0)
        else:
            self.data["DifficultyLocked"] = nbt.Byte(1 if v else 0)
        self._mark("level")

    # -- world generation ------------------------------------------------------
    def _wgs(self) -> tuple[nbt.Compound | None, str]:
        p = self._payload("world_gen_settings")
        if p is not None:
            return p, "world_gen_settings"
        w = self.data.get("WorldGenSettings")
        if w is not None and w.tag_id == nbt.TAG_COMPOUND:
            return w, "level"
        return None, ""

    @property
    def seed(self) -> int | None:
        w, _ = self._wgs()
        return int(w["seed"]) if w is not None and "seed" in w else None

    @seed.setter
    def seed(self, v: int) -> None:
        w, owner = self._wgs()
        if w is None:
            raise ValueError("This world has no world generation settings")
        w["seed"] = nbt.Long(v)
        self._mark(owner)

    @property
    def generate_structures(self) -> bool | None:
        w, _ = self._wgs()
        if w is None:
            return None
        for k in ("generate_structures", "generate_features"):
            if k in w:
                return bool(w[k])
        return None

    @generate_structures.setter
    def generate_structures(self, v: bool) -> None:
        w, owner = self._wgs()
        if w is None:
            return
        key = "generate_features" if "generate_features" in w and "generate_structures" not in w else \
            "generate_structures"
        w[key] = nbt.Byte(1 if v else 0)
        self._mark(owner)

    # -- spawn -----------------------------------------------------------------
    @property
    def spawn(self) -> tuple[int, int, int, str]:
        sp = self.data.get("spawn")
        if sp is not None and sp.tag_id == nbt.TAG_COMPOUND and "pos" in sp and len(sp["pos"]) == 3:
            p = list(sp["pos"])
            return int(p[0]), int(p[1]), int(p[2]), str(sp.get("dimension", "minecraft:overworld"))
        return (int(self.data.get("SpawnX", 0)), int(self.data.get("SpawnY", 64)), int(self.data.get("SpawnZ", 0)),
                "minecraft:overworld")

    def set_spawn(self, x: int, y: int, z: int, dimension: str | None = None) -> None:
        sp = self.data.get("spawn")
        if sp is not None and sp.tag_id == nbt.TAG_COMPOUND:
            sp["pos"] = nbt.IntArray([x, y, z])
            if dimension:
                sp["dimension"] = nbt.String(dimension)
        else:
            self.data["SpawnX"], self.data["SpawnY"], self.data["SpawnZ"] = nbt.Int(x), nbt.Int(y), nbt.Int(z)
        self._mark("level")

    @property
    def has_spawn_dimension(self) -> bool:
        sp = self.data.get("spawn")
        return sp is not None and sp.tag_id == nbt.TAG_COMPOUND

    # -- time --------------------------------------------------------------------
    @property
    def game_time(self) -> int:
        return int(self.data.get("Time", 0))

    def clocks(self) -> dict[str, int]:
        """Day-time clocks: {'minecraft:overworld': ticks, ...} (26.1+) or {'DayTime': ticks}."""
        p = self._payload("world_clocks")
        if p is not None:
            out = {}
            for k, v in p.items():
                if v.tag_id == nbt.TAG_COMPOUND and "total_ticks" in v:
                    out[k] = int(v["total_ticks"])
            return out
        if "DayTime" in self.data:
            return {"DayTime": int(self.data["DayTime"])}
        return {}

    def set_clock(self, key: str, ticks: int) -> None:
        p = self._payload("world_clocks")
        if p is not None and key in p:
            p[key]["total_ticks"] = nbt.Long(ticks)
            self._mark("world_clocks")
        elif key == "DayTime":
            self.data["DayTime"] = nbt.Long(ticks)
            self._mark("level")

    # -- weather -----------------------------------------------------------------
    _WEATHER_LEGACY = {"raining": "raining", "thundering": "thundering", "rain_time": "rainTime",
                       "thunder_time": "thunderTime", "clear_weather_time": "clearWeatherTime"}

    def _weather(self) -> tuple[nbt.Compound, str, bool]:
        p = self._payload("weather")
        if p is not None:
            return p, "weather", True
        return self.data, "level", False

    def weather(self, key: str) -> int:
        c, _owner, modern = self._weather()
        k = key if modern else self._WEATHER_LEGACY[key]
        return int(c.get(k, 0))

    def set_weather(self, key: str, value: int) -> None:
        c, owner, modern = self._weather()
        k = key if modern else self._WEATHER_LEGACY[key]
        c[k] = nbt.Byte(value) if key in ("raining", "thundering") else nbt.Int(value)
        self._mark(owner)

    # -- game rules ------------------------------------------------------------------
    def _rules(self) -> tuple[nbt.Compound | None, str]:
        p = self._payload("game_rules")
        if p is not None:
            return p, "game_rules"
        g = self.data.get("GameRules")
        if g is not None and g.tag_id == nbt.TAG_COMPOUND:
            return g, "level"
        g = self.data.get("game_rules")
        if g is not None and g.tag_id == nbt.TAG_COMPOUND:
            return g, "level"
        return None, ""

    def game_rules(self) -> list[tuple[str, str, object]]:
        """[(name, kind, value)] where kind is 'bool', 'int' or 'text'."""
        rules, _ = self._rules()
        out = []
        if rules is None:
            return out
        for k, v in rules.items():
            if v.tag_id == nbt.TAG_BYTE:
                out.append((k, "bool", bool(v)))
            elif v.tag_id in (nbt.TAG_INT, nbt.TAG_SHORT, nbt.TAG_LONG):
                out.append((k, "int", int(v)))
            elif v.tag_id == nbt.TAG_STRING:
                s = str(v)
                if s in ("true", "false"):
                    out.append((k, "bool", s == "true"))
                else:
                    try:
                        out.append((k, "int", int(s)))
                    except ValueError:
                        out.append((k, "text", s))
        return sorted(out, key=lambda r: r[0].split(":", 1)[-1])

    def set_game_rule(self, name: str, value) -> None:
        rules, owner = self._rules()
        if rules is None:
            raise ValueError("This world has no game rules")
        old = rules.get(name)
        if old is not None and old.tag_id == nbt.TAG_STRING:
            rules[name] = nbt.String(("true" if value else "false") if isinstance(value, bool) else str(value))
        elif isinstance(value, bool):
            rules[name] = nbt.Byte(1 if value else 0)
        elif old is not None and old.tag_id in (nbt.TAG_INT, nbt.TAG_SHORT, nbt.TAG_LONG):
            rules[name] = type(old)(int(value))
        else:
            rules[name] = nbt.Int(int(value))
        self._mark(owner)

    # -- saving ------------------------------------------------------------------------
    def save(self, backup: BackupSession | None) -> list[str]:
        saved = []
        paths = self._paths()
        for name in sorted(self.dirty):
            p = paths[name]
            if name == "level":
                save_with_old(self.level, p, backup)
            else:
                if backup:
                    backup.protect(p)
                self.files[name].save(p)
            saved.append(os.path.relpath(p, self.world.path))
            self.mtimes[name] = os.path.getmtime(p)
        self.dirty.clear()
        if backup:
            backup.finish("World settings: " + ", ".join(saved))
        return saved
