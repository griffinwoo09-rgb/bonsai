"""Draw a dimension (or some of its chunks) into one picture."""
from __future__ import annotations

from typing import Callable

import numpy as np

from . import region, render
from .world import Dimension

MAX_SIDE = 16384
MAX_PIXELS = 64_000_000


def _shrink(rgb: np.ndarray, solid: np.ndarray, s: int) -> np.ndarray:
    """Average s x s blocks into RGBA, ignoring empty blocks."""
    n = 512 // s
    weight = solid.reshape(n, s, n, s).sum(axis=(1, 3))
    total = (rgb * solid[..., None]).reshape(n, s, n, s, 3).sum(axis=(1, 3), dtype=np.int64)
    out = np.zeros((n, n, 4), np.uint8)
    out[..., :3] = total / np.maximum(weight, 1)[..., None]
    out[..., 3] = weight * 255 // (s * s)
    return out


def draw(dim: Dimension, chunks: set[tuple[int, int]] | None = None, y_limit: int | None = None,
         map_fn: Callable = map, progress: Callable[[int, int], None] | None = None,
         cancelled: Callable[[], bool] | None = None) -> tuple[np.ndarray, int]:
    """(RGBA picture, blocks per pixel).  Empty land is transparent.  Big worlds are scaled down to fit the limits."""
    masks = {}
    for key, path in dim.region_files().items():
        m = region.read_header(path)[0].reshape(32, 32) != 0
        if chunks is not None:
            pick = np.zeros((32, 32), bool)
            for i in range(1024):
                pick[i >> 5, i & 31] = (key[0] * 32 + (i & 31), key[1] * 32 + (i >> 5)) in chunks
            m &= pick
        if m.any():
            masks[key] = (path, m)
    if not masks:
        raise ValueError("There is no terrain to export.")
    xs = [k[0] * 32 + int(i) for k, (_p, m) in masks.items() for i in np.nonzero(m.any(axis=0))[0]]
    zs = [k[1] * 32 + int(i) for k, (_p, m) in masks.items() for i in np.nonzero(m.any(axis=1))[0]]
    x0, x1, z0, z1 = min(xs) * 16, (max(xs) + 1) * 16, min(zs) * 16, (max(zs) + 1) * 16
    s = 1
    while True:
        ox, oz = x0 // s, z0 // s
        w, h = -(-x1 // s) - ox, -(-z1 // s) - oz
        if w <= MAX_SIDE and h <= MAX_SIDE and w * h <= MAX_PIXELS:
            break
        s *= 2
        if s > 512:
            raise ValueError("This area is too wide for one picture. Select a smaller area and export that.")
    out = np.zeros((h, w, 4), np.uint8)
    paths = [p for p, _m in masks.values()]
    n = 512 // s
    for done, ((rx, rz), (_p, m), r) in enumerate(zip(masks, masks.values(), map_fn(render.render_region, paths,
                                                                                [y_limit] * len(paths))), start=1):
        solid = (r.height != render.NO_BLOCK) & np.repeat(np.repeat(m, 16, 0), 16, 1)
        tile = _shrink(r.rgb, solid, s)
        px, pz = rx * n - ox, rz * n - oz
        ax, az = max(px, 0), max(pz, 0)
        bx, bz = min(px + n, w), min(pz + n, h)
        out[az:bz, ax:bx] = tile[az - pz:bz - pz, ax - px:bx - px]
        if progress:
            progress(done, len(paths))
        if cancelled and cancelled():
            raise InterruptedError("cancelled")
    # chunks that never finished generating have nothing to draw: trim the empty margin they leave
    solid = out[..., 3] > 0
    if not solid.any():
        raise ValueError("There is no finished terrain to export here.")
    rows, cols = np.nonzero(solid.any(axis=1))[0], np.nonzero(solid.any(axis=0))[0]
    return out[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1].copy(), s
