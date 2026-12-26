"""Read-only world check: damaged chunks, leftovers and entity pile-ups."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import collections

import numpy as np

from . import edits, nbt, prune, region
from .world import Dimension, World

CROWDED = 200  # entities in one chunk; ordinary farms and villages stay well below


@dataclass
class Finding:
    kind: str                 # "unreadable" | "unreadable_entities" | "orphans" | "empty" | "crowded"
    dim_id: str
    dim_label: str
    count: int
    chunks: set[tuple[int, int]] = field(default_factory=set)
    detail: str = ""


def scan_chunks(path: str, kind: str) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, int]]]:
    """(unreadable chunks with their error, chunks with entities and how many).  Runs in worker processes."""
    reg = region.RegionFile(path)
    bad, crowds = [], []
    for i in reg.indices():
        cx, cz = reg.chunk_coords(i)
        try:
            raw = reg.read_chunk_bytes(i)
            if kind == "region" and edits.LEGACY_ENTITIES not in raw:
                prune.chunkmod.summarize_chunk(raw)
                continue
            tag = nbt.read_named_tag(raw)[1]
        except (region.ChunkError, nbt.NBTError, ValueError) as exc:
            bad.append((cx, cz, str(exc)))
            continue
        ents = edits._legacy_entities(tag) if kind == "region" else tag.get("Entities")
        if ents is not None and ents.tag_id == nbt.TAG_LIST:
            counter: collections.Counter = collections.Counter()
            edits._walk_entities(ents, counter)
            if counter:
                crowds.append((cx, cz, sum(counter.values())))
    return bad, crowds


def _present(path: str) -> np.ndarray:
    return region.read_header(path)[0].reshape(32, 32) != 0


def _coords(key: tuple[int, int], mask: np.ndarray) -> set[tuple[int, int]]:
    return {(key[0] * 32 + int(x), key[1] * 32 + int(z)) for z, x in zip(*np.nonzero(mask))}


def check_dimension(dim: Dimension, map_fn: Callable = map, step: Callable[[], None] = lambda: None) -> list[Finding]:
    files = {kind: dim.region_files(kind) for kind in prune.KINDS}
    present = {kind: {k: _present(p) for k, p in files[kind].items()} for kind in prune.KINDS}
    out: list[Finding] = []

    def add(kind, chunks, detail="", count=None):
        if chunks or count:
            out.append(Finding(kind, dim.id, dim.label, len(chunks) if count is None else count, set(chunks), detail))

    jobs = [(p, kind) for kind in ("region", "entities") for p in files[kind].values()]
    bad: dict[str, dict] = {"region": {}, "entities": {}}
    totals: collections.Counter = collections.Counter()
    for (_path, kind), (errors, crowds) in zip(jobs, map_fn(scan_chunks, *zip(*jobs)) if jobs else ()):
        bad[kind].update({(cx, cz): msg for cx, cz, msg in errors})
        for cx, cz, n in crowds:
            totals[(cx, cz)] += n
        step()
    for kind, name in (("region", "unreadable"), ("entities", "unreadable_entities")):
        add(name, set(bad[kind]), next(iter(bad[kind].values()), ""))
    crowded = {c: n for c, n in totals.items() if n >= CROWDED}
    if crowded:
        (cx, cz), n = max(crowded.items(), key=lambda kv: kv[1])
        add("crowded", set(crowded), f"The fullest has {n:,} entities, near x {cx * 16 + 8}, z {cz * 16 + 8}.")
    orphans: set = set()
    nothing = np.zeros((32, 32), bool)
    for kind in ("entities", "poi"):
        for key, m in present[kind].items():
            orphans |= _coords(key, m & ~present["region"].get(key, nothing))
    add("orphans", orphans)
    add("empty", set(), count=sum(not m.any() for ms in present.values() for m in ms.values()))
    return out


def check_world(world: World, map_fn: Callable = map, progress: Callable[[int, int], None] | None = None,
                cancelled: Callable[[], bool] | None = None) -> list[Finding]:
    total = sum(len(d.region_files(k)) for d in world.dimensions for k in ("region", "entities"))
    done = 0

    def step():
        nonlocal done
        done += 1
        if progress:
            progress(done, total)
        if cancelled and cancelled():
            raise InterruptedError("cancelled")

    return [f for d in world.dimensions for f in check_dimension(d, map_fn, step)]


FIX_KINDS = {"unreadable": ("region", "entities", "poi"), "unreadable_entities": ("entities",),
             "orphans": ("entities", "poi")}


def fix(world: World, finding: Finding, progress: Callable[[int, int], None] | None = None,
        cancelled: Callable[[], bool] | None = None) -> list[str]:
    """Delete what a finding points at.  Returns problems.  The caller makes the backup."""
    dim = world.dimension(finding.dim_id)
    if finding.kind == "empty":
        edits.remove_empty_region_files(world, dim)
        return []
    plan = prune.plan_selection(world, dim, finding.chunks)
    for rp in plan.dims[0].regions.values():
        for kind in prune.KINDS:
            if kind not in FIX_KINDS[finding.kind]:
                rp.masks.pop(kind, None)
    return prune.apply_plan(world, plan, None, progress=progress, cancelled=cancelled).problems
