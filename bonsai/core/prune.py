"""World pruning.

Analysis builds a :class:`PrunePlan` without touching the world; applying the
plan deletes the chosen chunks from terrain (``region``), entity (``entities``)
and point-of-interest (``poi``) storage together and rewrites each region file
compactly so the space is really freed.  Deleted chunks regenerate from the
world seed the next time a player gets near them.
"""
from __future__ import annotations

import os
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np

from . import chunk as chunkmod
from . import nbt, region
from .backup import BackupSession
from .world import Dimension, World

KINDS = ("region", "entities", "poi")
TICKS_PER_SECOND = 20


class WorldLockedError(RuntimeError):
    pass


class PlanOutdatedError(RuntimeError):
    pass


@dataclass
class PruneOptions:
    dimensions: list[str] | None = None            # None = every dimension
    use_inhabited: bool = True
    inhabited_seconds: float = 300.0               # delete chunks players spent less time in than this
    delete_unfinished: bool = True                 # delete chunks that never finished generating
    buffer_chunks: int = 1                         # keep this many chunks around every kept chunk
    spawn_radius_chunks: int = 0                   # always keep chunks around world spawn
    player_radius_chunks: int = 0                  # always keep chunks around every player
    protect_blocks: list[str] = field(default_factory=list)   # keep chunks containing any of these ids
    protected: dict[str, set[tuple[int, int]]] = field(default_factory=dict)
    limit_to: dict[str, set[tuple[int, int]]] | None = None   # only these chunks may be deleted
    delete_orphans: bool = True                    # entity/POI data with no terrain chunk


@dataclass
class RegionAnalysis:
    rx: int
    rz: int
    path: str
    mtime: float
    size: int
    present: np.ndarray
    inhabited: np.ndarray
    status: np.ndarray
    last_update: np.ndarray
    error: np.ndarray
    protect_hit: np.ndarray
    sectors: np.ndarray
    errors: list


def analyze_region_file(path: str, protect_patterns: tuple[bytes, ...] = ()) -> RegionAnalysis:
    """Read chunk metadata of one terrain region file (runs in worker processes)."""
    st = os.stat(path)
    reg = region.RegionFile(path)
    a = RegionAnalysis(reg.rx, reg.rz, path, st.st_mtime, st.st_size,
                       np.zeros((32, 32), bool), np.zeros((32, 32), np.int64), np.full((32, 32), -1, np.int8),
                       np.zeros((32, 32), np.int64), np.zeros((32, 32), bool), np.zeros((32, 32), bool),
                       np.zeros((32, 32), np.int32), [])
    for i in reg.indices():
        z, x = divmod(i, 32)
        a.present[z, x] = True
        loc = reg.location(i)
        a.sectors[z, x] = loc.count
        try:
            ctype = reg.compression_of(i)
            if ctype is not None and ctype & region.EXTERNAL_FLAG:
                ext = reg.external_path(i)
                if os.path.exists(ext):
                    a.sectors[z, x] += (os.path.getsize(ext) + region.SECTOR - 1) // region.SECTOR
            raw = reg.read_chunk_bytes(i)
            s = chunkmod.summarize_chunk(raw)
        except (region.ChunkError, nbt.NBTError, zlib.error, ValueError, OSError) as exc:
            a.error[z, x] = True
            a.errors.append((i, str(exc)))
            continue
        a.inhabited[z, x] = s.get("InhabitedTime", 0)
        a.last_update[z, x] = s.get("LastUpdate", 0)
        a.status[z, x] = chunkmod.status_code(s.get("Status"))
        if protect_patterns and any(p in raw for p in protect_patterns):
            a.protect_hit[z, x] = True
    return a


def id_patterns(ids: Iterable[str]) -> tuple[bytes, ...]:
    """Length-prefixed NBT string patterns, so 'minecraft:chest' does not match 'minecraft:chest_minecart'."""
    out = []
    for i in ids:
        i = chunkmod.normalize_id(i)
        if not i:
            continue
        raw = nbt.encode_mutf8(i)
        out.append(len(raw).to_bytes(2, "big") + raw)
    return tuple(out)


@dataclass
class RegionPlan:
    rx: int
    rz: int
    masks: dict[str, np.ndarray] = field(default_factory=dict)      # kind -> chunks to delete
    present: dict[str, np.ndarray] = field(default_factory=dict)    # kind -> chunks present
    sectors: dict[str, np.ndarray] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)
    mtimes: dict[str, float] = field(default_factory=dict)

    def deletes(self, kind: str) -> int:
        m = self.masks.get(kind)
        return int(m.sum()) if m is not None else 0

    def size_after(self, kind: str) -> int:
        pres = self.present.get(kind)
        if pres is None:
            return 0
        keep = pres & ~self.masks.get(kind, np.zeros_like(pres))
        if not keep.any():
            return 0
        return region.HEADER_BYTES + int(self.sectors[kind][keep].sum()) * region.SECTOR


@dataclass
class DimensionPlan:
    dim_id: str
    label: str
    folder: str
    regions: dict[tuple[int, int], RegionPlan] = field(default_factory=dict)
    unreadable: list[tuple[int, int, str]] = field(default_factory=list)

    def chunk_count(self, kind: str = "region") -> int:
        return sum(int(r.present[kind].sum()) for r in self.regions.values() if kind in r.present)

    def delete_count(self, kind: str = "region") -> int:
        return sum(r.deletes(kind) for r in self.regions.values())

    def bytes_before(self) -> int:
        return sum(sum(r.sizes.values()) for r in self.regions.values())

    def bytes_after(self) -> int:
        return sum(r.size_after(k) for r in self.regions.values() for k in r.present)

    def delete_set(self, kind: str = "region") -> set[tuple[int, int]]:
        out = set()
        for (rx, rz), r in self.regions.items():
            m = r.masks.get(kind)
            if m is None:
                continue
            for z, x in zip(*np.nonzero(m)):
                out.add((rx * 32 + int(x), rz * 32 + int(z)))
        return out


@dataclass
class PrunePlan:
    world_path: str
    dims: list[DimensionPlan]
    description: str = ""
    created: float = field(default_factory=time.time)

    def delete_count(self) -> int:
        return sum(d.delete_count("region") for d in self.dims)

    def total_deletes(self) -> int:
        return sum(d.delete_count(k) for d in self.dims for k in KINDS)

    def bytes_before(self) -> int:
        return sum(d.bytes_before() for d in self.dims)

    def bytes_after(self) -> int:
        return sum(d.bytes_after() for d in self.dims)


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------

def _square(mask_set: set[tuple[int, int]], cx: int, cz: int, r: int) -> None:
    for dz in range(-r, r + 1):
        for dx in range(-r, r + 1):
            mask_set.add((cx + dx, cz + dz))


def protected_chunks(world: World, dim: Dimension, options: PruneOptions) -> set[tuple[int, int]]:
    out = set(options.protected.get(dim.id, ()))
    if options.spawn_radius_chunks > 0:
        sp = world.spawn()
        if sp and sp[0] == dim.id:
            _square(out, sp[1] >> 4, sp[3] >> 4, options.spawn_radius_chunks)
    if options.player_radius_chunks > 0:
        for p in player_positions(world):
            if p[0] == dim.id:
                _square(out, int(p[1]) >> 4, int(p[3]) >> 4, options.player_radius_chunks)
    return out


def player_positions(world: World) -> list[tuple[str, float, float, float]]:
    out = []
    for ref in world.players():
        try:
            tag = world.data["Player"] if ref.in_level_dat else nbt.NBTFile.load(ref.path).root
        except (nbt.NBTError, OSError, KeyError, EOFError):
            continue
        pos = tag.get("Pos")
        if pos is None or len(pos) != 3:
            continue
        dim = tag.get("Dimension", "minecraft:overworld")
        dim = str(dim) if getattr(dim, "tag_id", None) == nbt.TAG_STRING else \
            {0: "minecraft:overworld", -1: "minecraft:the_nether", 1: "minecraft:the_end"}.get(int(dim), "minecraft:overworld")
        out.append((dim, float(pos[0]), float(pos[1]), float(pos[2])))
    return out


def _mask_from_set(chunks: set[tuple[int, int]], rx: int, rz: int) -> np.ndarray:
    m = np.zeros((32, 32), bool)
    x0, z0 = rx * 32, rz * 32
    for cx, cz in chunks:
        if x0 <= cx < x0 + 32 and z0 <= cz < z0 + 32:
            m[cz - z0, cx - x0] = True
    return m


def _sets_by_region(chunks: set[tuple[int, int]]) -> dict[tuple[int, int], np.ndarray]:
    out: dict[tuple[int, int], np.ndarray] = {}
    for cx, cz in chunks:
        key = (cx >> 5, cz >> 5)
        m = out.get(key)
        if m is None:
            m = out[key] = np.zeros((32, 32), bool)
        m[cz & 31, cx & 31] = True
    return out


def dilate(masks: dict[tuple[int, int], np.ndarray], r: int) -> dict[tuple[int, int], np.ndarray]:
    """Grow True cells by ``r`` chunks (square), crossing region borders."""
    if r <= 0:
        return {k: v.copy() for k, v in masks.items()}
    r = min(r, 32)
    out: dict[tuple[int, int], np.ndarray] = {}
    keys = set()
    for (rx, rz), m in masks.items():
        if m.any():
            for dz in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    keys.add((rx + dx, rz + dz))
    for (rx, rz) in keys:
        big = np.zeros((96, 96), bool)
        for dz in (-1, 0, 1):
            for dx in (-1, 0, 1):
                m = masks.get((rx + dx, rz + dz))
                if m is not None:
                    big[(dz + 1) * 32:(dz + 2) * 32, (dx + 1) * 32:(dx + 2) * 32] = m
        # separable square dilation
        acc = big.copy()
        for s in range(1, r + 1):
            acc[s:, :] |= big[:-s, :]
            acc[:-s, :] |= big[s:, :]
        big2 = acc.copy()
        for s in range(1, r + 1):
            big2[:, s:] |= acc[:, :-s]
            big2[:, :-s] |= acc[:, s:]
        out[(rx, rz)] = big2[32:64, 32:64]
    return out


def _header_info(path: str) -> tuple[np.ndarray, np.ndarray, int, float]:
    loc, size = region.read_header(path)
    present = (loc != 0).reshape(32, 32)
    sectors = (loc & 0xFF).astype(np.int32).reshape(32, 32)
    return present, sectors, size, os.path.getmtime(path)


def analyze_dimension(world: World, dim: Dimension, options: PruneOptions,
                      map_fn: Callable = map, progress: Callable[[int, int], None] | None = None,
                      cancelled: Callable[[], bool] | None = None) -> DimensionPlan:
    plan = DimensionPlan(dim.id, dim.label, dim.folder)
    files = dim.region_files("region")
    patterns = id_patterns(options.protect_blocks)
    analyses: dict[tuple[int, int], RegionAnalysis] = {}
    paths = list(files.values())
    total = len(paths)
    for n, a in enumerate(map_fn(analyze_region_file, paths, [patterns] * total)):
        analyses[(a.rx, a.rz)] = a
        if progress:
            progress(n + 1, total)
        if cancelled and cancelled():
            raise InterruptedError("cancelled")

    ticks = int(options.inhabited_seconds * TICKS_PER_SECOND)
    protected = _sets_by_region(protected_chunks(world, dim, options))
    limit = None
    if options.limit_to is not None:
        limit = _sets_by_region(set(options.limit_to.get(dim.id, ())))

    cand: dict[tuple[int, int], np.ndarray] = {}
    keep: dict[tuple[int, int], np.ndarray] = {}
    for key, a in analyses.items():
        c = np.zeros((32, 32), bool)
        ok = a.present & ~a.error
        if options.use_inhabited:
            c |= ok & (a.inhabited < ticks)
        if options.delete_unfinished:
            c |= ok & (a.status >= 0) & (a.status != chunkmod.STATUS_FULL)
        k = a.present & ~c
        k |= a.present & a.protect_hit
        k |= a.present & a.error
        cand[key] = c
        keep[key] = k
        for i, msg in a.errors:
            cx, cz = a.rx * 32 + (i & 31), a.rz * 32 + (i >> 5)
            plan.unreadable.append((cx, cz, msg))
    for key, m in protected.items():
        keep[key] = keep.get(key, np.zeros((32, 32), bool)) | m
    grown = dilate(keep, options.buffer_chunks)

    terrain_delete: dict[tuple[int, int], np.ndarray] = {}
    for key, a in analyses.items():
        d = cand[key] & ~grown.get(key, np.zeros((32, 32), bool)) & a.present
        if limit is not None:
            d &= limit.get(key, np.zeros((32, 32), bool))
        terrain_delete[key] = d
        rp = plan.regions.setdefault(key, RegionPlan(*key))
        rp.masks["region"] = d
        rp.present["region"] = a.present
        rp.sectors["region"] = a.sectors
        rp.sizes["region"] = a.size
        rp.mtimes["region"] = a.mtime

    for kind in ("entities", "poi"):
        for key, path in dim.region_files(kind).items():
            present, sectors, size, mtime = _header_info(path)
            d = present & terrain_delete.get(key, np.zeros((32, 32), bool))
            if options.delete_orphans:
                terrain_present = analyses[key].present if key in analyses else np.zeros((32, 32), bool)
                orphan = present & ~terrain_present
                orphan &= ~protected.get(key, np.zeros((32, 32), bool))
                if limit is not None:
                    orphan &= limit.get(key, np.zeros((32, 32), bool))
                d |= orphan
            rp = plan.regions.setdefault(key, RegionPlan(*key))
            rp.masks[kind] = d
            rp.present[kind] = present
            rp.sectors[kind] = sectors
            rp.sizes[kind] = size
            rp.mtimes[kind] = mtime
    return plan


def analyze(world: World, options: PruneOptions, map_fn: Callable = map,
            progress: Callable[[str, int, int], None] | None = None,
            cancelled: Callable[[], bool] | None = None) -> PrunePlan:
    dims = [d for d in world.dimensions if options.dimensions is None or d.id in options.dimensions]
    plans = []
    for d in dims:
        cb = (lambda n, t, label=d.label: progress(label, n, t)) if progress else None
        plans.append(analyze_dimension(world, d, options, map_fn, cb, cancelled))
    parts = []
    if options.use_inhabited:
        parts.append(f"visited < {options.inhabited_seconds:g}s")
    if options.delete_unfinished:
        parts.append("unfinished chunks")
    return PrunePlan(world.path, plans, "Prune: " + " or ".join(parts) if parts else "Prune")


def plan_selection(world: World, dim: Dimension, chunks: set[tuple[int, int]], keep_only: bool = False,
                   buffer_chunks: int = 0) -> PrunePlan:
    """Plan deleting exactly ``chunks`` (or, with keep_only, everything except them)."""
    plan = DimensionPlan(dim.id, dim.label, dim.folder)
    sel = _sets_by_region(set(chunks))
    if keep_only and buffer_chunks:
        sel = dilate(sel, buffer_chunks)
    for kind in KINDS:
        for key, path in dim.region_files(kind).items():
            present, sectors, size, mtime = _header_info(path)
            m = sel.get(key, np.zeros((32, 32), bool))
            d = present & (~m if keep_only else m)
            rp = plan.regions.setdefault(key, RegionPlan(*key))
            rp.masks[kind] = d
            rp.present[kind] = present
            rp.sectors[kind] = sectors
            rp.sizes[kind] = size
            rp.mtimes[kind] = mtime
    desc = "Keep only selected chunks" if keep_only else "Delete selected chunks"
    return PrunePlan(world.path, [plan], f"{desc} ({dim.label})")


# --------------------------------------------------------------------------
# Applying
# --------------------------------------------------------------------------

@dataclass
class PruneReport:
    chunks_deleted: dict[str, int] = field(default_factory=lambda: {k: 0 for k in KINDS})
    files_rewritten: int = 0
    files_removed: int = 0
    bytes_before: int = 0
    bytes_after: int = 0
    seconds: float = 0.0
    backup_dir: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def bytes_freed(self) -> int:
        return self.bytes_before - self.bytes_after


def apply_plan(world: World, plan: PrunePlan, backup: BackupSession | None,
               progress: Callable[[int, int], None] | None = None,
               cancelled: Callable[[], bool] | None = None) -> PruneReport:
    if world.is_locked():
        raise WorldLockedError("The world is open in Minecraft. Close it (or stop the server) first.")
    t0 = time.time()
    report = PruneReport(backup_dir=backup.dir if backup else None)
    jobs = []
    for dp in plan.dims:
        for key, rp in dp.regions.items():
            for kind in KINDS:
                m = rp.masks.get(kind)
                if m is not None and m.any():
                    path = os.path.join(dp.folder, kind, region.region_name(*key))
                    jobs.append((path, kind, m, rp.mtimes.get(kind)))
    # Refuse if anything changed since the analysis (e.g. the game was played meanwhile).
    for path, _kind, _m, mtime in jobs:
        if not os.path.exists(path) or (mtime is not None and abs(os.path.getmtime(path) - mtime) > 1e-6):
            raise PlanOutdatedError(f"{os.path.relpath(path, world.path)} changed after the analysis. "
                                    "Run the analysis again.")
    total = len(jobs)
    for n, (path, kind, mask, _mtime) in enumerate(jobs):
        if cancelled and cancelled():
            report.problems.append("Stopped before finishing; files already processed stay pruned.")
            break
        reg = region.RegionFile(path)
        indices = [int(z) * 32 + int(x) for z, x in zip(*np.nonzero(mask))]
        if backup:
            backup.protect(path)
            for i in indices:
                ct = reg.compression_of(i)
                if ct is not None and ct & region.EXTERNAL_FLAG:
                    backup.protect(reg.external_path(i))
        before = len(reg.data)
        ed = region.RegionEditor(reg)
        for i in indices:
            ed.delete(i)
        expected_left = ed.remaining_count()
        after = ed.save()
        # Verify what was written.
        if after:
            check = region.RegionFile(path)
            left = set(check.indices())
            if left & set(indices) or len(left) != expected_left:
                report.problems.append(f"Verification failed for {os.path.relpath(path, world.path)}")
            report.files_rewritten += 1
        else:
            report.files_removed += 1
        report.chunks_deleted[kind] += len(indices)
        report.bytes_before += before
        report.bytes_after += after
        if progress:
            progress(n + 1, total)
    report.seconds = time.time() - t0
    if backup:
        backup.finish(f"Deleted {report.chunks_deleted['region']} terrain chunks")
    return report
