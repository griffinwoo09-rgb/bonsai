"""Read-only self test, used to verify a packaged build:  Bonsai.exe --self-test <world> <report.json>

It never writes to the world.  It checks that every chunk reads and re-encodes
byte-for-byte, that worker processes start (map rendering and prune analysis),
and reports timings.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback


def run(world_path: str, report_path: str) -> int:
    report: dict = {"world": world_path, "ok": False, "checks": {}, "python": sys.version, "frozen":
                    bool(getattr(sys, "frozen", False))}
    try:
        from . import __version__
        from .core import nbt, prune, region, render, world
        from .gui.util import pool_map, process_pool, shutdown_pool

        report["bonsai"] = __version__
        t0 = time.time()
        w = world.World(world_path)
        report["checks"]["version"] = w.version_name
        report["checks"]["layout"] = w.layout
        report["checks"]["dimensions"] = [d.id for d in w.dimensions]
        n = bad = 0
        for dim in w.dimensions:
            for kind in ("region", "entities", "poi"):
                for f in dim.region_files(kind).values():
                    r = region.RegionFile(f)
                    for i in r.indices():
                        raw = r.read_chunk_bytes(i)
                        name, tag, _ = nbt.read_named_tag(raw)
                        if nbt.write_named_tag(tag, name) != raw:
                            bad += 1
                        n += 1
        report["checks"]["chunks_roundtrip"] = {"chunks": n, "mismatches": bad, "seconds": round(time.time() - t0, 2)}
        t1 = time.time()
        files = []
        for dim in w.dimensions:
            files += list(dim.region_files().values())
        renders = list(pool_map(render.render_region, files[:4], [None] * min(4, len(files))))
        report["checks"]["render_workers"] = {"regions": len(renders),
                                              "chunks_drawn": int(sum(r.present.sum() for r in renders)),
                                              "seconds": round(time.time() - t1, 2),
                                              "executor": type(process_pool()).__name__}
        t2 = time.time()
        plan = prune.analyze(w, prune.PruneOptions(), map_fn=pool_map)
        report["checks"]["prune_analysis"] = {"would_delete": plan.delete_count(),
                                              "of": sum(d.chunk_count() for d in plan.dims),
                                              "seconds": round(time.time() - t2, 2)}
        table = render.color_table()
        report["checks"]["assets"] = {"blocks": len(table.blocks), "biomes": len(table.biomes),
                                      "items": len(table.items), "from_version": table.version}
        shutdown_pool()
        report["ok"] = bad == 0 and len(table.blocks) > 1000
    except Exception:
        report["error"] = traceback.format_exc()
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1], sys.argv[2]))
