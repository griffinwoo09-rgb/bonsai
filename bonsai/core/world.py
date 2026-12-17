"""Java Edition world discovery: dimensions, players and data files.

Two folder layouts are supported:

* 26.1 and newer ("modern"): every dimension lives in
  ``dimensions/<namespace>/<path>/`` (overworld included), players in
  ``players/{data,advancements,stats}`` and shared data in ``data/<namespace>/``.
* Before 26.1 ("legacy"): the overworld is the world root, the Nether is
  ``DIM-1``, the End is ``DIM1``, custom dimensions use ``dimensions/...`` and
  players are in ``playerdata``.
"""
from __future__ import annotations

import json
import os
import uuid as uuidlib
from dataclasses import dataclass, field

from . import nbt, region

VANILLA_DIMENSIONS = {
    "minecraft:overworld": "Overworld",
    "minecraft:the_nether": "The Nether",
    "minecraft:the_end": "The End",
}
STORAGE_KINDS = ("region", "entities", "poi")
NEWEST_TESTED_DATA_VERSION = 5141      # Minecraft 26.4.1
MAX_DATA_VERSION = NEWEST_TESTED_DATA_VERSION
ANVIL_VERSION = 19133                  # level.dat "version" of 1.2.1+ worlds (.mca region files)
SUPPORTED_RANGE = "1.2.1 – 26.4.1"
FIRST_MODERN_CHUNK_VERSION = 2860      # 1.18: chunk "sections" with block_states palettes
STORAGE_LABELS = {"region": "Terrain", "entities": "Entities", "poi": "Points of interest"}


@dataclass
class Dimension:
    id: str
    folder: str

    @property
    def label(self) -> str:
        if self.id in VANILLA_DIMENSIONS:
            return VANILLA_DIMENSIONS[self.id]
        ns, _, path = self.id.partition(":")
        pretty = path.replace("/", " / ").replace("_", " ").title()
        return f"{pretty} ({ns})"

    @property
    def short_label(self) -> str:
        return VANILLA_DIMENSIONS.get(self.id, self.id)

    def dir(self, kind: str) -> str:
        return os.path.join(self.folder, kind)

    @property
    def data_dir(self) -> str:
        return os.path.join(self.folder, "data")

    def region_files(self, kind: str = "region") -> dict[tuple[int, int], str]:
        d = self.dir(kind)
        out: dict[tuple[int, int], str] = {}
        try:
            entries = os.scandir(d)
        except OSError:
            return out
        with entries:
            for e in entries:
                if not e.is_file():
                    continue
                c = region.parse_region_name(e.name)
                if c is not None:
                    out[c] = e.path
        return out

    def has_ceiling(self) -> bool:
        return self.id == "minecraft:the_nether"


@dataclass
class PlayerRef:
    uuid: str
    path: str | None          # the player's .dat file
    in_level_dat: bool = False  # legacy singleplayer host stored inside level.dat
    is_host: bool = False
    name: str | None = None

    @property
    def display_name(self) -> str:
        if self.name:
            return self.name
        if self.in_level_dat and not self.uuid:
            return "Singleplayer host"
        return self.uuid[:8] + "…" if self.uuid else "Unknown player"


def uuid_from_ints(arr) -> str:
    vals = [int(v) & 0xFFFFFFFF for v in arr]
    if len(vals) != 4:
        return ""
    n = (vals[0] << 96) | (vals[1] << 64) | (vals[2] << 32) | vals[3]
    return str(uuidlib.UUID(int=n))


def uuid_to_ints(text: str) -> nbt.IntArray:
    n = uuidlib.UUID(text).int
    parts = [(n >> s) & 0xFFFFFFFF for s in (96, 64, 32, 0)]
    return nbt.IntArray([p - (1 << 32) if p >= 1 << 31 else p for p in parts])


class World:
    def __init__(self, path: str | os.PathLike):
        self.path = os.path.abspath(os.fspath(path))
        if not os.path.isdir(self.path):
            raise FileNotFoundError(f"World folder not found: {self.path}")
        self.level: nbt.NBTFile | None = None
        self.level_error: str | None = None
        lvl = os.path.join(self.path, "level.dat")
        if os.path.exists(lvl):
            try:
                self.level = nbt.NBTFile.load(lvl)
            except (nbt.NBTError, OSError, EOFError) as exc:
                self.level_error = str(exc)
        self.layout = self._detect_layout()
        self.dimensions: list[Dimension] = self._discover_dimensions()

    # -- basic info -------------------------------------------------------
    @property
    def data(self) -> nbt.Compound:
        if self.level is not None and self.level.root.tag_id == nbt.TAG_COMPOUND:
            d = self.level.root.get("Data")
            if d is not None and d.tag_id == nbt.TAG_COMPOUND:
                return d
        return nbt.Compound()

    @property
    def folder_name(self) -> str:
        return os.path.basename(self.path.rstrip("\\/"))

    @property
    def name(self) -> str:
        n = self.data.get("LevelName")
        return str(n) if n else self.folder_name

    @property
    def data_version(self) -> int:
        return int(self.data.get("DataVersion", 0))

    @property
    def version_name(self) -> str:
        v = self.data.get("Version")
        if v is not None and v.tag_id == nbt.TAG_COMPOUND and "Name" in v:
            return str(v["Name"])
        return f"data version {self.data_version}" if self.data_version else "unknown"

    @property
    def is_modern(self) -> bool:
        return self.layout == "modern"

    def _detect_layout(self) -> str:
        p = self.path
        if os.path.isdir(os.path.join(p, "dimensions", "minecraft", "overworld")):
            return "modern"
        if os.path.isdir(os.path.join(p, "players", "data")) and not os.path.isdir(os.path.join(p, "playerdata")):
            return "modern"
        for legacy in ("region", "playerdata", "DIM-1", "DIM1", "entities", "poi"):
            if os.path.isdir(os.path.join(p, legacy)):
                return "legacy"
        d = self.data
        if "singleplayer_uuid" in d or "difficulty_settings" in d or "version_history" in d:
            return "modern"
        return "legacy"

    def _discover_dimensions(self) -> list[Dimension]:
        dims: list[Dimension] = []
        root = self.path
        if not self.is_modern:
            dims.append(Dimension("minecraft:overworld", root))
            for sub, did in (("DIM-1", "minecraft:the_nether"), ("DIM1", "minecraft:the_end")):
                if os.path.isdir(os.path.join(root, sub)):
                    dims.append(Dimension(did, os.path.join(root, sub)))
        base = os.path.join(root, "dimensions")
        found: list[Dimension] = []
        if os.path.isdir(base):
            for ns in sorted(os.listdir(base)):
                ns_dir = os.path.join(base, ns)
                if os.path.isdir(ns_dir):
                    self._walk_dims(ns, ns_dir, [], found)
        known = {d.id for d in dims}
        for d in found:
            if d.id not in known:
                dims.append(d)
                known.add(d.id)
        order = {k: i for i, k in enumerate(VANILLA_DIMENSIONS)}
        dims.sort(key=lambda d: (order.get(d.id, 99), d.id))
        return dims

    def _walk_dims(self, ns: str, folder: str, parts: list[str], out: list[Dimension], depth: int = 0) -> None:
        if depth > 8:
            return
        try:
            children = sorted(e.name for e in os.scandir(folder) if e.is_dir())
        except OSError:
            return
        markers = {"region", "entities", "poi", "data"}
        if parts and markers.intersection(children):
            out.append(Dimension(f"{ns}:{'/'.join(parts)}", folder))
            return
        for c in children:
            self._walk_dims(ns, os.path.join(folder, c), parts + [c], out, depth + 1)

    def dimension(self, dim_id: str) -> Dimension | None:
        for d in self.dimensions:
            if d.id == dim_id:
                return d
        return None

    # -- shared data files ------------------------------------------------
    def data_path(self, name: str, namespace: str = "minecraft") -> str:
        """Path of a shared data file (e.g. 'game_rules') for this layout."""
        if self.is_modern:
            return os.path.join(self.path, "data", namespace, name + ".dat")
        return os.path.join(self.path, "data", name + ".dat")

    def load_data_file(self, name: str) -> nbt.NBTFile | None:
        p = self.data_path(name)
        if not os.path.exists(p):
            return None
        try:
            return nbt.NBTFile.load(p)
        except (nbt.NBTError, OSError, EOFError):
            return None

    def seed(self) -> int | None:
        if self.is_modern:
            f = self.load_data_file("world_gen_settings")
            if f is not None:
                d = f.root.get("data")
                if d is not None and "seed" in d:
                    return int(d["seed"])
        wgs = self.data.get("WorldGenSettings")
        if wgs is not None and "seed" in wgs:
            return int(wgs["seed"])
        if "RandomSeed" in self.data:
            return int(self.data["RandomSeed"])
        return None

    def spawn(self) -> tuple[str, int, int, int] | None:
        d = self.data
        sp = d.get("spawn")
        if sp is not None and sp.tag_id == nbt.TAG_COMPOUND and "pos" in sp:
            pos = list(sp["pos"])
            if len(pos) == 3:
                return str(sp.get("dimension", "minecraft:overworld")), int(pos[0]), int(pos[1]), int(pos[2])
        if "SpawnX" in d and "SpawnZ" in d:
            return "minecraft:overworld", int(d["SpawnX"]), int(d.get("SpawnY", 64)), int(d["SpawnZ"])
        return None

    # -- players ----------------------------------------------------------
    def players_dir(self) -> str:
        return os.path.join(self.path, "players", "data") if self.is_modern else os.path.join(self.path, "playerdata")

    def players(self) -> list[PlayerRef]:
        out: list[PlayerRef] = []
        host_uuid = ""
        su = self.data.get("singleplayer_uuid")
        if su is not None and su.tag_id == nbt.TAG_INT_ARRAY:
            host_uuid = uuid_from_ints(su)
        d = self.players_dir()
        seen = set()
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if not name.endswith(".dat"):
                    continue
                u = name[:-4]
                try:
                    u = str(uuidlib.UUID(u))
                except ValueError:
                    pass
                seen.add(u)
                out.append(PlayerRef(u, os.path.join(d, name), is_host=(u == host_uuid)))
        if "Player" in self.data and self.data["Player"].tag_id == nbt.TAG_COMPOUND:
            p = self.data["Player"]
            u = uuid_from_ints(p["UUID"]) if "UUID" in p and p["UUID"].tag_id == nbt.TAG_INT_ARRAY else ""
            out.insert(0, PlayerRef(u, None, in_level_dat=True, is_host=True))
        names = load_usercache(self.path)
        for p in out:
            p.name = names.get(p.uuid)
        out.sort(key=lambda p: (not p.is_host, (p.name or p.uuid).lower()))
        return out

    # -- file listing -----------------------------------------------------
    def data_files(self) -> list[tuple[str, str]]:
        """(label, path) of every NBT data file outside region folders."""
        out: list[tuple[str, str]] = []
        lvl = os.path.join(self.path, "level.dat")
        if os.path.exists(lvl):
            out.append(("level.dat", lvl))
        data_root = os.path.join(self.path, "data")
        for dirpath, _dirs, files in os.walk(data_root):
            for f in sorted(files):
                if f.endswith((".dat", ".nbt")):
                    p = os.path.join(dirpath, f)
                    out.append((os.path.relpath(p, self.path).replace("\\", "/"), p))
        for dim in self.dimensions:
            if dim.folder == self.path:
                continue
            for dirpath, _dirs, files in os.walk(dim.data_dir):
                for f in sorted(files):
                    if f.endswith((".dat", ".nbt")):
                        p = os.path.join(dirpath, f)
                        out.append((os.path.relpath(p, self.path).replace("\\", "/"), p))
        return out

    def is_locked(self) -> bool:
        return is_world_locked(self.path)


def is_world_locked(path: str) -> bool:
    """True if a running Minecraft (or server) currently has this world open."""
    lock = os.path.join(path, "session.lock")
    if not os.path.exists(lock):
        return False
    if os.name == "nt":
        try:
            with open(lock, "rb") as fh:
                fh.read(1)
            return False
        except OSError:
            return True
    try:
        import fcntl
        with open(lock, "rb+") as fh:
            try:
                fcntl.lockf(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.lockf(fh, fcntl.LOCK_UN)
        return False
    except OSError:
        return False


def load_usercache(world_path: str) -> dict[str, str]:
    """uuid -> name from the nearest usercache.json (client .minecraft folder or server root)."""
    names: dict[str, str] = {}
    p = os.path.abspath(world_path)
    for _ in range(4):
        p = os.path.dirname(p)
        f = os.path.join(p, "usercache.json")
        if os.path.isfile(f):
            try:
                with open(f, "r", encoding="utf-8") as fh:
                    for entry in json.load(fh):
                        if isinstance(entry, dict) and "uuid" in entry and "name" in entry:
                            names[str(entry["uuid"]).lower()] = str(entry["name"])
            except (OSError, ValueError):
                pass
            break
    return names


def folder_size(path: str) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


def looks_like_world(path: str) -> bool:
    if os.path.isfile(os.path.join(path, "level.dat")):
        return True
    return any(os.path.isdir(os.path.join(path, d)) for d in ("region", "dimensions", "playerdata", "players"))


class UnsupportedVersion(Exception):
    """A world or file from a Minecraft version outside SUPPORTED_RANGE."""


def version_problem(data_version: int, storage_version: int | None = None) -> str | None:
    """Why a world/file can't be opened, or None.  ``storage_version`` is level.dat's ``version``."""
    if data_version > MAX_DATA_VERSION:
        return (f"It was saved by a newer Minecraft than Bonsai supports (data version {data_version}). "
                f"Bonsai works with Java Edition {SUPPORTED_RANGE}.")
    if storage_version is not None and 0 < storage_version < ANVIL_VERSION:
        return f"It is from before Minecraft 1.2.1. Bonsai works with Java Edition {SUPPORTED_RANGE}."
    return None


def world_problem(data: nbt.Compound) -> str | None:
    """``data`` is level.dat's ``Data`` compound."""
    sv = data.get("version")
    return version_problem(int(data.get("DataVersion", 0)),
                           int(sv) if sv is not None and sv.tag_id == nbt.TAG_INT else None)


def file_problem(path: str) -> str | None:
    """Version check for a single NBT / region file opened on its own."""
    try:
        if path.lower().endswith((".mca", ".mcc")):
            r = region.RegionFile(path)
            newest = 0
            for n, i in enumerate(r.indices()):
                if n >= 8:  # a few chunks tell the version; reading all would be slow
                    break
                try:
                    newest = max(newest, int(r.read_chunk(i).get("DataVersion", 0)))
                except Exception:
                    continue
            return version_problem(newest)
        if path.lower().endswith(".mcr"):
            return version_problem(0, 1)
        root = nbt.NBTFile.load(path).root
    except Exception:
        return None  # unreadable files are reported by the editor itself
    if root.tag_id != nbt.TAG_COMPOUND:
        return None
    data = root.get("Data")
    if data is not None and data.tag_id == nbt.TAG_COMPOUND:
        return world_problem(data)
    dv = root.get("DataVersion")
    return version_problem(int(dv)) if dv is not None and dv.tag_id == nbt.TAG_INT else None


@dataclass
class WorldSummary:
    path: str
    name: str
    version: str
    data_version: int
    last_played: int  # ms since epoch
    game_type: int | None
    hardcore: bool
    icon: str | None
    source: str      # e.g. "Prism: 26.3"
    modern: bool = False
    error: str | None = None
    size: int | None = None
    tags: list[str] = field(default_factory=list)


def summarize_world(path: str, source: str) -> WorldSummary:
    icon = os.path.join(path, "icon.png")
    try:
        f = nbt.NBTFile.load(os.path.join(path, "level.dat"))
        d = f.root.get("Data", nbt.Compound())
        v = d.get("Version")
        version = str(v["Name"]) if v is not None and "Name" in v else ""
        hard = d.get("difficulty_settings", {}).get("hardcore") if "difficulty_settings" in d else d.get("hardcore")
        modern = os.path.isdir(os.path.join(path, "dimensions", "minecraft", "overworld")) or \
            "singleplayer_uuid" in d
        problem = world_problem(d)
        return WorldSummary(path, str(d.get("LevelName", os.path.basename(path))), version,
                            int(d.get("DataVersion", 0)), int(d.get("LastPlayed", 0)),
                            int(d["GameType"]) if "GameType" in d else None, bool(hard),
                            icon if os.path.isfile(icon) else None, source, modern,
                            error="Unsupported version" if problem else None)
    except FileNotFoundError:
        return WorldSummary(path, os.path.basename(path), "", 0, int(os.path.getmtime(path) * 1000), None, False,
                            icon if os.path.isfile(icon) else None, source, error="level.dat is missing")
    except (nbt.NBTError, OSError, EOFError, KeyError, ValueError) as exc:
        return WorldSummary(path, os.path.basename(path), "", 0, 0, None, False,
                            icon if os.path.isfile(icon) else None, source, error=f"level.dat unreadable: {exc}")


def find_save_folders() -> list[tuple[str, str]]:
    """(source label, saves folder) for every launcher found on this computer."""
    out: list[tuple[str, str]] = []
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    home = os.path.expanduser("~")
    candidates = [("Minecraft Launcher", os.path.join(appdata, ".minecraft", "saves")),
                  ("Minecraft Launcher", os.path.join(home, ".minecraft", "saves")),
                  ("Minecraft Launcher", os.path.join(home, "Library", "Application Support", "minecraft", "saves"))]
    for label, p in candidates:
        if os.path.isdir(p):
            out.append((label, p))
    instance_roots = [
        ("Prism", os.path.join(appdata, "PrismLauncher", "instances")),
        ("MultiMC", os.path.join(appdata, "MultiMC", "instances")),
        ("PolyMC", os.path.join(appdata, "PolyMC", "instances")),
        ("ATLauncher", os.path.join(appdata, "ATLauncher", "instances")),
        ("CurseForge", os.path.join(home, "curseforge", "minecraft", "Instances")),
        ("Modrinth", os.path.join(appdata, "ModrinthApp", "profiles")),
        ("GDLauncher", os.path.join(appdata, "gdlauncher_carbon", "data", "instances")),
        ("Prism", os.path.join(home, ".local", "share", "PrismLauncher", "instances")),
    ]
    for label, root in instance_roots:
        if not os.path.isdir(root):
            continue
        for inst in sorted(os.listdir(root)):
            for sub in ("minecraft", ".minecraft", ""):
                saves = os.path.join(root, inst, sub, "saves") if sub else os.path.join(root, inst, "saves")
                if os.path.isdir(saves):
                    out.append((f"{label}: {inst}", saves))
                    break
    seen = set()
    unique = []
    for label, p in out:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen:
            seen.add(key)
            unique.append((label, p))
    return unique


def discover_worlds() -> list[WorldSummary]:
    worlds: list[WorldSummary] = []
    for label, saves in find_save_folders():
        try:
            entries = sorted(os.scandir(saves), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            if e.is_dir() and looks_like_world(e.path):
                worlds.append(summarize_world(e.path, label))
    worlds.sort(key=lambda w: w.last_played, reverse=True)
    return worlds
