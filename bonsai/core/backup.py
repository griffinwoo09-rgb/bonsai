"""Full-world zip backups, listing, retention and restore.

Every change Bonsai makes is preceded by a complete zip of the world.  Region
files (already compressed by Minecraft) are stored as-is, so a backup is about
as fast as copying the folder.  Each zip carries a small JSON comment with the
reason it was made.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass
from typing import Callable

STORE_EXT = (".mca", ".mcc", ".png", ".zip", ".jar", ".sqlite", ".gz", ".dat", ".dat_old")


def documents_dir() -> str:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", wintypes.BYTE * 8)]

            # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (wintypes.BYTE * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            ptr = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(ptr)) == 0:
                path = ptr.value
                ctypes.windll.ole32.CoTaskMemFree(ptr)
                if path and os.path.isdir(path):
                    return path
        except Exception:
            pass
    p = os.path.join(os.path.expanduser("~"), "Documents")
    return p if os.path.isdir(p) else os.path.expanduser("~")


def default_backup_root() -> str:
    return os.path.join(documents_dir(), "Bonsai Backups")


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "world"


def world_backup_dir(world_path: str, root: str | None = None) -> str:
    """Backups of one world folder.  A short hash of the full path keeps two worlds that
    share a folder name (e.g. "New World" in two instances) apart."""
    world_path = os.path.abspath(world_path).rstrip("\\/")
    tag = hashlib.sha1(os.path.normcase(world_path).encode("utf-8")).hexdigest()[:8]
    return os.path.join(root or default_backup_root(), f"{_safe(os.path.basename(world_path))} [{tag}]")


@dataclass
class BackupInfo:
    path: str
    label: str
    created: float
    size: int
    auto: bool
    world: str = ""


def _world_files(world_path: str) -> list[str]:
    files = []
    for dp, _d, fs in os.walk(world_path):
        for f in fs:
            if f == "session.lock" or f.endswith((".bonsai-tmp", ".part")):
                continue
            files.append(os.path.join(dp, f))
    return files


def zip_world(world_path: str, dest_zip: str | None = None, root: str | None = None, label: str = "Manual backup",
              auto: bool = False, progress: Callable[[int, int], None] | None = None,
              cancelled: Callable[[], bool] | None = None) -> str:
    """Zip the whole world folder (minus session.lock).  Returns the zip path."""
    world_path = os.path.abspath(world_path)
    if dest_zip is None:
        base = world_backup_dir(world_path, root)
        os.makedirs(base, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H-%M-%S")
        dest_zip = os.path.join(base, f"{stamp} {_safe(label)}.zip")
        n = 2
        while os.path.exists(dest_zip):
            dest_zip = os.path.join(base, f"{stamp} {_safe(label)} ({n}).zip")
            n += 1
    files = _world_files(world_path)
    sizes = {}
    for f in files:
        try:
            sizes[f] = os.path.getsize(f)
        except OSError:
            sizes[f] = 0
    total = sum(sizes.values())
    done = 0
    top = os.path.basename(world_path.rstrip("\\/"))
    tmp = dest_zip + ".part"
    meta = {"bonsai": 1, "label": label, "auto": auto, "created": time.time(), "world": world_path}
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as zf:
            zf.comment = json.dumps(meta).encode("utf-8")
            for f in files:
                if cancelled and cancelled():
                    raise InterruptedError("cancelled")
                arc = top + "/" + os.path.relpath(f, world_path).replace("\\", "/")
                method = zipfile.ZIP_STORED if f.lower().endswith(STORE_EXT) else zipfile.ZIP_DEFLATED
                try:
                    zf.write(f, arc, compress_type=method)
                except FileNotFoundError:
                    continue
                done += sizes.get(f, 0)
                if progress:
                    progress(done, total)
        os.replace(tmp, dest_zip)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return dest_zip


def read_meta(zip_path: str) -> dict:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            return json.loads(zf.comment.decode("utf-8")) if zf.comment else {}
    except (OSError, ValueError, zipfile.BadZipFile):
        return {}


def list_backups(world_path: str, root: str | None = None) -> list[BackupInfo]:
    return _list_dir(world_backup_dir(world_path, root))


def _list_dir(base: str) -> list[BackupInfo]:
    out: list[BackupInfo] = []
    if not os.path.isdir(base):
        return out
    for name in os.listdir(base):
        p = os.path.join(base, name)
        if not (name.lower().endswith(".zip") and os.path.isfile(p)):
            continue
        meta = read_meta(p)
        out.append(BackupInfo(p, str(meta.get("label", name[:-4])), float(meta.get("created", os.path.getmtime(p))),
                              os.path.getsize(p), bool(meta.get("auto", False)), str(meta.get("world", ""))))
    out.sort(key=lambda b: b.created, reverse=True)
    return out


def expire_auto_backups(world_path: str, days: int, root: str | None = None, now: float | None = None) -> int:
    """Delete automatic backups of one world older than ``days`` (0 = never).

    Manual backups are never removed, and neither is the newest backup of the world,
    so a world left alone for months still has one to go back to."""
    return _expire_dir(world_backup_dir(world_path, root), days, now)


def expire_all_auto_backups(days: int, root: str | None = None, now: float | None = None) -> int:
    """Run :func:`expire_auto_backups` over every world folder under the backup root."""
    root = root or default_backup_root()
    if days <= 0 or not os.path.isdir(root):
        return 0
    return sum(_expire_dir(os.path.join(root, d), days, now) for d in os.listdir(root)
               if os.path.isdir(os.path.join(root, d)))


def _expire_dir(base: str, days: int, now: float | None) -> int:
    if days <= 0:
        return 0
    cutoff = (time.time() if now is None else now) - days * 86400
    removed = 0
    for b in _list_dir(base)[1:]:  # newest first; the newest is always kept
        if b.auto and b.created < cutoff:
            try:
                os.remove(b.path)
                removed += 1
            except OSError:
                pass
    return removed


def _safe_members(zf: zipfile.ZipFile) -> tuple[list[str], str]:
    names = zf.namelist()
    for n in names:
        parts = n.replace("\\", "/").split("/")
        if ".." in parts or n.startswith(("/", "\\")) or ":" in parts[0]:
            raise ValueError(f"unsafe path in zip: {n}")
    tops = {n.split("/")[0] for n in names if n}
    top = tops.pop() if len(tops) == 1 and all("/" in n for n in names) else ""
    return names, top


def restore_zip(zip_path: str, world_path: str, staging_root: str | None = None) -> None:
    """Replace the contents of ``world_path`` with a full-world zip.

    The zip is extracted and checked first (outside the saves folder, so Minecraft
    never sees a half-restored copy); only then are the world's files swapped."""
    world_path = os.path.abspath(world_path)
    staging_root = staging_root or os.path.dirname(zip_path)
    staging = os.path.join(staging_root, f".restore-{os.getpid()}-{int(time.time())}")
    if os.path.exists(staging):
        shutil.rmtree(staging)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            _names, top = _safe_members(zf)
            bad = zf.testzip()
            if bad is not None:
                raise ValueError(f"the backup is damaged ({bad} fails its checksum)")
            zf.extractall(staging)
        src = os.path.join(staging, top) if top else staging
        if not os.path.isdir(src):
            raise ValueError("the backup is empty")
        # Remove the current contents (keep session.lock so a running game's lock file stays put).
        for entry in os.listdir(world_path):
            if entry == "session.lock":
                continue
            p = os.path.join(world_path, entry)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
        for entry in os.listdir(src):
            shutil.move(os.path.join(src, entry), os.path.join(world_path, entry))
    finally:
        if os.path.exists(staging):
            shutil.rmtree(staging, ignore_errors=True)


# --------------------------------------------------------------------------
# Per-file snapshots (used by the command-line tools and tests)
# --------------------------------------------------------------------------

MANIFEST = "bonsai-backup.json"


class BackupSession:
    """Copies each file the first time it is about to be changed or deleted."""

    def __init__(self, world_path: str, label: str, root: str | None = None):
        self.world_path = os.path.abspath(world_path)
        stamp = time.strftime("%Y-%m-%d %H-%M-%S")
        base = os.path.join(world_backup_dir(self.world_path, root), "snapshots")
        d = os.path.join(base, f"{stamp} {_safe(label)}")
        n = 2
        while os.path.exists(d):
            d = os.path.join(base, f"{stamp} {_safe(label)} ({n})")
            n += 1
        self.dir = d
        self.files_dir = os.path.join(d, "files")
        os.makedirs(self.files_dir, exist_ok=True)
        self.manifest = {"format": 1, "world": self.world_path, "label": label, "created": time.time(),
                         "complete": False, "files": {}}
        self._write_manifest()

    def _write_manifest(self) -> None:
        tmp = os.path.join(self.dir, MANIFEST + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.manifest, fh, indent=1)
        os.replace(tmp, os.path.join(self.dir, MANIFEST))

    def protect(self, path: str) -> None:
        path = os.path.abspath(path)
        rel = os.path.relpath(path, self.world_path)
        if rel.startswith(".."):
            raise ValueError(f"{path} is outside the world folder")
        key = rel.replace("\\", "/")
        if key in self.manifest["files"]:
            return
        existed = os.path.exists(path)
        if existed:
            dst = os.path.join(self.files_dir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(path, dst)
        self.manifest["files"][key] = {"existed": existed}
        self._write_manifest()

    def finish(self, summary: str = "") -> None:
        self.manifest["complete"] = True
        self.manifest["summary"] = summary
        self._write_manifest()


def restore_snapshot(backup_path: str, world_path: str | None = None) -> int:
    with open(os.path.join(backup_path, MANIFEST), "r", encoding="utf-8") as fh:
        m = json.load(fh)
    target = os.path.abspath(world_path or m["world"])
    n = 0
    for rel, info in m.get("files", {}).items():
        dst = os.path.join(target, *rel.split("/"))
        if info.get("existed"):
            src = os.path.join(backup_path, "files", *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + ".bonsai-tmp"
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
        elif os.path.exists(dst):
            os.remove(dst)
        n += 1
    return n
