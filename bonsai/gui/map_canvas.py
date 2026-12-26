"""Interactive region map: progressive rendering, zoom/pan, chunk selection and overlays."""
from __future__ import annotations

import collections
import math
import os
import zlib

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QImage, QPainter, QPen, QBrush
from PySide6.QtWidgets import QWidget

from ..core import chunk as chunkmod
from ..core import render
from ..core.world import Dimension
from . import theme
from .util import process_pool, worker_count

MODES = {
    "terrain": "Terrain",
    "inhabited": "Time visited",
    "status": "Generation status",
    "age": "Last updated",
}
FULL_CACHE = 96          # full-resolution region images kept in memory
PACKED_CACHE = 256       # compressed copies of evicted ones (~100-250 KB each): unpacking beats re-rendering
THUMB = 128              # thumbnail size per region (pixels)


class _Bridge(QObject):
    result = Signal(object)


class Tile:
    __slots__ = ("meta", "full", "thumb", "terrain_y", "errors", "meta_images", "packed")

    def __init__(self):
        self.meta: render.RegionRender | None = None
        self.full: QImage | None = None
        self.thumb: QImage | None = None
        self.terrain_y = "unset"
        self.errors: list = []
        self.meta_images: dict[str, QImage] = {}
        self.packed: bytes | None = None   # zlib of the full image after it left the cache


def _heat_colors(values: np.ndarray, present: np.ndarray) -> np.ndarray:
    """InhabitedTime ticks -> RGBA (log scale, 0 = deep blue ... 10h+ = red)."""
    stops = np.array([0.0, 0.18, 0.4, 0.62, 0.82, 1.0])
    cols = np.array([[38, 52, 92], [52, 110, 200], [60, 180, 150], [140, 210, 90], [240, 200, 60],
                     [235, 80, 60]], dtype=np.float32)
    t = np.clip(np.log10(values.astype(np.float64) + 1) / math.log10(720_001), 0, 1)
    out = np.zeros(values.shape + (4,), dtype=np.uint8)
    for c in range(3):
        out[..., c] = np.interp(t, stops, cols[:, c]).astype(np.uint8)
    out[..., 3] = np.where(present, 235, 0)
    return out


_STATUS_COLORS = {-1: (130, 130, 140)}
for name, col in [("minecraft:empty", (120, 40, 50)), ("minecraft:structure_starts", (150, 50, 60)),
                  ("minecraft:structure_references", (160, 60, 60)), ("minecraft:biomes", (170, 75, 60)),
                  ("minecraft:noise_biomes", (175, 80, 58)), ("minecraft:noise", (190, 95, 55)),
                  ("minecraft:terrain", (198, 108, 55)), ("minecraft:surface", (205, 120, 55)),
                  ("minecraft:carvers", (215, 145, 55)), ("minecraft:features", (220, 175, 60)),
                  ("minecraft:initialize_light", (210, 195, 70)), ("minecraft:light", (200, 205, 80)),
                  ("minecraft:spawn", (170, 205, 90)), ("minecraft:full", (80, 185, 110))]:
    _STATUS_COLORS[chunkmod.STATUS_INDEX[name]] = col


def _status_colors(status: np.ndarray, present: np.ndarray) -> np.ndarray:
    out = np.zeros(status.shape + (4,), dtype=np.uint8)
    for code, col in _STATUS_COLORS.items():
        m = status == code
        out[m, 0], out[m, 1], out[m, 2] = col
    out[..., 3] = np.where(present, 235, 0)
    return out


def _age_colors(last: np.ndarray, present: np.ndarray, newest: int) -> np.ndarray:
    age = np.clip((newest - last).astype(np.float64), 0, None)
    t = 1 - np.clip(np.log10(age + 1) / math.log10(max(newest, 10) + 1), 0, 1)
    base = np.array([40, 60, 110], dtype=np.float32)
    top = np.array([120, 220, 255], dtype=np.float32)
    rgb = base[None, None, :] + (top - base)[None, None, :] * t[..., None]
    out = np.zeros(last.shape + (4,), dtype=np.uint8)
    out[..., :3] = rgb.astype(np.uint8)
    out[..., 3] = np.where(present, 235, 0)
    return out


def image_from_rgba(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


def _mask_image(mask: np.ndarray, color: QColor, alpha: int) -> QImage:
    out = np.zeros((32, 32, 4), dtype=np.uint8)
    out[mask] = (color.red(), color.green(), color.blue(), alpha)
    return image_from_rgba(out)


class MapCanvas(QWidget):
    hover = Signal(object)            # dict with details of the chunk under the cursor (or None)
    selection_changed = Signal()
    context_requested = Signal(object, object)   # (chunk (cx, cz) or None, global QPoint)
    progress = Signal(int, int)       # regions loaded, regions total
    delete_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)
        self.dim: Dimension | None = None
        self.mode = "terrain"
        self.y_limit: int | None = None
        self.paths: dict[tuple[int, int], str] = {}
        self.tiles: dict[tuple[int, int], Tile] = {}
        self._full_lru: collections.OrderedDict = collections.OrderedDict()
        self._packed_lru: collections.OrderedDict = collections.OrderedDict()
        self.scale = 0.5
        self.cx = 0.0
        self.cz = 0.0
        self.selection: set[tuple[int, int]] = set()
        self.preview: set[tuple[int, int]] = set()
        self.markers: list[tuple[str, float, float, str]] = []   # kind, x, z, label
        self.show_grid = True
        self.tool = "select"
        self._sel_cache: dict[tuple[int, int], QImage] = {}
        self._prev_cache: dict[tuple[int, int], QImage] = {}
        self._drag_start = None
        self._drag_mode = None
        self._drag_rect: QRectF | None = None
        self._pan_origin = None
        self._press_pos = None
        self._hover_chunk = None
        self._gen = 0
        self._inflight: dict = {}
        self._queue: set[tuple[int, int]] = set()
        self._bridge = _Bridge()
        self._bridge.result.connect(self._on_result)
        self._newest_update = 1
        self._pump_timer = QTimer(self, singleShot=True, interval=60, timeout=self._pump)

    # -- public API ----------------------------------------------------------
    def set_dimension(self, dim: Dimension | None, center: tuple[float, float] | None = None) -> None:
        self._gen += 1
        for f in self._inflight.values():
            f.cancel()
        self._inflight.clear()
        self.dim = dim
        self.tiles.clear()
        self._full_lru.clear()
        self._packed_lru.clear()
        self._sel_cache.clear()
        self._prev_cache.clear()
        self.selection.clear()
        self.preview.clear()
        self.paths = dim.region_files("region") if dim else {}
        self._queue = set(self.paths)
        if center is not None:
            self.cx, self.cz = center
        elif self.paths:
            keys = list(self.paths)
            mx = sorted(k[0] for k in keys)[len(keys) // 2]
            mz = sorted(k[1] for k in keys)[len(keys) // 2]
            self.cx, self.cz = mx * 512 + 256, mz * 512 + 256
        else:
            self.cx = self.cz = 0.0
        self.selection_changed.emit()
        self.progress.emit(0, len(self.paths))
        self.update()
        self._pump()

    def reload_regions(self, keys=None) -> None:
        """Re-read regions after the files changed (e.g. pruning)."""
        if self.dim is None:
            return
        self.paths = self.dim.region_files("region")
        keys = set(self.paths) | set(self.tiles) if keys is None else set(keys)
        for k in keys:
            self.tiles.pop(k, None)
            self._full_lru.pop(k, None)
            self._packed_lru.pop(k, None)
            f = self._inflight.pop(k, None)
            if f:
                f.cancel()
            if k in self.paths:
                self._queue.add(k)
        self._gen += 1
        self.update()
        self._pump()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        if mode == "terrain":
            for k, t in self.tiles.items():
                if t.terrain_y != self.y_limit and k in self.paths:
                    self._queue.add(k)
        self.update()
        self._pump()

    def set_y_limit(self, y: int | None) -> None:
        if y == self.y_limit:
            return
        self.y_limit = y
        self._full_lru.clear()
        self._packed_lru.clear()
        for k, t in self.tiles.items():
            t.full = None
            t.packed = None
            t.thumb = None
            t.terrain_y = "unset"
            if k in self.paths:
                self._queue.add(k)
        for f in self._inflight.values():
            f.cancel()
        self._inflight.clear()
        self._gen += 1
        self.update()
        self._pump()

    def set_preview(self, chunks: set[tuple[int, int]]) -> None:
        self.preview = set(chunks)
        self._prev_cache.clear()
        self.update()

    def set_selection(self, chunks: set[tuple[int, int]]) -> None:
        self.selection = set(chunks)
        self._sel_cache.clear()
        self.selection_changed.emit()
        self.update()

    def clear_selection(self) -> None:
        self.set_selection(set())

    def select_all_present(self) -> None:
        out = set()
        for (rx, rz), t in self.tiles.items():
            if t.meta is None:
                continue
            for z, x in zip(*np.nonzero(t.meta.present)):
                out.add((rx * 32 + int(x), rz * 32 + int(z)))
        self.set_selection(out)

    def invert_selection(self) -> None:
        present = set()
        for (rx, rz), t in self.tiles.items():
            if t.meta is not None:
                for z, x in zip(*np.nonzero(t.meta.present)):
                    present.add((rx * 32 + int(x), rz * 32 + int(z)))
        self.set_selection(present - self.selection)

    def present_chunks(self) -> set[tuple[int, int]]:
        out = set()
        for (rx, rz), t in self.tiles.items():
            if t.meta is not None:
                for z, x in zip(*np.nonzero(t.meta.present)):
                    out.add((rx * 32 + int(x), rz * 32 + int(z)))
        return out

    def loaded_fraction(self) -> tuple[int, int]:
        return sum(1 for t in self.tiles.values() if t.meta is not None), len(self.paths)

    def center_on(self, x: float, z: float, scale: float | None = None) -> None:
        self.cx, self.cz = x, z
        if scale:
            self.scale = scale
        self.update()
        self._pump()

    def zoom_fit(self) -> None:
        if not self.paths:
            return
        xs = [k[0] for k in self.paths]
        zs = [k[1] for k in self.paths]
        w = (max(xs) - min(xs) + 1) * 512
        h = (max(zs) - min(zs) + 1) * 512
        self.cx = (min(xs) * 512 + (max(xs) + 1) * 512) / 2
        self.cz = (min(zs) * 512 + (max(zs) + 1) * 512) / 2
        self.scale = max(1 / 32, min(4.0, 0.9 * min(self.width() / w, self.height() / h)))
        self.update()
        self._pump()

    def zoom_by(self, factor: float, anchor: QPointF | None = None) -> None:
        anchor = anchor or QPointF(self.width() / 2, self.height() / 2)
        wx, wz = self.screen_to_world(anchor)
        self.scale = max(1 / 32, min(16.0, self.scale * factor))
        self.cx = wx - (anchor.x() - self.width() / 2) / self.scale
        self.cz = wz - (anchor.y() - self.height() / 2) / self.scale
        self.update()
        self._pump()

    # -- coordinates ----------------------------------------------------------
    def screen_to_world(self, p: QPointF) -> tuple[float, float]:
        return (self.cx + (p.x() - self.width() / 2) / self.scale,
                self.cz + (p.y() - self.height() / 2) / self.scale)

    def world_to_screen(self, x: float, z: float) -> QPointF:
        return QPointF((x - self.cx) * self.scale + self.width() / 2, (z - self.cz) * self.scale + self.height() / 2)

    def chunk_at(self, p: QPointF) -> tuple[int, int]:
        x, z = self.screen_to_world(p)
        return math.floor(x) >> 4, math.floor(z) >> 4

    def cell_chunks(self) -> int:
        """Side of the grid cell (in chunks) at this zoom: the smallest power of two >= 24 px on screen."""
        n = 1
        while n * 16 * self.scale < 24:
            n *= 2
        return n

    def cell_at(self, p: QPointF) -> set[tuple[int, int]]:
        n = self.cell_chunks()
        cx, cz = self.chunk_at(p)
        x0, z0 = cx // n * n, cz // n * n
        return {(x, z) for x in range(x0, x0 + n) for z in range(z0, z0 + n)}

    def visible_regions(self) -> tuple[int, int, int, int]:
        x0, z0 = self.screen_to_world(QPointF(0, 0))
        x1, z1 = self.screen_to_world(QPointF(self.width(), self.height()))
        return math.floor(x0) >> 9, math.floor(z0) >> 9, math.floor(x1) >> 9, math.floor(z1) >> 9

    # -- background loading ------------------------------------------------------
    def _wants_terrain(self) -> bool:
        return self.mode == "terrain"

    def _pump(self) -> None:
        if self.dim is None or not self._queue:
            return
        limit = worker_count() * 2
        if len(self._inflight) >= limit:
            return
        rx0, rz0, rx1, rz1 = self.visible_regions()
        ccx, ccz = self.cx / 512, self.cz / 512

        def priority(k):
            visible = rx0 <= k[0] <= rx1 and rz0 <= k[1] <= rz1
            return (0 if visible else 1, (k[0] + 0.5 - ccx) ** 2 + (k[1] + 0.5 - ccz) ** 2)

        pool = process_pool()
        for k in sorted(self._queue, key=priority):
            if len(self._inflight) >= limit:
                break
            if k in self._inflight:
                continue
            path = self.paths.get(k)
            if path is None:
                self._queue.discard(k)
                continue
            tile = self.tiles.get(k)
            visible = rx0 <= k[0] <= rx1 and rz0 <= k[1] <= rz1
            need_terrain = self._wants_terrain() and (tile is None or tile.terrain_y != self.y_limit)
            if need_terrain and (visible or tile is None or tile.meta is not None):
                job = ("render", self.y_limit)
                fut = pool.submit(render.render_region, path, self.y_limit)
            elif tile is None or tile.meta is None:
                job = ("summary", None)
                fut = pool.submit(render.summarize_region, path)
            else:
                self._queue.discard(k)
                continue
            self._queue.discard(k)
            gen = self._gen
            self._inflight[k] = fut
            fut.add_done_callback(lambda f, k=k, gen=gen, job=job: self._bridge.result.emit((gen, k, job, f)))

    def _on_result(self, payload) -> None:
        gen, key, job, fut = payload
        if self._inflight.get(key) is fut:
            del self._inflight[key]
        if gen != self._gen or fut.cancelled():
            self._pump_timer.start()
            return
        try:
            res: render.RegionRender = fut.result()
        except Exception as exc:
            t = self.tiles.setdefault(key, Tile())
            t.errors = [(-1, f"region unreadable: {exc}")]
            if t.meta is None:
                t.meta = render.RegionRender(*key)
            self._pump_timer.start()
            return
        t = self.tiles.setdefault(key, Tile())
        t.meta = res
        t.errors = res.errors
        t.meta_images.clear()
        newest = int(res.last_update.max()) if res.present.any() else 0
        if newest > self._newest_update:
            self._newest_update = newest
            for other in self.tiles.values():
                other.meta_images.pop("age", None)
        if job[0] == "render":
            t.terrain_y = job[1]
            img = self._terrain_image(res)
            t.full = img
            t.packed = None
            self._packed_lru.pop(key, None)
            t.thumb = img.scaled(THUMB, THUMB, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            self._touch_full(key)
            res.rgb = None
            res.height = None
            if self.mode == "terrain" and t.terrain_y != self.y_limit:
                self._queue.add(key)
        loaded, total = self.loaded_fraction()
        self.progress.emit(loaded, total)
        self.update()
        self._pump()

    def _touch_full(self, key) -> None:
        self._full_lru[key] = True
        self._full_lru.move_to_end(key)
        while len(self._full_lru) > FULL_CACHE:
            old, _ = self._full_lru.popitem(last=False)
            t = self.tiles.get(old)
            if t is not None:
                if t.full is not None and t.terrain_y == self.y_limit:
                    if t.packed is None:  # still valid if it was unpacked from here
                        t.packed = zlib.compress(bytes(t.full.constBits()), 1)
                    self._packed_lru[old] = True
                    self._packed_lru.move_to_end(old)
                    while len(self._packed_lru) > PACKED_CACHE:
                        gone = self.tiles.get(self._packed_lru.popitem(last=False)[0])
                        if gone is not None:
                            gone.packed = None
                t.full = None

    def _terrain_image(self, res: render.RegionRender) -> QImage:
        rgba = np.zeros((512, 512, 4), dtype=np.uint8)
        drawn = res.height != render.NO_BLOCK
        rgba[..., :3] = res.rgb
        rgba[..., 3] = np.where(drawn, 255, 0)
        # Chunks that exist but have no blocks yet (unfinished generation) get a neutral fill.
        empty = res.present & ~drawn.reshape(32, 16, 32, 16).any(axis=(1, 3))
        if empty.any():
            t = theme.current()
            c = QColor(t.map_unfinished)
            m = np.repeat(np.repeat(empty, 16, axis=0), 16, axis=1)
            rgba[m] = (c.red(), c.green(), c.blue(), 255)
        return image_from_rgba(rgba)

    def _meta_image(self, key, t: Tile) -> QImage | None:
        if t.meta is None:
            return None
        img = t.meta_images.get(self.mode)
        if img is None:
            m = t.meta
            if self.mode == "inhabited":
                arr = _heat_colors(m.inhabited, m.present)
            elif self.mode == "status":
                arr = _status_colors(m.status, m.present)
            elif self.mode == "age":
                arr = _age_colors(m.last_update, m.present, self._newest_update)
            else:  # terrain placeholder while rendering
                c = QColor(theme.current().map_unfinished)
                arr = np.zeros((32, 32, 4), dtype=np.uint8)
                arr[m.present] = (c.red(), c.green(), c.blue(), 200)
            if m.error.any():
                arr[m.error] = (230, 60, 200, 255)
            img = image_from_rgba(arr)
            t.meta_images[self.mode] = img
        return img

    # -- painting -----------------------------------------------------------------
    def paintEvent(self, _ev) -> None:
        th = theme.current()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(th.map_bg))
        if self.dim is None:
            p.setPen(QColor(th.muted))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Open a world to see its map")
            return
        if not self.paths:
            p.setPen(QColor(th.muted))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       f"{self.dim.label} has no terrain yet - nobody has visited it.")
            return
        rx0, rz0, rx1, rz1 = self.visible_regions()
        size = 512 * self.scale
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale < 1.0)
        sel_color = QColor(th.map_select)
        prev_color = QColor(th.map_delete)
        for rz in range(rz0, rz1 + 1):
            for rx in range(rx0, rx1 + 1):
                key = (rx, rz)
                if key not in self.paths and key not in self.tiles:
                    continue
                tl = self.world_to_screen(rx * 512, rz * 512)
                target = QRectF(tl.x(), tl.y(), size, size)
                t = self.tiles.get(key)
                if t is None:
                    p.fillRect(target, QColor(th.map_empty))
                    continue
                if self.mode == "terrain" and (t.full is not None or t.thumb is not None):
                    if self.scale >= 0.4 and t.full is None and t.packed is not None:
                        t.full = QImage(zlib.decompress(t.packed), 512, 512, 2048,
                                        QImage.Format.Format_RGBA8888).copy()
                        self._packed_lru.move_to_end(key)
                    elif self.scale >= 0.4 and t.full is None and key in self.paths and t.terrain_y == self.y_limit:
                        self._queue.add(key)
                        self.tiles[key].terrain_y = "unset"
                        self._pump_timer.start()
                    img = t.full if (t.full is not None and self.scale >= 0.3) else (t.thumb or t.full)
                    if img is t.full:
                        self._touch_full(key)
                    p.drawImage(target, img)
                else:
                    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
                    img = self._meta_image(key, t)
                    if img is not None:
                        p.drawImage(target, img)
                    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale < 1.0)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
                if self.preview:
                    img = self._prev_cache.get(key)
                    if img is None:
                        img = self._prev_cache[key] = _mask_image(self._region_mask(self.preview, key), prev_color, 120)
                    p.drawImage(target, img)
                if self.selection:
                    img = self._sel_cache.get(key)
                    if img is None:
                        img = self._sel_cache[key] = _mask_image(self._region_mask(self.selection, key), sel_color, 150)
                    p.drawImage(target, img)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale < 1.0)
        self._paint_grid(p, rx0, rz0, rx1, rz1)
        self._paint_markers(p)
        if self._hover_chunk is not None:
            n = self.cell_chunks()
            cx, cz = self._hover_chunk
            tl = self.world_to_screen(cx // n * n * 16, cz // n * n * 16)
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
            p.setBrush(QColor(255, 255, 255, 45) if self.tool == "select" else Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(tl.x(), tl.y(), n * 16 * self.scale, n * 16 * self.scale))
        if self._drag_rect is not None:
            col = QColor(th.map_delete if self._drag_mode == "remove" else th.map_select)
            p.setPen(QPen(col, 1.5, Qt.PenStyle.DashLine))
            fill = QColor(col)
            fill.setAlpha(40)
            p.setBrush(fill)
            p.drawRect(self._drag_rect)
        p.end()

    def _region_mask(self, chunks: set, key) -> np.ndarray:
        m = np.zeros((32, 32), dtype=bool)
        rx, rz = key
        x0, z0 = rx * 32, rz * 32
        if len(chunks) < 5000:
            for cx, cz in chunks:
                if x0 <= cx < x0 + 32 and z0 <= cz < z0 + 32:
                    m[cz - z0, cx - x0] = True
        else:
            for cx, cz in chunks:
                if (cx >> 5, cz >> 5) == key:
                    m[cz & 31, cx & 31] = True
        return m

    def _paint_grid(self, p: QPainter, rx0, rz0, rx1, rz1) -> None:
        if not self.show_grid:
            return
        w, h = self.width(), self.height()
        cell = 16 * self.cell_chunks()   # grid matches what one click selects
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        x0, z0 = self.screen_to_world(QPointF(0, 0))
        cx = math.floor(x0 / cell)
        while True:
            sx = self.world_to_screen(cx * cell, 0).x()
            if sx > w:
                break
            p.drawLine(QPointF(sx, 0), QPointF(sx, h))
            cx += 1
        cz = math.floor(z0 / cell)
        while True:
            sz = self.world_to_screen(0, cz * cell).y()
            if sz > h:
                break
            p.drawLine(QPointF(0, sz), QPointF(w, sz))
            cz += 1
        if 512 * self.scale >= 24:
            p.setPen(QPen(QColor(255, 255, 255, 55), 1))
            for rx in range(rx0, rx1 + 2):
                sx = self.world_to_screen(rx * 512, 0).x()
                p.drawLine(QPointF(sx, 0), QPointF(sx, h))
            for rz in range(rz0, rz1 + 2):
                sz = self.world_to_screen(0, rz * 512).y()
                p.drawLine(QPointF(0, sz), QPointF(w, sz))
            if 512 * self.scale >= 140:
                f = QFont(theme.ui_font_family())
                f.setPixelSize(11)
                p.setFont(f)
                p.setPen(QColor(255, 255, 255, 120))
                for rz in range(rz0, rz1 + 1):
                    for rx in range(rx0, rx1 + 1):
                        if (rx, rz) in self.paths:
                            tl = self.world_to_screen(rx * 512, rz * 512)
                            p.drawText(QPointF(tl.x() + 5, tl.y() + 14), f"r.{rx}.{rz}")

    def _paint_markers(self, p: QPainter) -> None:
        if not self.markers:
            return
        th = theme.current()
        f = QFont(theme.ui_font_family())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        placed: list[QRectF] = []
        for kind, x, z, text in self.markers:
            s = self.world_to_screen(x, z)
            if not (-50 < s.x() < self.width() + 50 and -50 < s.y() < self.height() + 50):
                continue
            col = QColor(th.warning if kind == "spawn" else th.accent)
            p.setPen(QPen(QColor(0, 0, 0, 160), 3))
            p.setBrush(col)
            if kind == "spawn":
                pts = [QPointF(s.x(), s.y() - 8), QPointF(s.x() + 7, s.y()), QPointF(s.x(), s.y() + 8),
                       QPointF(s.x() - 7, s.y())]
                p.drawPolygon(pts)
            else:
                p.drawEllipse(s, 6, 6)
            rect = QRectF(s.x() + 10, s.y() - 9, p.fontMetrics().horizontalAdvance(text) + 4, 18)
            for _ in range(len(placed) + 1):  # nudge labels that would overlap an earlier one
                if not any(rect.intersects(o) for o in placed):
                    break
                rect.translate(0, 18)
            placed.append(rect)
            p.setPen(QColor(0, 0, 0, 200))
            p.drawText(rect.translated(1, 1), Qt.AlignmentFlag.AlignVCenter, text)
            p.setPen(QColor(255, 255, 255))
            p.drawText(rect, Qt.AlignmentFlag.AlignVCenter, text)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    # -- interaction ------------------------------------------------------------
    def wheelEvent(self, ev) -> None:
        steps = ev.angleDelta().y() / 120
        if steps:
            self.zoom_by(1.25 ** steps, ev.position())
            self._hover_chunk = self.chunk_at(ev.position())
            self.hover.emit(self.chunk_info(self._hover_chunk, ev.position()))  # the square under the mouse grew

    def mousePressEvent(self, ev) -> None:
        self._press_pos = ev.position()
        btn = ev.button()
        if btn in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or \
                (btn == Qt.MouseButton.LeftButton and self.tool == "pan"):
            self._pan_origin = (ev.position(), self.cx, self.cz)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if btn == Qt.MouseButton.LeftButton:
            mods = ev.modifiers()
            self._drag_mode = "remove" if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier) \
                else "add"
            self._drag_start = ev.position()

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position()
        if self._pan_origin is not None:
            start, cx, cz = self._pan_origin
            self.cx = cx - (pos.x() - start.x()) / self.scale
            self.cz = cz - (pos.y() - start.y()) / self.scale
            self.update()
            self._pump_timer.start()
        elif self._drag_start is not None:
            if (pos - self._drag_start).manhattanLength() > 4:
                self._drag_rect = QRectF(self._drag_start, pos).normalized()
                self.update()
        chunk = self.chunk_at(pos)
        if chunk != self._hover_chunk:
            self._hover_chunk = chunk
            self.hover.emit(self.chunk_info(chunk, pos))
            self.update()

    def mouseReleaseEvent(self, ev) -> None:
        moved = self._press_pos is not None and (ev.position() - self._press_pos).manhattanLength() > 4
        if self._pan_origin is not None:
            self._pan_origin = None
            self.setCursor(Qt.CursorShape.ArrowCursor if self.tool == "select" else Qt.CursorShape.OpenHandCursor)
            if ev.button() == Qt.MouseButton.RightButton and not moved:
                self.context_requested.emit(self.chunk_at(ev.position()), ev.globalPosition().toPoint())
            self._pump()
            return
        if self._drag_start is not None and ev.button() == Qt.MouseButton.LeftButton:
            if self._drag_rect is not None:
                # snap the drag to whole grid cells
                a = min(self.cell_at(self._drag_rect.topLeft()))
                b = max(self.cell_at(self._drag_rect.bottomRight()))
                chunks = {(x, z) for x in range(a[0], b[0] + 1) for z in range(a[1], b[1] + 1)}
                self._apply_selection(chunks, self._drag_mode)
            else:
                cell = self.cell_at(ev.position())
                mods = ev.modifiers()
                if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
                    self._apply_selection(cell, "remove")
                elif mods & Qt.KeyboardModifier.ShiftModifier:
                    self._apply_selection(cell, "add")
                else:
                    # toggle the cell as a whole, not chunk by chunk
                    self._apply_selection(cell, "remove" if cell <= self.selection else "add")
            self._drag_start = None
            self._drag_rect = None
            self.update()

    def _apply_selection(self, chunks: set, mode: str) -> None:
        if mode == "add":
            self.selection |= chunks
        elif mode == "remove":
            self.selection -= chunks
        else:
            self.selection ^= chunks
        for cx, cz in chunks:
            self._sel_cache.pop((cx >> 5, cz >> 5), None)
        self.selection_changed.emit()
        self.update()

    def leaveEvent(self, _ev) -> None:
        self._hover_chunk = None
        self.hover.emit(None)
        self.update()

    def keyPressEvent(self, ev) -> None:
        k = ev.key()
        step = 80 / self.scale
        if k == Qt.Key.Key_Escape:
            self.clear_selection()
        elif k in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_requested.emit()
        elif k in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by(1.25)
        elif k == Qt.Key.Key_Minus:
            self.zoom_by(0.8)
        elif k == Qt.Key.Key_Left:
            self.center_on(self.cx - step, self.cz)
        elif k == Qt.Key.Key_Right:
            self.center_on(self.cx + step, self.cz)
        elif k == Qt.Key.Key_Up:
            self.center_on(self.cx, self.cz - step)
        elif k == Qt.Key.Key_Down:
            self.center_on(self.cx, self.cz + step)
        elif k == Qt.Key.Key_A and ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.select_all_present()
        else:
            super().keyPressEvent(ev)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._pump_timer.start()

    def chunk_info(self, chunk, pos: QPointF | None = None) -> dict:
        cx, cz = chunk
        key = (cx >> 5, cz >> 5)
        info = {"chunk": chunk, "region": key, "present": False}
        if pos is not None:
            x, z = self.screen_to_world(pos)
            info["block"] = (math.floor(x), math.floor(z))
        t = self.tiles.get(key)
        if t is not None and t.meta is not None:
            m = t.meta
            lz, lx = cz & 31, cx & 31
            if m.present[lz, lx]:
                info.update(present=True, inhabited=int(m.inhabited[lz, lx]), status=int(m.status[lz, lx]),
                            last_update=int(m.last_update[lz, lx]), data_version=int(m.data_version[lz, lx]),
                            error=bool(m.error[lz, lx]))
                if m.error[lz, lx]:
                    idx = lx + lz * 32
                    info["error_text"] = next((e for i, e in t.errors if i == idx), "unreadable")
        info["loaded"] = t is not None and t.meta is not None
        info["selected"] = chunk in self.selection
        info["preview"] = chunk in self.preview
        return info

    def region_path(self, chunk, kind: str = "region") -> str | None:
        if self.dim is None:
            return None
        key = (chunk[0] >> 5, chunk[1] >> 5)
        p = os.path.join(self.dim.dir(kind), f"r.{key[0]}.{key[1]}.mca")
        return p if os.path.exists(p) else None
