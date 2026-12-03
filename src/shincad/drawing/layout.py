"""Collision-aware placement of dimensions and leaders (greedy): keep texts and leaders off the view geometry and each other.

Only dimensions whose placement was chosen automatically (``auto: true``: model items, imported hole / fillet callouts,
dimensions added without ``placement``) are moved; whatever the user placed by hand stays and counts as an obstacle.
For each movable dimension a handful of candidate placements around its feature is tried, in order of distance from the
current one, and the first free (else the least colliding) is taken.
"""

from __future__ import annotations

import math
from typing import Any

from shincad.drawing import prims as P
from shincad.drawing.annotate import dim_prims
from shincad.drawing.breaks import BreakMap, break_line_prims, break_map
from shincad.drawing.render import view_transform
from shincad.drawing.resolve import resolve_dimension
from shincad.drawing.source import ModelSource
from shincad.drawing.views import compute_view

__all__ = ["declutter_sheet"]

Vec2 = tuple[float, float]
Seg = tuple[Vec2, Vec2]
Box = tuple[float, float, float, float]

_CELL = 10.0
_ANCHOR_EXEMPT = 2.0  # a leader may touch the geometry it points at


def _bbox(seg: Seg) -> Box:
    (ax, ay), (bx, by) = seg
    return (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))


def _cross(o: Vec2, a: Vec2, b: Vec2) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _intersection(s: Seg, t: Seg) -> Vec2 | None:
    """The crossing point of two segments (None when they do not cross; collinear overlaps count as no crossing)."""
    (p, q), (r, u) = s, t
    d1, d2 = _cross(p, q, r), _cross(p, q, u)
    d3, d4 = _cross(r, u, p), _cross(r, u, q)
    if (d1 > 0) == (d2 > 0) or (d3 > 0) == (d4 > 0) or d1 == d2 or d3 == d4:
        return None
    k = d3 / (d3 - d4)
    return (p[0] + k * (q[0] - p[0]), p[1] + k * (q[1] - p[1]))


def _seg_hits_box(seg: Seg, box: Box) -> bool:
    (ax, ay), (bx, by) = seg
    x0, y0, x1, y1 = box
    if (x0 <= ax <= x1 and y0 <= ay <= y1) or (x0 <= bx <= x1 and y0 <= by <= y1):
        return True
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return any(_intersection(seg, (corners[i], corners[(i + 1) % 4])) is not None for i in range(4))


def _boxes_overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _text_box(prim: P.Prim) -> Box:
    w = P.text_width(prim.text, prim.height)
    h = prim.height
    hx = {"l": 0.0, "c": -w / 2, "r": -w}[prim.anchor[1]]
    vy = {"b": 0.0, "m": -h / 2, "t": -h}[prim.anchor[0]]
    ang = math.radians(prim.rotation)
    c, s = math.cos(ang), math.sin(ang)
    px, py = prim.pts[0]
    pts = [(px + (x * c - y * s), py + (x * s + y * c)) for x, y in ((hx, vy), (hx + w, vy), (hx + w, vy + h), (hx, vy + h))]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


class _Grid:
    """The segments of the sheet in 10 mm cells, so that a candidate only meets its neighbours."""

    def __init__(self) -> None:
        self.cells: dict[tuple[int, int], list[Seg]] = {}

    def add(self, seg: Seg) -> None:
        x0, y0, x1, y1 = _bbox(seg)
        for ix in range(int(x0 // _CELL), int(x1 // _CELL) + 1):
            for iy in range(int(y0 // _CELL), int(y1 // _CELL) + 1):
                self.cells.setdefault((ix, iy), []).append(seg)

    def near(self, box: Box) -> list[Seg]:
        seen: dict[int, Seg] = {}
        for ix in range(int(box[0] // _CELL), int(box[2] // _CELL) + 1):
            for iy in range(int(box[1] // _CELL), int(box[3] // _CELL) + 1):
                for seg in self.cells.get((ix, iy), ()):
                    seen[id(seg)] = seg
        return list(seen.values())


def _curve_segments(curves, to_paper) -> list[Seg]:  # type: ignore[no-untyped-def]
    out: list[Seg] = []
    for c in curves:
        if c[0] == "line":
            out.append((to_paper(c[1]), to_paper(c[2])))
        elif c[0] == "poly":
            pts = [to_paper(p) for p in c[1]]
            out.extend(zip(pts, pts[1:]))
        else:
            centre, r = c[1], c[2]
            a0, a1 = (0.0, 360.0) if c[0] == "circle" else (c[3], c[4])
            sweep = (a1 - a0) % 360.0 or 360.0
            n = max(8, int(sweep / 10))
            pts = [to_paper((centre[0] + r * math.cos(math.radians(a0 + sweep * k / n)), centre[1] + r * math.sin(math.radians(a0 + sweep * k / n)))) for k in range(n + 1)]
            out.extend(zip(pts, pts[1:]))
    return out


def _prim_parts(prims: list[P.Prim]) -> tuple[list[Seg], list[Box]]:
    segs: list[Seg] = []
    boxes: list[Box] = []
    for p in prims:
        if p.kind == "line":
            segs.append((p.pts[0], p.pts[1]))
        elif p.kind == "poly":
            segs.extend(zip(p.pts, p.pts[1:]))
        elif p.kind == "arc":
            c, r = p.pts[0], p.r
            sweep = (p.a1 - p.a0) % 360.0 or 360.0
            n = max(4, int(sweep / 15))
            pts = [(c[0] + r * math.cos(math.radians(p.a0 + sweep * k / n)), c[1] + r * math.sin(math.radians(p.a0 + sweep * k / n))) for k in range(n + 1)]
            segs.extend(zip(pts, pts[1:]))
        elif p.kind == "text" and p.text:
            boxes.append(_text_box(p))
    return segs, boxes


def _candidates(dim: dict[str, Any], scale: float, bmap: BreakMap | None = None) -> list[list[float]]:
    """Placements to try (view coordinates), nearest to the current one first.

    In a broken view the steps are taken in the *drawn* coordinates (so that a step is the same paper distance on both sides
    of a gap) and candidates that would land inside a gap between the halves are dropped.
    """
    out = _raw_candidates(dim, scale)
    if bmap is None or not bmap.active:
        return out
    kind = dim["type"]
    ref = tuple(dim["pts"][0]) if kind in ("diameter", "radius", "callout") else tuple(dim["placement"])
    drawn_ref = bmap.map_point(ref)  # type: ignore[arg-type]
    gaps = [bmap.gap_edges(0), bmap.gap_edges(1)]
    result: list[list[float]] = [out[0]]
    for cand in out[1:]:
        drawn = (drawn_ref[0] + cand[0] - ref[0], drawn_ref[1] + cand[1] - ref[1])
        if any(left < drawn[axis] < right for axis in (0, 1) for left, right, _style in gaps[axis]):
            continue
        back = bmap.unmap_point(drawn)
        result.append([back[0], back[1]])
    return result


def _raw_candidates(dim: dict[str, Any], scale: float) -> list[list[float]]:
    cur = dim["placement"]
    kind = dim["type"]
    out: list[list[float]] = [list(cur)]
    step = 7.0 / scale
    if kind == "horizontal":
        out += [[cur[0], cur[1] + k * step] for k in (1, -1, 2, -2, 3, -3, 4, -4)]
    elif kind == "vertical":
        out += [[cur[0] + k * step, cur[1]] for k in (1, -1, 2, -2, 3, -3, 4, -4)]
    elif kind == "aligned":
        a, b = dim["pts"]
        d = (b[0] - a[0], b[1] - a[1])
        n = math.hypot(*d) or 1.0
        nx, ny = -d[1] / n, d[0] / n
        out += [[cur[0] + nx * k * step, cur[1] + ny * k * step] for k in (1, -1, 2, -2, 3, -3, 4, -4)]
    elif kind in ("diameter", "radius", "callout"):
        c = dim["pts"][0]
        r = float(dim.get("radius") or 0.0)
        for reach in (r + 8.0 / scale, r + 14.0 / scale, r + 22.0 / scale, r + 32.0 / scale):
            for k in range(24):
                ang = math.radians(15.0 * k)
                out.append([c[0] + reach * math.cos(ang), c[1] + reach * math.sin(ang)])
        here = math.atan2(cur[1] - c[1], cur[0] - c[0])

        def key(p: list[float]) -> float:
            turn = abs(math.atan2(p[1] - c[1], p[0] - c[0]) - here) % (2 * math.pi)
            return min(turn, 2 * math.pi - turn) * 3.0 + math.dist(p, c) / max(r, 1.0)

        out[1:] = sorted(out[1:], key=key)
    return out


def _cost(segs: list[Seg], boxes: list[Box], anchors: list[Vec2], ring: tuple[Vec2, float] | None, view_grid: _Grid, fixed_grid: _Grid, fixed_boxes: list[Box]) -> float:
    def exempt(p: Vec2) -> bool:
        if any(math.dist(p, a) < _ANCHOR_EXEMPT for a in anchors):
            return True
        return ring is not None and abs(math.dist(p, ring[0]) - ring[1]) < 0.8

    cost = 0.0
    for seg in segs:
        sb = _bbox(seg)
        pad = (sb[0] - 0.2, sb[1] - 0.2, sb[2] + 0.2, sb[3] + 0.2)
        for other in view_grid.near(pad):
            hit = _intersection(seg, other)
            if hit is not None and not exempt(hit):
                cost += 1.0
        for other in fixed_grid.near(pad):
            hit = _intersection(seg, other)
            if hit is not None and not exempt(hit):
                cost += 1.0
        for tb in fixed_boxes:
            if _boxes_overlap(pad, tb) and _seg_hits_box(seg, tb):
                cost += 3.0
    for tb in boxes:
        for other in view_grid.near(tb):
            if _seg_hits_box(other, tb):
                cost += 3.0
        for other in fixed_grid.near(tb):
            if _seg_hits_box(other, tb):
                cost += 3.0
        for fb in fixed_boxes:
            if _boxes_overlap(tb, fb):
                cost += 6.0
    return cost


def declutter_sheet(drawing: dict[str, Any], sheet_id: str, source: ModelSource, view_id: str | None = None) -> dict[str, list[float]]:
    """New stored placements (``dim id -> [x, y]``, view coordinates) for the automatically placed dimensions of a sheet.

    Dimensions of other views and the ones the user placed stay where they are and count as obstacles; ``view_id``
    restricts which views' dimensions may move.
    """
    views = {v["id"]: v for v in drawing.get("views", []) if v.get("sheet") == sheet_id}
    view_grid = _Grid()
    transforms: dict[str, tuple[Any, float]] = {}
    for view in views.values():
        geometry = compute_view(drawing, view, source)
        if geometry.error:
            continue
        to_paper, scale = view_transform(drawing, view, geometry)
        transforms[view["id"]] = (to_paper, scale)
        for seg in _curve_segments(geometry.curves(hidden=view.get("display", "hidden_removed") != "hidden_removed"), to_paper):
            view_grid.add(seg)
        bmap = break_map(view, scale)
        extent = geometry.bbox(hidden=True) if bmap.active else None
        if extent is not None:  # the break lines are part of the drawing: a text must not sit on one
            px, py = view.get("position", [0.0, 0.0])
            ox, oy = geometry.offset
            linear = lambda p, px=px, py=py, ox=ox, oy=oy, s=scale: (px + (p[0] - ox) * s, py + (p[1] - oy) * s)  # noqa: E731
            segs, _boxes = _prim_parts(break_line_prims(view, bmap, linear, scale, extent, f"view:{view['id']}"))
            for seg in segs:
                view_grid.add(seg)
    fixed_grid = _Grid()
    fixed_boxes: list[Box] = []
    movers: list[tuple[dict[str, Any], dict[str, Any], list[float]]] = []  # (stored dim, effective dim, shift)
    for dim in drawing.get("dimensions", []):
        view = views.get(dim.get("view"))
        if view is None or view["id"] not in transforms:
            continue
        effective, _dangling = resolve_dimension(drawing, dim, view, source)
        to_paper, scale = transforms[view["id"]]
        if dim.get("auto") and (view_id is None or dim["view"] == view_id):
            shift = [effective["placement"][0] - dim["placement"][0], effective["placement"][1] - dim["placement"][1]]
            movers.append((dim, effective, shift))
            continue
        segs, boxes = _prim_parts(dim_prims(effective, to_paper, scale))
        for seg in segs:
            fixed_grid.add(seg)
        fixed_boxes.extend(boxes)
    result: dict[str, list[float]] = {}
    for dim, effective, shift in movers:
        view = views[dim["view"]]
        to_paper, scale = transforms[view["id"]]
        anchors = [to_paper(tuple(p)) for p in effective["pts"]]  # type: ignore[arg-type]
        ring = None
        if effective["type"] in ("diameter", "radius", "callout"):
            ring = (anchors[0], float(effective.get("radius") or 0.0) * scale)
        origin = effective["placement"]
        best: tuple[float, list[float]] | None = None
        for k, cand in enumerate(_candidates(effective, scale, break_map(view, scale))):
            trial = {**effective, "placement": cand}
            segs, tboxes = _prim_parts(dim_prims(trial, to_paper, scale))
            cost = _cost(segs, tboxes, anchors, ring, view_grid, fixed_grid, fixed_boxes) + 0.02 * k
            if best is None or cost < best[0]:
                best = (cost, cand)
            if cost < 0.02 * (k + 1):  # nothing collides: take the nearest free spot
                break
        chosen = best[1] if best is not None else origin
        final = {**effective, "placement": chosen}
        segs, tboxes = _prim_parts(dim_prims(final, to_paper, scale))
        for seg in segs:
            fixed_grid.add(seg)
        fixed_boxes.extend(tboxes)
        result[dim["id"]] = [chosen[0] - shift[0], chosen[1] - shift[1]]
    return result
