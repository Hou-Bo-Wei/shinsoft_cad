"""2D clipping of drawing curves for crop views, broken views and broken-out profiles (no Qt, no kernel).

Curves use the tuples of ``shincad.kernel.hlr``: ``("line", a, b)``, ``("circle", c, r)``, ``("arc", c, r, a0, a1)``
and ``("poly", pts)``; every function here works in whatever 2D coordinates the caller uses.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from shincad.drawing.geom2d import curve_points

Vec2 = tuple[float, float]
Curve = tuple

__all__ = [
    "clip_curves_outside_band",
    "clip_curves_to_polygon",
    "clip_segment_outside_band",
    "clip_segment_to_polygon",
    "point_in_polygon",
    "polygon_bbox",
    "profile_polygon",
    "spline_polygon",
]

_EPS = 1e-9


# -- polygons and profiles -----------------------------------------------------------------------------------------------


def point_in_polygon(p: Vec2, polygon: list[Vec2]) -> bool:
    """Even-odd test (the polygon is implicitly closed)."""
    inside = False
    n = len(polygon)
    for i in range(n):
        a, b = polygon[i], polygon[(i + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
            if x > p[0]:
                inside = not inside
    return inside


def polygon_bbox(polygon: Iterable[Vec2]) -> tuple[float, float, float, float]:
    pts = list(polygon)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def spline_polygon(points: list[Vec2], per_segment: int = 12) -> list[Vec2]:
    """A closed smooth curve through ``points`` (uniform Catmull-Rom), as a polygon."""
    n = len(points)
    if n < 3:
        return [tuple(p) for p in points]  # type: ignore[misc]
    out: list[Vec2] = []
    for i in range(n):
        p0, p1, p2, p3 = points[(i - 1) % n], points[i], points[(i + 1) % n], points[(i + 2) % n]
        for k in range(per_segment):
            t = k / per_segment
            t2, t3 = t * t, t * t * t
            out.append(
                tuple(  # type: ignore[arg-type]
                    0.5 * ((2 * p1[j]) + (-p0[j] + p2[j]) * t + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2 + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3)
                    for j in range(2)
                )
            )
    return out


def profile_polygon(profile: dict, per_segment: int = 12) -> list[Vec2]:
    """The closed region of a profile record as a polygon.

    ``{"kind": "circle", "center": [x, y], "radius": r}``, ``{"kind": "polygon", "pts": [...]}`` or
    ``{"kind": "spline", "pts": [...]}`` (a closed smooth curve through the points).
    """
    kind = profile.get("kind")
    if kind == "circle":
        cx, cy = profile["center"]
        r = float(profile["radius"])
        count = 72
        return [(cx + r * math.cos(2 * math.pi * k / count), cy + r * math.sin(2 * math.pi * k / count)) for k in range(count)]
    pts = [(float(p[0]), float(p[1])) for p in profile["pts"]]
    return spline_polygon(pts, per_segment) if kind == "spline" else pts


# -- polygons ----------------------------------------------------------------------------------------------------------------


def _segment_cuts(a: Vec2, b: Vec2, polygon: list[Vec2]) -> list[float]:
    """Parameters t in (0, 1) where the segment a-b crosses an edge of the polygon, sorted."""
    ts: list[float] = []
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = len(polygon)
    for i in range(n):
        c, d = polygon[i], polygon[(i + 1) % n]
        ex, ey = d[0] - c[0], d[1] - c[1]
        denom = dx * ey - dy * ex
        if abs(denom) < _EPS:
            continue
        t = ((c[0] - a[0]) * ey - (c[1] - a[1]) * ex) / denom
        u = ((c[0] - a[0]) * dy - (c[1] - a[1]) * dx) / denom
        if 0.0 < t < 1.0 and 0.0 <= u <= 1.0:
            ts.append(t)
    ts.sort()
    return ts


def clip_segment_to_polygon(a: Vec2, b: Vec2, polygon: list[Vec2]) -> list[tuple[Vec2, Vec2]]:
    """The parts of the segment inside the polygon."""
    cuts = [0.0] + _segment_cuts(a, b, polygon) + [1.0]
    out: list[tuple[Vec2, Vec2]] = []
    for t0, t1 in zip(cuts, cuts[1:]):
        if t1 - t0 < 1e-9:
            continue
        mid = (a[0] + (b[0] - a[0]) * (t0 + t1) / 2, a[1] + (b[1] - a[1]) * (t0 + t1) / 2)
        if point_in_polygon(mid, polygon):
            p = (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0)
            q = (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)
            if out and math.dist(out[-1][1], p) < 1e-7:
                out[-1] = (out[-1][0], q)
            else:
                out.append((p, q))
    return out


def _runs(pts: list[Vec2], polygon: list[Vec2]) -> tuple[list[list[Vec2]], bool]:
    """Runs of the polyline inside the polygon, and whether the polyline lies wholly inside as one piece."""
    runs: list[list[Vec2]] = []
    run: list[Vec2] = []
    whole = True
    for a, b in zip(pts, pts[1:]):
        pieces = clip_segment_to_polygon(a, b, polygon)
        if len(pieces) != 1 or math.dist(pieces[0][0], a) > 1e-7 or math.dist(pieces[0][1], b) > 1e-7:
            whole = False
        if not pieces:
            if len(run) >= 2:
                runs.append(run)
            run = []
            continue
        for p, q in pieces:
            if run and math.dist(run[-1], p) < 1e-7:
                run.append(q)
            else:
                if len(run) >= 2:
                    runs.append(run)
                run = [p, q]
    if len(run) >= 2:
        runs.append(run)
    return runs, whole


def clip_curves_to_polygon(curves: Iterable[Curve], polygon: list[Vec2]) -> list[Curve]:
    """The parts of the curves inside the polygon; curves that lie wholly inside are returned unchanged."""
    out: list[Curve] = []
    for curve in curves:
        if curve[0] == "line":
            for p, q in clip_segment_to_polygon(curve[1], curve[2], polygon):
                out.append(("line", p, q))
            continue
        pts = curve_points(curve, 3.0)
        runs, whole = _runs(pts, polygon)
        if whole and runs:
            out.append(curve)
            continue
        for run in runs:
            out.append(("poly", tuple(run)))
    return out


# -- bands (broken views) ------------------------------------------------------------------------------------------------------


def _inside_band(v: float, lo: float, hi: float) -> bool:
    return lo + 1e-9 < v < hi - 1e-9


def clip_segment_outside_band(a: Vec2, b: Vec2, axis: int, lo: float, hi: float) -> list[tuple[Vec2, Vec2]]:
    """The parts of a segment whose ``axis`` coordinate is not strictly inside (lo, hi)."""
    va, vb = a[axis], b[axis]
    ts = [0.0, 1.0]
    if abs(vb - va) > _EPS:
        for bound in (lo, hi):
            t = (bound - va) / (vb - va)
            if 0.0 < t < 1.0:
                ts.append(t)
    ts.sort()
    out: list[tuple[Vec2, Vec2]] = []
    for t0, t1 in zip(ts, ts[1:]):
        if t1 - t0 < 1e-9:
            continue
        mid = va + (vb - va) * (t0 + t1) / 2
        if _inside_band(mid, lo, hi):
            continue
        p = (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0)
        q = (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)
        out.append((p, q))
    return out


def _arc_crossings(centre: Vec2, radius: float, axis: int, value: float) -> list[float]:
    """Angles (degrees, 0..360) where the circle meets the line ``coordinate[axis] == value``."""
    d = value - centre[axis]
    if abs(d) >= radius - 1e-9:
        return []
    base = math.degrees(math.acos(d / radius))
    angles = [base, -base] if axis == 0 else [90.0 - base, 90.0 + base]
    return [a % 360.0 for a in angles]


def _clip_round_curve(curve: Curve, axis: int, lo: float, hi: float) -> list[Curve]:
    centre, radius = curve[1], curve[2]
    if curve[0] == "circle":
        start, sweep = 0.0, 360.0
    else:
        start = curve[3] % 360.0
        sweep = (curve[4] - curve[3]) % 360.0 or 360.0
    marks = {0.0}
    for bound in (lo, hi):
        for ang in _arc_crossings(centre, radius, axis, bound):
            rel = (ang - start) % 360.0
            if 1e-7 < rel < sweep - 1e-7:
                marks.add(rel)
    cuts = sorted(marks) + [sweep]
    pieces: list[tuple[float, float]] = []
    for r0, r1 in zip(cuts, cuts[1:]):
        if r1 - r0 < 1e-7:
            continue
        mid = math.radians(start + (r0 + r1) / 2)
        value = centre[axis] + radius * (math.cos(mid) if axis == 0 else math.sin(mid))
        if _inside_band(value, lo, hi):
            continue
        if pieces and abs(pieces[-1][1] - r0) < 1e-7:
            pieces[-1] = (pieces[-1][0], r1)
        else:
            pieces.append((r0, r1))
    if not pieces:
        return []
    if len(pieces) == 1 and abs(pieces[0][1] - pieces[0][0] - 360.0) < 1e-6 and curve[0] == "circle":
        return [curve]
    if curve[0] == "circle" and len(pieces) > 1 and abs(pieces[0][0]) < 1e-7 and abs(pieces[-1][1] - 360.0) < 1e-7:
        # the circle's start point is inside a kept run: join the last piece with the first
        last = pieces.pop()
        pieces[0] = (last[0] - 360.0, pieces[0][1])
    return [("arc", centre, radius, (start + r0) % 360.0, (start + r1) % 360.0) for r0, r1 in pieces]


def clip_curves_outside_band(curves: Iterable[Curve], axis: int, lo: float, hi: float) -> list[Curve]:
    """Remove the part of every curve that lies in the band ``lo < coordinate[axis] < hi`` (a broken view's removed strip)."""
    out: list[Curve] = []
    for curve in curves:
        kind = curve[0]
        if kind == "line":
            for p, q in clip_segment_outside_band(curve[1], curve[2], axis, lo, hi):
                out.append(("line", p, q))
        elif kind == "poly":
            run: list[Vec2] = []
            for a, b in zip(curve[1], curve[1][1:]):
                pieces = clip_segment_outside_band(a, b, axis, lo, hi)
                if not pieces and len(run) >= 2:
                    out.append(("poly", tuple(run)))
                    run = []
                for p, q in pieces:
                    if run and math.dist(run[-1], p) < 1e-7:
                        run.append(q)
                    else:
                        if len(run) >= 2:
                            out.append(("poly", tuple(run)))
                        run = [p, q]
            if len(run) >= 2:
                out.append(("poly", tuple(run)))
        else:
            out.extend(_clip_round_curve(curve, axis, lo, hi))
    return out
