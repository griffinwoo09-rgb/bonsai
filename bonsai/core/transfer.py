"""Copy chunks from one world into another, at the same coordinates and in the same dimension.

shortcut: chunks can't be moved elsewhere, upgrade when positions inside chunks, entities,
structures and points of interest are all rewritten.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable

from . import chunk as chunkmod
from . import edits, nbt, prune, region
from .world import World


class TransferError(RuntimeError):
    pass


@dataclass(frozen=True)
class Clip:
    world_path: str
    world_name: str
    dim_id: str
    dim_label: str
    chunks: frozenset[tuple[int, int]]


@dataclass
class TransferReport:
    copied: int = 0
    problems: list[str] = field(default_factory=list)


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def why_not(target: World, clip: Clip) -> str | None:
    """Quick checks, before anything is read."""
    if _same(target.path, clip.world_path):
        return "These chunks came from this world. Open another world to paste them."
    if not os.path.isdir(clip.world_path):
        return f"“{clip.world_name}” is no longer where it was."
    if target.dimension(clip.dim_id) is None:
        return f"This world has no {clip.dim_label} yet. Visit it once in Minecraft first."
    return None


def _write(path: str, put: dict[int, bytes], delete: list[int]) -> None:
    if not os.path.exists(path):
        if not put:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        nbt.atomic_write(path, bytes(region.HEADER_BYTES))
    ed = region.RegionEditor(path)
    for i in delete:
        ed.delete(i)
    for i, raw in put.items():
        ed.put(i, raw)
    if not ed.dirty:
        return
    if ed.save():
        check = region.RegionFile(path)
        if any(check.read_chunk_bytes(i) != raw for i, raw in put.items()) or any(check.has_chunk(i) for i in delete):
            raise TransferError(f"{os.path.basename(path)} did not read back correctly")


def paste(target: World, clip: Clip, progress: Callable[[int, int], None] | None = None,
          cancelled: Callable[[], bool] | None = None) -> TransferReport:
    """Replace terrain, entities and points of interest of the clip's chunks.  The caller makes the backup."""
    problem = why_not(target, clip)
    if problem:
        raise TransferError(problem)
    source = World(clip.world_path)
    for w in (source, target):
        if w.is_locked():
            raise prune.WorldLockedError(f"“{w.name}” is open in Minecraft. Leave it first, then try again.")
    src, dst = source.dimension(clip.dim_id), target.dimension(clip.dim_id)
    if src is None:
        raise TransferError(f"“{clip.world_name}” no longer has {clip.dim_label}.")
    src_files = {kind: src.region_files(kind) for kind in prune.KINDS}
    groups = {k: v for k, v in edits._group(clip.chunks).items() if k in src_files["region"]}
    total = len(groups) * 2
    rep = TransferReport()

    # Read everything first, so a chunk that can't be used stops the paste before anything is written.
    usable: dict[tuple[int, int], list[int]] = {}
    for n, (key, indices) in enumerate(groups.items(), start=1):
        reg = region.RegionFile(src_files["region"][key])
        usable[key] = []
        for i in sorted(indices):
            if not reg.has_chunk(i):
                continue
            try:
                version = int(chunkmod.summarize_chunk(reg.read_chunk_bytes(i)).get("DataVersion", 0))
            except (region.ChunkError, nbt.NBTError, ValueError) as exc:
                cx, cz = reg.chunk_coords(i)
                rep.problems.append(f"Chunk {cx}, {cz} was skipped: {exc}")
                continue
            if version > target.data_version:
                raise TransferError(f"“{clip.world_name}” was saved by a newer Minecraft than this world. Open this "
                                    "world in that version first, then paste.")
            usable[key].append(i)
        if progress:
            progress(n, total)
        if cancelled and cancelled():
            raise InterruptedError("cancelled")

    for n, (key, indices) in enumerate(usable.items(), start=1):
        if cancelled and cancelled():
            rep.problems.append("Stopped early. Chunks copied so far were kept.")
            break
        try:
            for kind in prune.KINDS:
                path = src_files[kind].get(key)
                reg = region.RegionFile(path) if path else None
                put, delete = {}, []
                for i in indices:
                    if reg is None or not reg.has_chunk(i):
                        delete.append(i)
                        continue
                    try:
                        put[i] = reg.read_chunk_bytes(i)
                    except region.ChunkError as exc:
                        if kind == "region":
                            raise
                        cx, cz = reg.chunk_coords(i)
                        rep.problems.append(f"Chunk {cx}, {cz} was copied without its {kind} data: {exc}")
                        delete.append(i)
                _write(os.path.join(dst.dir(kind), region.region_name(*key)), put, delete)
        except (OSError, region.ChunkError, TransferError) as exc:
            rep.problems.append(f"The paste stopped at region {key[0]}, {key[1]}: {exc}. "
                                "Restore the backup to undo the part already copied.")
            break
        rep.copied += len(indices)
        if progress:
            progress(len(groups) + n, total)
    return rep
