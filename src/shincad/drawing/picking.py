"""Picking in a view (snap points and curves) and the dimension / centre line the picks mean (no Qt)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from shincad.drawing import geom2d
from shincad.drawing.model import resolve_frame
from shincad.drawing.source import ModelSource
from shincad.drawing.views import ViewGeometry

__all__ = ["Pick", "component_at", "infer_centerline", "infer_dimension", "pick_in_view"]

Vec2 = tuple[float, float]


@dataclass(frozen=True)
class Pick:
    """Something in a view a tool can use: a ``point`` (end point or circle centre), a ``line`` or a ``circle`` / ``arc``."""

    kind: str
    pts: tuple[Vec2, ...]
    radius: float = 0.0

    @property
    def is_curve(self) -> bool:
        return self.kind != "point"


def pick_in_view(geometry: ViewGeometry, point: Vec2, tol: float, *, hidden: bool = False) -> Pick | None:
    """The point under ``point`` (within ``tol`` model mm), else the nearest curve, else None."""
    curves = geometry.curves(hidden=hidden)
    best: tuple[float, Pick] | None = None
    for _kind, p in geom2d.snap_points(curves):
        d = math.dist(p, point)
        if d <= tol and (best is None or d < best[0]):
            best = (d, Pick("point", (p,)))
    if best is not None:
        return best[1]
    for curve in curves:
        d = geom2d.dist_point_curve(point, curve)
        if d > tol or (best is not None and d >= best[0]):
            continue
        kind = curve[0]
        if kind == "line":
            best = (d, Pick("line", (curve[1], curve[2])))
        elif kind == "circle":
            best = (d, Pick("circle", (curve[1],), curve[2]))
        elif kind == "arc":
            best = (d, Pick("arc", (curve[1],), curve[2]))
        else:  # polylines (ellipses, splines) have no dimension of their own: snap to the segment under the cursor
            pts = curve[1]
            seg = min(zip(pts, pts[1:]), key=lambda s: geom2d.dist_point_segment(point, s[0], s[1]))
            best = (d, Pick("line", (seg[0], seg[1])))
    return best[1] if best else None


def _axis_kind(a: Vec2, b: Vec2) -> str:
    if abs(a[1] - b[1]) < 1e-6:
        return "horizontal"
    if abs(a[0] - b[0]) < 1e-6:
        return "vertical"
    return "aligned"


def infer_dimension(picks: list[Pick], placement: Vec2) -> dict[str, Any] | None:
    """The dimension (``type``, ``pts``, ``radius``) the picks and the placing click mean, as SolidWorks reads them.

    One line: its length; one circle: diameter, one arc: radius; two points: horizontal / vertical / aligned by where
    the dimension line is placed; a point and a line: the distance to the line; two lines: the angle between them
    (parallel lines: the distance between them).
    """
    if not picks:
        return None
    first = picks[0]
    if len(picks) == 1:
        if first.kind == "line":
            a, b = first.pts
            return {"type": _axis_kind(a, b), "pts": [list(a), list(b)]}
        if first.kind in ("circle", "arc"):
            return {"type": "diameter" if first.kind == "circle" else "radius", "pts": [list(first.pts[0])], "radius": first.radius}
        return None
    second = picks[1]
    if first.kind == "point" and second.kind == "point":
        a, b = first.pts[0], second.pts[0]
        if math.dist(a, b) < 1e-9:
            return None
        lo_y, hi_y = sorted((a[1], b[1]))
        lo_x, hi_x = sorted((a[0], b[0]))
        if placement[1] > hi_y or placement[1] < lo_y:
            kind = "horizontal"
        elif placement[0] > hi_x or placement[0] < lo_x:
            kind = "vertical"
        else:
            kind = "aligned"
        return {"type": kind, "pts": [list(a), list(b)]}
    if first.kind == "line" and second.kind == "line":
        (a1, a2), (b1, b2) = first.pts, second.pts
        vertex = geom2d.line_intersection(a1, a2, b1, b2)
        if vertex is None:  # parallel: the distance between them
            foot = _foot(a1, b1, b2)
            return {"type": _axis_kind(a1, foot), "pts": [list(a1), list(foot)]}
        far1 = max((a1, a2), key=lambda p: math.dist(p, vertex))
        far2 = max((b1, b2), key=lambda p: math.dist(p, vertex))
        if math.dist(far1, vertex) < 1e-9 or math.dist(far2, vertex) < 1e-9:
            return None
        return {"type": "angle", "pts": [list(vertex), list(far1), list(far2)]}
    point, line = (first, second) if first.kind == "point" else (second, first)
    if point.kind == "point" and line.kind == "line":
        p = point.pts[0]
        foot = _foot(p, *line.pts)
        if math.dist(p, foot) < 1e-9:
            return None
        return {"type": _axis_kind(p, foot), "pts": [list(p), list(foot)]}
    return None


def _foot(p: Vec2, a: Vec2, b: Vec2) -> Vec2:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy or 1.0
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2
    return (a[0] + t * dx, a[1] + t * dy)


def infer_centerline(picks: list[Pick]) -> tuple[Vec2, Vec2] | None:
    """End points of the centre line two picks mean: between two centres / points, or midway between two parallel lines."""
    if len(picks) != 2:
        return None
    a, b = picks
    if a.kind in ("point", "circle", "arc") and b.kind in ("point", "circle", "arc"):
        p, q = a.pts[0], b.pts[0]
        return (p, q) if math.dist(p, q) > 1e-9 else None
    if a.kind == "line" and b.kind == "line":
        (a1, a2), (b1, b2) = a.pts, b.pts
        d1 = (a2[0] - a1[0], a2[1] - a1[1])
        d2 = (b2[0] - b1[0], b2[1] - b1[1])
        n1, n2 = math.hypot(*d1), math.hypot(*d2)
        if n1 < 1e-9 or n2 < 1e-9 or abs(d1[0] * d2[1] - d1[1] * d2[0]) / (n1 * n2) > 1e-3:
            return None  # not parallel
        u = (d1[0] / n1, d1[1] / n1)
        # overlap of the two segments along the common direction
        t = lambda p: (p[0] - a1[0]) * u[0] + (p[1] - a1[1]) * u[1]  # noqa: E731
        lo = max(min(t(a1), t(a2)), min(t(b1), t(b2)))
        hi = min(max(t(a1), t(a2)), max(t(b1), t(b2)))
        if hi - lo < 1e-9:
            return None
        foot = _foot((a1[0] + u[0] * lo, a1[1] + u[1] * lo), b1, b2)
        p = (a1[0] + u[0] * lo, a1[1] + u[1] * lo)
        q = (a1[0] + u[0] * hi, a1[1] + u[1] * hi)
        shift = ((foot[0] - p[0]) / 2, (foot[1] - p[1]) / 2)
        return ((p[0] + shift[0], p[1] + shift[1]), (q[0] + shift[0], q[1] + shift[1]))
    return None


def component_at(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource, point: Vec2) -> Any:
    """The assembly component whose projected bounding box contains ``point`` (the smallest one wins), or None."""
    frame = resolve_frame(drawing, view)
    best = None
    for component in source.components:
        box = component.shape.BoundingBox()
        xs: list[float] = []
        ys: list[float] = []
        for x in (box.xmin, box.xmax):
            for y in (box.ymin, box.ymax):
                for z in (box.zmin, box.zmax):
                    px, py = frame.to_view((x, y, z), source.center)
                    xs.append(px)
                    ys.append(py)
        if min(xs) <= point[0] <= max(xs) and min(ys) <= point[1] <= max(ys):
            area = (max(xs) - min(xs)) * (max(ys) - min(ys))
            if best is None or area < best[0]:
                best = (area, component)
    return best[1] if best else None
