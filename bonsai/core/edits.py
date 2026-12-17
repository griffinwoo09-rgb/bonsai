"""Bulk world edits: entity cleaning, biome changes, block replacement and block statistics.

Every function works on a dimension, optionally limited to a set of chunk
coordinates, and protects each file through a BackupSession before rewriting it.
"""
from __future__ import annotations

import collections
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np

from . import chunk as chunkmod
from . import legacy, nbt, region
from .backup import BackupSession
from .prune import WorldLockedError
from .world import Dimension, World

Progress = Callable[[int, int], None]
Cancelled = Callable[[], bool]


@dataclass
class EditReport:
    chunks_changed: int = 0
    files_rewritten: int = 0
    items: int = 0                    # entities removed / blocks replaced / sections changed
    problems: list[str] = field(default_factory=list)
    seconds: float = 0.0
    backup_dir: str | None = None
    stopped: bool = False


def _group(chunks: Iterable[tuple[int, int]] | None) -> dict[tuple[int, int], set[int]] | None:
    if chunks is None:
        return None
    out: dict[tuple[int, int], set[int]] = collections.defaultdict(set)
    for cx, cz in chunks:
        out[(cx >> 5, cz >> 5)].add(chunk_index(cx, cz))
    return out


def chunk_index(cx: int, cz: int) -> int:
    return (cx & 31) + (cz & 31) * 32


def _jobs(dim: Dimension, kind: str, chunks) -> list[tuple[str, list[int] | None]]:
    groups = _group(chunks)
    files = dim.region_files(kind)
    jobs = []
    for key in sorted(files):
        if groups is None:
            jobs.append((files[key], None))
        elif key in groups:
            jobs.append((files[key], sorted(groups[key])))
    return jobs


def _check_lock(world: World) -> None:
    if world.is_locked():
        raise WorldLockedError("The world is open in Minecraft. Close it (or stop the server) first.")


OLD_FORMAT = -1  # returned by an edit function for a chunk it cannot change (pre-1.18 format)
LEGACY_ENTITIES = b"\x09\x00\x08Entities"  # Level.Entities list inside pre-1.17 terrain chunks


def _run(world: World, dim: Dimension, kind: str, chunks, edit_chunk: Callable, backup: BackupSession | None,
         progress: Progress | None, cancelled: Cancelled | None, raw_filter: bytes | None = None) -> EditReport:
    """Apply ``edit_chunk(tag) -> items_changed`` to every chosen chunk and save changed files.

    ``raw_filter``: only parse chunks whose uncompressed bytes contain this pattern."""
    _check_lock(world)
    t0 = time.time()
    rep = EditReport(backup_dir=backup.dir if backup else None)
    jobs = _jobs(dim, kind, chunks)
    old_format = 0
    for n, (path, indices) in enumerate(jobs):
        if cancelled and cancelled():
            rep.stopped = True
            break
        reg = region.RegionFile(path)
        ed = region.RegionEditor(reg)
        targets = reg.indices() if indices is None else [i for i in indices if reg.has_chunk(i)]
        for i in targets:
            try:
                if raw_filter is not None:
                    raw = reg.read_chunk_bytes(i)
                    if raw_filter not in raw:
                        continue
                    tag = nbt.read_named_tag(raw)[1]
                else:
                    tag = reg.read_chunk(i)
            except (region.ChunkError, nbt.NBTError) as exc:
                cx, cz = reg.chunk_coords(i)
                rep.problems.append(f"Chunk {cx}, {cz}: skipped ({exc})")
                continue
            changed = edit_chunk(tag)
            if changed == OLD_FORMAT:
                old_format += 1
                continue
            if changed:
                ed.put(i, tag)
                rep.items += changed
                rep.chunks_changed += 1
        if ed.dirty:
            if backup:
                backup.protect(path)
            ed.save()
            rep.files_rewritten += 1
        if progress:
            progress(n + 1, len(jobs))
    rep.seconds = time.time() - t0
    if old_format:
        rep.problems.insert(0, f"{old_format} chunk(s) were skipped because they are still in the pre-1.18 format. "
                               "Load those areas once in a newer Minecraft (or optimize the world) to upgrade them.")
    if backup:
        backup.finish(f"{rep.chunks_changed} chunks changed")
    return rep


# --------------------------------------------------------------------------
# Entities
# --------------------------------------------------------------------------

def _walk_entities(entities, counter: collections.Counter) -> None:
    for e in entities:
        if e.tag_id != nbt.TAG_COMPOUND:
            continue
        counter[str(e.get("id", "?"))] += 1
        p = e.get("Passengers")
        if p is not None and p.tag_id == nbt.TAG_LIST:
            _walk_entities(p, counter)


def count_entities(dim: Dimension, chunks=None, progress: Progress | None = None,
                   cancelled: Cancelled | None = None, include_legacy: bool = True) -> collections.Counter:
    counter: collections.Counter = collections.Counter()
    jobs = _jobs(dim, "entities", chunks)
    legacy_jobs = _jobs(dim, "region", chunks) if include_legacy else []
    for n, (path, indices) in enumerate(jobs):
        if cancelled and cancelled():
            break
        reg = region.RegionFile(path)
        for i in (reg.indices() if indices is None else [i for i in indices if reg.has_chunk(i)]):
            try:
                tag = reg.read_chunk(i)
            except region.ChunkError:
                continue
            ents = tag.get("Entities")
            if ents is not None and ents.tag_id == nbt.TAG_LIST:
                _walk_entities(ents, counter)
        if progress:
            progress(n + 1, len(jobs) + len(legacy_jobs))
    for m, (path, indices) in enumerate(legacy_jobs):
        if cancelled and cancelled():
            break
        reg = region.RegionFile(path)
        for i in (reg.indices() if indices is None else [i for i in indices if reg.has_chunk(i)]):
            try:
                raw = reg.read_chunk_bytes(i)
                if LEGACY_ENTITIES not in raw:
                    continue
                tag = nbt.read_named_tag(raw)[1]
            except (region.ChunkError, nbt.NBTError):
                continue
            ents = _legacy_entities(tag)
            if ents is not None:
                _walk_entities(ents, counter)
        if progress:
            progress(len(jobs) + m + 1, len(jobs) + len(legacy_jobs))
    return counter


class _NoFinish:
    """Wraps a BackupSession so a sub-step can protect files without marking the backup complete."""

    def __init__(self, inner):
        self.inner = inner
        self.dir = inner.dir if inner else None

    def __bool__(self):
        return self.inner is not None

    def protect(self, path):
        self.inner.protect(path)

    def finish(self, summary=""):
        pass


def _legacy_entities(tag):
    level = tag.get("Level")
    if level is None or level.tag_id != nbt.TAG_COMPOUND:
        return None
    ents = level.get("Entities")
    return ents if ents is not None and ents.tag_id == nbt.TAG_LIST else None


def _is_protected_entity(e, keep_named: bool, keep_tamed: bool) -> bool:
    if keep_named and "CustomName" in e:
        return True
    if keep_tamed and ("Owner" in e or "owner" in e):
        return True
    return False


def _filter_entities(entities: nbt.List, ids: set[str], keep_named: bool, keep_tamed: bool) -> tuple[nbt.List, int]:
    kept = []
    removed = 0
    for e in entities:
        if e.tag_id == nbt.TAG_COMPOUND and str(e.get("id", "")) in ids and \
                not _is_protected_entity(e, keep_named, keep_tamed):
            removed += 1 + _count_tree(e.get("Passengers"))
            continue
        if e.tag_id == nbt.TAG_COMPOUND:
            p = e.get("Passengers")
            if p is not None and p.tag_id == nbt.TAG_LIST and len(p):
                newp, r = _filter_entities(p, ids, keep_named, keep_tamed)
                if r:
                    removed += r
                    if len(newp):
                        e["Passengers"] = newp
                    else:
                        del e["Passengers"]
        kept.append(e)
    return nbt._make_list(entities.subtype if kept else nbt.TAG_END, kept), removed


def _count_tree(p) -> int:
    if p is None or p.tag_id != nbt.TAG_LIST:
        return 0
    return sum(1 + _count_tree(e.get("Passengers")) for e in p if e.tag_id == nbt.TAG_COMPOUND)


def remove_entities(world: World, dim: Dimension, ids: Iterable[str], chunks=None, keep_named: bool = True,
                    keep_tamed: bool = True, backup: BackupSession | None = None,
                    progress: Progress | None = None, cancelled: Cancelled | None = None, include_legacy: bool = True) -> EditReport:
    ids = {chunkmod.normalize_id(i) for i in ids}

    def edit(tag) -> int:
        ents = tag.get("Entities")
        if ents is None or ents.tag_id != nbt.TAG_LIST or not len(ents):
            return 0
        new, removed = _filter_entities(ents, ids, keep_named, keep_tamed)
        if removed:
            tag["Entities"] = new
        return removed

    rep = _run(world, dim, "entities", chunks, edit, _NoFinish(backup), progress, cancelled)

    def edit_legacy(tag) -> int:
        level = tag.get("Level")
        ents = _legacy_entities(tag)
        if ents is None or not len(ents):
            return 0
        new, removed = _filter_entities(ents, ids, keep_named, keep_tamed)
        if removed:
            level["Entities"] = new
        return removed

    if include_legacy and not (cancelled and cancelled()):
        rep2 = _run(world, dim, "region", chunks, edit_legacy, _NoFinish(backup), progress, cancelled,
                    raw_filter=LEGACY_ENTITIES)
        rep.items += rep2.items
        rep.chunks_changed += rep2.chunks_changed
        rep.files_rewritten += rep2.files_rewritten
        rep.problems += rep2.problems
        rep.stopped = rep.stopped or rep2.stopped
    if backup:
        backup.finish(f"{rep.items} entities removed")
    return rep


# --------------------------------------------------------------------------
# Biomes
# --------------------------------------------------------------------------

def set_biome(world: World, dim: Dimension, chunks, biome_id: str, backup: BackupSession | None = None,
              progress: Progress | None = None, cancelled: Cancelled | None = None) -> EditReport:
    """Make every section of the chosen chunks a single biome."""
    biome_id = chunkmod.normalize_id(biome_id)

    def edit(tag) -> int:
        if legacy.chunk_format(tag) != "modern":
            return OLD_FORMAT if legacy.block_sections(tag) else 0
        n = 0
        for sec in tag.get("sections", ()):
            if "biomes" not in sec:
                continue
            bi = sec["biomes"]
            pal = bi.get("palette")
            if pal is not None and len(pal) == 1 and str(pal[0]) == biome_id and "data" not in bi:
                continue
            sec["biomes"] = nbt.Compound({"palette": nbt.List([nbt.String(biome_id)])})
            n += 1
        return n

    return _run(world, dim, "region", chunks, edit, backup, progress, cancelled)


def replace_biome(world: World, dim: Dimension, from_id: str, to_id: str, chunks=None,
                  backup: BackupSession | None = None, progress: Progress | None = None,
                  cancelled: Cancelled | None = None) -> EditReport:
    from_id, to_id = chunkmod.normalize_id(from_id), chunkmod.normalize_id(to_id)

    def edit(tag) -> int:
        if legacy.chunk_format(tag) != "modern":
            return OLD_FORMAT if legacy.block_sections(tag) else 0
        n = 0
        for sec in tag.get("sections", ()):
            got = chunkmod.section_biome_indices(sec)
            if got is None:
                continue
            pal, idx = got
            names = [str(e) for e in pal]
            if from_id not in names:
                continue
            new_names = [to_id if s == from_id else s for s in names]
            uniq = list(dict.fromkeys(new_names))
            remap = np.array([uniq.index(s) for s in new_names], dtype=np.int32)
            new_pal = nbt.List([nbt.String(s) for s in uniq])
            chunkmod.set_section_container(sec, "biomes", new_pal, remap[idx], biome=True)
            n += 1
        return n

    return _run(world, dim, "region", chunks, edit, backup, progress, cancelled)


# --------------------------------------------------------------------------
# Blocks
# --------------------------------------------------------------------------

def parse_state(text: str) -> tuple[str, dict[str, str]]:
    """'minecraft:oak_log[axis=x]' -> ('minecraft:oak_log', {'axis': 'x'})."""
    text = text.strip()
    props: dict[str, str] = {}
    if "[" in text:
        if not text.endswith("]"):
            raise ValueError("block state is missing ']'")
        text, _, rest = text.partition("[")
        for part in rest[:-1].split(","):
            if not part.strip():
                continue
            k, eq, v = part.partition("=")
            if not eq or not k.strip() or not v.strip():
                raise ValueError(f"bad property '{part}'")
            props[k.strip()] = v.strip()
    bid = chunkmod.normalize_id(text)
    if not chunkmod.valid_id(bid):
        raise ValueError(f"'{text}' is not a valid block id")
    return bid, props


def replace_blocks(world: World, dim: Dimension, from_id: str, to_state: str, chunks=None,
                   backup: BackupSession | None = None, progress: Progress | None = None,
                   cancelled: Cancelled | None = None) -> EditReport:
    """Replace every block whose id is ``from_id`` (any state) with ``to_state``.

    Block entities of replaced blocks are removed, and lighting and height maps
    are cleared so Minecraft recomputes them when the chunk loads."""
    from_id = chunkmod.normalize_id(from_id)
    to_id, to_props = parse_state(to_state)

    def edit(tag) -> int:
        if legacy.chunk_format(tag) != "modern":
            return OLD_FORMAT if legacy.block_sections(tag) else 0
        fmt = chunkmod.chunk_blockstate_format(tag)
        replaced_total = 0
        affected: dict[int, np.ndarray] = {}
        for sec in tag.get("sections", ()):
            got = chunkmod.section_block_indices(sec)
            if got is None:
                continue
            pal, idx = got
            states = [(chunkmod.entry_id(e), chunkmod.entry_props(e)) for e in pal]
            match = [i for i, (bid, _p) in enumerate(states) if bid == from_id]
            if not match:
                continue
            mask = np.isin(idx, match)
            count = int(mask.sum())
            if not count:
                continue
            target = (to_id, to_props)
            if target in states:
                t_index = states.index(target)
            else:
                states.append(target)
                t_index = len(states) - 1
            new_idx = idx.copy()
            new_idx[mask] = t_index
            chunkmod.set_section_container(sec, "block_states", chunkmod.make_palette(states, fmt), new_idx,
                                           biome=False)
            affected[int(sec["Y"])] = mask
            replaced_total += count
        if not replaced_total:
            return 0
        bes = tag.get("block_entities")
        if bes is not None and bes.tag_id == nbt.TAG_LIST and len(bes):
            kept = []
            for be in bes:
                try:
                    x, y, z = int(be["x"]) & 15, int(be["y"]), int(be["z"]) & 15
                except (KeyError, TypeError, ValueError):
                    kept.append(be)
                    continue
                m = affected.get(y >> 4)
                if m is not None and m[(y & 15) * 256 + z * 16 + x]:
                    continue
                kept.append(be)
            tag["block_entities"] = nbt._make_list(bes.subtype if kept else nbt.TAG_END, kept)
        tag.pop("Heightmaps", None)
        tag.pop("isLightOn", None)
        return replaced_total

    return _run(world, dim, "region", chunks, edit, backup, progress, cancelled)


def block_statistics(dim: Dimension, chunks=None, progress: Progress | None = None,
                     cancelled: Cancelled | None = None) -> tuple[collections.Counter, int]:
    """Count blocks by id.  Returns (counter, chunks scanned)."""
    counter: collections.Counter = collections.Counter()
    scanned = 0
    jobs = _jobs(dim, "region", chunks)
    for n, (path, indices) in enumerate(jobs):
        if cancelled and cancelled():
            break
        reg = region.RegionFile(path)
        for i in (reg.indices() if indices is None else [i for i in indices if reg.has_chunk(i)]):
            try:
                tag = reg.read_chunk(i)
            except region.ChunkError:
                continue
            scanned += 1
            for sec in legacy.block_sections(tag):
                counts = np.bincount(sec.indices(), minlength=len(sec.palette))
                for bid, c in zip(sec.palette, counts):
                    if c:
                        counter[bid] += int(c)
        if progress:
            progress(n + 1, len(jobs))
    return counter, scanned


def remove_empty_region_files(world: World, dim: Dimension, backup: BackupSession | None = None) -> int:
    """Delete region files that hold no chunks at all (Minecraft sometimes leaves them behind)."""
    _check_lock(world)
    removed = 0
    for kind in ("region", "entities", "poi"):
        for path in dim.region_files(kind).values():
            loc, size = region.read_header(path)
            if not loc.any():
                if backup:
                    backup.protect(path)
                os.remove(path)
                removed += 1
    if backup:
        backup.finish(f"Removed {removed} empty region files")
    return removed
