"""Find Minecraft installations (game folders with a saves folder) and their versions.

Each :class:`Installation` is one place worlds live: a launcher instance, a
profile's game directory, or a folder the user added.  Game folders that hold
worlds from several Minecraft versions (the official launcher's shared
``.minecraft``) are split into one entry per version.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

from . import nbt
from .world import looks_like_world


@dataclass
class WorldEntry:
    path: str
    name: str
    version: str
    data_version: int
    last_played: int          # ms since epoch
    game_type: int | None
    hardcore: bool
    icon: str | None
    error: str | None = None


@dataclass
class Installation:
    launcher: str             # "Minecraft Launcher", "Prism", ...
    name: str                 # instance / profile name
    version: str              # game version ("" if unknown)
    saves: str
    custom: bool = False
    worlds: list[WorldEntry] = field(default_factory=list)

    @property
    def key(self) -> str:
        return os.path.normcase(os.path.abspath(self.saves)) + "|" + self.version

    @property
    def last_played(self) -> int:
        return max((w.last_played for w in self.worlds), default=0)

    @property
    def label(self) -> str:
        ver = self.version or "unknown version"
        if self.name and self.name not in (self.version, self.launcher):
            return f"{ver}  —  {self.launcher}: {self.name}"
        return f"{ver}  —  {self.launcher}"


def read_world_entry(path: str) -> WorldEntry:
    icon = os.path.join(path, "icon.png")
    icon = icon if os.path.isfile(icon) else None
    name = os.path.basename(path)
    try:
        f = nbt.NBTFile.load(os.path.join(path, "level.dat"))
        d = f.root.get("Data", nbt.Compound())
        v = d.get("Version")
        version = str(v["Name"]) if v is not None and v.tag_id == nbt.TAG_COMPOUND and "Name" in v else ""
        ds = d.get("difficulty_settings")
        hard = ds.get("hardcore") if ds is not None and ds.tag_id == nbt.TAG_COMPOUND else d.get("hardcore")
        return WorldEntry(path, str(d.get("LevelName", name)) or name, version, int(d.get("DataVersion", 0)),
                          int(d.get("LastPlayed", 0)), int(d["GameType"]) if "GameType" in d else None,
                          bool(hard), icon)
    except FileNotFoundError:
        return WorldEntry(path, name, "", 0, int(os.path.getmtime(path) * 1000), None, False, icon,
                          "level.dat is missing")
    except Exception as exc:  # unreadable level.dat must not hide the world
        return WorldEntry(path, name, "", 0, int(os.path.getmtime(path) * 1000), None, False, icon,
                          f"level.dat unreadable ({exc})")


def scan_saves(saves: str) -> list[WorldEntry]:
    out = []
    try:
        entries = list(os.scandir(saves))
    except OSError:
        return out
    for e in entries:
        if e.is_dir() and looks_like_world(e.path):
            out.append(read_world_entry(e.path))
    out.sort(key=lambda w: w.last_played, reverse=True)
    return out


def _json(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _appdata() -> str:
    return os.environ.get("APPDATA") or os.path.expanduser("~/.config")


def _localappdata() -> str:
    return os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/share")


def vanilla_game_dirs() -> list[tuple[str, str]]:
    """(label, game dir) for the official launcher, its profiles' custom game directories and
    launchers that share .minecraft (TLauncher, SKLauncher, Lunar ...)."""
    home = os.path.expanduser("~")
    roots = [os.path.join(_appdata(), ".minecraft"),
             os.path.join(_localappdata(), "Packages", "Microsoft.4297127D64EC6_8wekyb3d8bbwe", "LocalCache",
                          "Roaming", ".minecraft"),
             os.path.join(home, ".minecraft"),
             os.path.join(home, "Library", "Application Support", "minecraft")]
    out: list[tuple[str, str]] = []
    for r in roots:
        if os.path.isdir(r):
            out.append(("Minecraft Launcher", r))
        for prof_file in ("launcher_profiles.json", "launcher_profiles_microsoft_store.json"):
            data = _json(os.path.join(r, prof_file))
            if not isinstance(data, dict):
                continue
            for prof in (data.get("profiles") or {}).values():
                if isinstance(prof, dict) and prof.get("gameDir"):
                    gd = os.path.expandvars(os.path.expanduser(str(prof["gameDir"])))
                    if os.path.isdir(gd):
                        out.append((f"Minecraft Launcher ({prof.get('name') or 'profile'})", gd))
    return out


def _mmc_instances(label: str, root: str) -> list[Installation]:
    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for inst in names:
        base = os.path.join(root, inst)
        saves = None
        for sub in ("minecraft", ".minecraft"):
            p = os.path.join(base, sub, "saves")
            if os.path.isdir(p):
                saves = p
                break
        if saves is None:
            continue
        version = ""
        pack = _json(os.path.join(base, "mmc-pack.json"))
        if isinstance(pack, dict):
            for comp in pack.get("components", []):
                if isinstance(comp, dict) and comp.get("uid") == "net.minecraft":
                    version = str(comp.get("version", ""))
        name = inst
        try:
            with open(os.path.join(base, "instance.cfg"), "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("name="):
                        name = line[5:].strip() or inst
        except OSError:
            pass
        out.append(Installation(label, name, version, saves))
    return out


def _simple_instances(label: str, root: str, version_reader) -> list[Installation]:
    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for inst in names:
        base = os.path.join(root, inst)
        for saves in (os.path.join(base, "saves"), os.path.join(base, "instance", "saves"),
                      os.path.join(base, ".minecraft", "saves")):
            if os.path.isdir(saves):
                out.append(Installation(label, inst, version_reader(base) or "", saves))
                break
    return out


def _cf_version(base: str) -> str:
    d = _json(os.path.join(base, "minecraftinstance.json"))
    return str(d.get("gameVersion", "")) if isinstance(d, dict) else ""


def _modrinth_version(base: str) -> str:
    d = _json(os.path.join(base, "profile.json"))
    if isinstance(d, dict):
        meta = d.get("metadata") or d
        return str(meta.get("game_version", ""))
    return ""


def _at_version(base: str) -> str:
    d = _json(os.path.join(base, "instance.json"))
    if isinstance(d, dict):
        return str(d.get("id") or d.get("minecraftVersion") or "")
    return ""


def _gd_version(base: str) -> str:
    d = _json(os.path.join(base, "instance.json"))
    if isinstance(d, dict):
        gc = d.get("game_configuration") or {}
        ver = gc.get("version") or {}
        if isinstance(ver, dict):
            std = ver.get("Standard") or ver.get("standard") or {}
            if isinstance(std, dict):
                return str(std.get("release", ""))
    return ""


def resolve_saves(folder: str) -> str | None:
    """Accept a saves folder, a game folder (with saves/) or an instance folder."""
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        return None
    for cand in (folder, os.path.join(folder, "saves"), os.path.join(folder, "minecraft", "saves"),
                 os.path.join(folder, ".minecraft", "saves")):
        if os.path.isdir(cand):
            try:
                if any(looks_like_world(e.path) for e in os.scandir(cand) if e.is_dir()):
                    return cand
            except OSError:
                continue
            if cand != folder:
                return cand
    return None


def _split_by_version(inst: Installation) -> list[Installation]:
    """Shared game folders hold several versions' worlds: one entry per version."""
    groups: dict[str, list[WorldEntry]] = {}
    for w in inst.worlds:
        groups.setdefault(w.version or "unknown", []).append(w)
    if len(groups) <= 1:
        if not inst.version and inst.worlds:
            inst.version = inst.worlds[0].version
        return [inst]
    out = []
    for ver, worlds in groups.items():
        out.append(Installation(inst.launcher, inst.name, "" if ver == "unknown" else ver, inst.saves, inst.custom,
                                worlds))
    return out


def find_installations(custom_folders: list[str] | None = None) -> list[Installation]:
    appdata, home = _appdata(), os.path.expanduser("~")
    found: list[Installation] = []
    shared: list[Installation] = []
    for label, gd in vanilla_game_dirs():
        saves = os.path.join(gd, "saves")
        if os.path.isdir(saves):
            shared.append(Installation(label, "", "", saves))
    for label, root in (("Prism", os.path.join(appdata, "PrismLauncher", "instances")),
                        ("Prism", os.path.join(home, ".local", "share", "PrismLauncher", "instances")),
                        ("MultiMC", os.path.join(appdata, "MultiMC", "instances")),
                        ("PolyMC", os.path.join(appdata, "PolyMC", "instances"))):
        if os.path.isdir(root):
            found += _mmc_instances(label, root)
    for label, root, reader in (
            ("CurseForge", os.path.join(home, "curseforge", "minecraft", "Instances"), _cf_version),
            ("Modrinth", os.path.join(appdata, "ModrinthApp", "profiles"), _modrinth_version),
            ("Modrinth", os.path.join(appdata, "com.modrinth.theseus", "profiles"), _modrinth_version),
            ("ATLauncher", os.path.join(appdata, "ATLauncher", "instances"), _at_version),
            ("GDLauncher", os.path.join(appdata, "gdlauncher_carbon", "data", "instances"), _gd_version),
            ("GDLauncher", os.path.join(appdata, "gdlauncher_next", "instances"), _gd_version)):
        if os.path.isdir(root):
            found += _simple_instances(label, root, reader)
    for folder in custom_folders or []:
        saves = resolve_saves(folder)
        if saves:
            shared.append(Installation("Folder", os.path.basename(os.path.dirname(saves)) or saves, "", saves, True))
    out: list[Installation] = []
    seen: set[str] = set()
    for inst in found + shared:
        norm = os.path.normcase(os.path.abspath(inst.saves))
        if norm in seen:
            continue
        seen.add(norm)
        inst.worlds = scan_saves(inst.saves)
        if inst in shared:
            out += _split_by_version(inst)
        else:
            if not inst.version and inst.worlds:
                inst.version = inst.worlds[0].version
            out.append(inst)
    out.sort(key=lambda i: i.last_played, reverse=True)
    return out


_VER_RE = re.compile(r"\d+")


def version_sort_key(v: str):
    return [int(x) for x in _VER_RE.findall(v)] or [0]
