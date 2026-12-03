"""Curve geometry of a 3D sketch: arc through three points, spline sampling, chains of joined curves."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from shincad.sketch3d.model import Curve3, Sketch3DError

if TYPE_CHECKING:
    from shincad.sketch3d.model import Sketch3D

__all__ = [
    "arc_center_radius",
    "arc_polyline",
    "arc_tangents",
    "chains_of",
    "curves_of",
    "spline_edge",
]

Vec3 = tuple[float, float, float]
JOIN_TOL = 1e-5
ARC_STEP_DEG = 5.0


def _v(p: Vec3) -> np.ndarray:
    return np.array(p, dtype=float)


def arc_center_radius(a: Vec3, m: Vec3, b: Vec3) -> tuple[Vec3, float, Vec3] | None:
    """Centre, radius and unit normal of the circle through three points; ``None`` when they are collinear."""
    pa, pm, pb = _v(a), _v(m), _v(b)
    u, v = pm - pa, pb - pa
    w = np.cross(u, v)
    w2 = float(np.dot(w, w))
    if w2 < 1e-18:
        return None
    center = pa + (np.dot(v, v) * np.cross(w, u) + np.dot(u, u) * np.cross(v, w)) / (2.0 * w2)
    radius = float(np.linalg.norm(pa - center))
    normal = w / math.sqrt(w2)
    return (float(center[0]), float(center[1]), float(center[2])), radius, (float(normal[0]), float(normal[1]), float(normal[2]))


def arc_polyline(a: Vec3, m: Vec3, b: Vec3, step_deg: float = ARC_STEP_DEG) -> list[Vec3]:
    """Points along the arc start -> mid -> end (a straight segment when the three points are collinear)."""
    info = arc_center_radius(a, m, b)
    if info is None:
        return [a, b]
    center, radius, normal = info
    c, n = _v(center), _v(normal)
    x_axis = (_v(a) - c) / radius
    y_axis = np.cross(n, x_axis)

    def angle_of(p: Vec3) -> float:
        d = _v(p) - c
        return math.atan2(float(np.dot(d, y_axis)), float(np.dot(d, x_axis)))

    theta_m = angle_of(m) % (2 * math.pi)
    theta_b = angle_of(b) % (2 * math.pi)
    # the arc runs counter-clockwise (about ``normal``) from a through m to b when m comes first, else clockwise
    if theta_m < theta_b:
        sweep = theta_b
    else:
        sweep = theta_b - 2 * math.pi
    steps = max(2, int(math.ceil(abs(sweep) / math.radians(step_deg))))
    points = []
    for i in range(steps + 1):
        t = sweep * i / steps
        p = c + radius * (math.cos(t) * x_axis + math.sin(t) * y_axis)
        points.append((float(p[0]), float(p[1]), float(p[2])))
    points[0], points[-1] = a, b
    return points


def arc_tangents(a: Vec3, m: Vec3, b: Vec3) -> tuple[Vec3, Vec3]:
    """Unit tangent at the start and at the end, both pointing along the arc direction start -> end."""
    pts = arc_polyline(a, m, b)
    def unit(d: np.ndarray) -> Vec3:
        n = float(np.linalg.norm(d)) or 1.0
        return (float(d[0] / n), float(d[1] / n), float(d[2] / n))
    return unit(_v(pts[1]) - _v(pts[0])), unit(_v(pts[-1]) - _v(pts[-2]))


def spline_edge(points: list[Vec3], closed: bool = False):  # type: ignore[no-untyped-def]
    """A cadquery edge through the points (a periodic one when ``closed``)."""
    import cadquery

    vectors = [cadquery.Vector(*p) for p in points]
    if closed and len(vectors) >= 3:
        return cadquery.Edge.makeSpline(vectors, periodic=True)
    return cadquery.Edge.makeSpline(vectors)


def _spline_polyline(points: list[Vec3], closed: bool) -> list[Vec3]:
    if len(points) == 2 and not closed:
        return list(points)
    edge = spline_edge(points, closed)
    count = max(24, 12 * len(points))
    ts = np.linspace(0.0, 1.0, count)
    positions = [edge.positionAt(float(t)) for t in ts]
    result = [(p.x, p.y, p.z) for p in positions]
    result[0] = points[0]
    result[-1] = points[0] if closed and len(points) >= 3 else points[-1]
    return result


def _length(poly: list[Vec3]) -> float:
    return float(sum(math.dist(p, q) for p, q in zip(poly, poly[1:])))


def curves_of(sketch: "Sketch3D", include_construction: bool = False) -> list[Curve3]:
    """Tessellated curves of the sketch (lines first, then arcs, then splines)."""
    result: list[Curve3] = []
    for line in sketch.lines.values():
        if line.construction and not include_construction:
            continue
        a, b = sketch.points[line.p1].xyz, sketch.points[line.p2].xyz
        result.append(Curve3(line.id, "line", a, b, [a, b], math.dist(a, b), line.construction, line.p1, line.p2))
    for arc in sketch.arcs.values():
        if arc.construction and not include_construction:
            continue
        a, m, b = (sketch.points[i].xyz for i in (arc.start, arc.mid, arc.end))
        poly = arc_polyline(a, m, b)
        result.append(Curve3(arc.id, "arc", a, b, poly, _length(poly), arc.construction, arc.start, arc.end))
    for spline in sketch.splines.values():
        if spline.construction and not include_construction:
            continue
        pts = [sketch.points[i].xyz for i in spline.points]
        try:
            poly = _spline_polyline(pts, spline.closed)
        except Exception as exc:  # noqa: BLE001  (a degenerate spline must not break the whole sketch)
            raise Sketch3DError(f"雲形線 {spline.id} 無法建立：{exc}") from None
        first, last = spline.points[0], spline.points[-1]
        if spline.closed and len(pts) >= 3:
            last = first
        result.append(Curve3(spline.id, "spline", poly[0], poly[-1], poly, _length(poly), spline.construction, first, last))
    return result


def chains_of(curves: list[Curve3]) -> list[list[Curve3]]:
    """Group curves into chains that touch end to end; every curve is oriented along its chain."""
    remaining = list(curves)
    chains: list[list[Curve3]] = []
    while remaining:
        chain = [remaining.pop(0)]
        grew = True
        while grew:
            grew = False
            for curve in list(remaining):
                head, tail = chain[0].start, chain[-1].end
                if math.dist(curve.start, tail) <= JOIN_TOL:
                    chain.append(curve)
                elif math.dist(curve.end, tail) <= JOIN_TOL:
                    chain.append(curve.reversed())
                elif math.dist(curve.end, head) <= JOIN_TOL:
                    chain.insert(0, curve)
                elif math.dist(curve.start, head) <= JOIN_TOL:
                    chain.insert(0, curve.reversed())
                else:
                    continue
                remaining.remove(curve)
                grew = True
        chains.append(chain)
    return chains
