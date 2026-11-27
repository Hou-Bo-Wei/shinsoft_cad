"""2D curve math behind the sketch editing operations (trim, extend, offset, ...).

Pure geometry on plain tuples: a segment, a full circle and a counterclockwise
arc, plus the intersections between them and the parameter of a point along a
curve. No sketch model, no GUI.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Vec2 = tuple[float, float]

TWO_PI = 2.0 * math.pi
#: Length tolerance (mm) used to decide that two points / a point and a curve coincide.
LEN_TOL = 1e-7


@dataclass(frozen=True)
class Seg:
    a: Vec2
    b: Vec2

    @property
    def length(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])


@dataclass(frozen=True)
class Circ:
    c: Vec2
    r: float


@dataclass(frozen=True)
class ArcCurve:
    """Counterclockwise arc: starts at angle ``a0`` and sweeps ``sweep`` radians (0 < sweep <= 2 pi)."""

    c: Vec2
    r: float
    a0: float
    sweep: float

    @property
    def start(self) -> Vec2:
        return point_on_circle(self.c, self.r, self.a0)

    @property
    def end(self) -> Vec2:
        return point_on_circle(self.c, self.r, self.a0 + self.sweep)


Curve = Seg | Circ | ArcCurve


def dist(a: Vec2, b: Vec2) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def sub(a: Vec2, b: Vec2) -> Vec2:
    return (a[0] - b[0], a[1] - b[1])


def add(a: Vec2, b: Vec2) -> Vec2:
    return (a[0] + b[0], a[1] + b[1])


def scale(a: Vec2, k: float) -> Vec2:
    return (a[0] * k, a[1] * k)


def dot(a: Vec2, b: Vec2) -> float:
    return a[0] * b[0] + a[1] * b[1]


def cross(a: Vec2, b: Vec2) -> float:
    return a[0] * b[1] - a[1] * b[0]


def unit(a: Vec2) -> Vec2:
    n = math.hypot(a[0], a[1])
    if n == 0.0:
        raise ValueError("zero vector")
    return (a[0] / n, a[1] / n)


def left_normal(a: Vec2) -> Vec2:
    """Unit vector turned 90 degrees counterclockwise from ``a``."""
    u = unit(a)
    return (-u[1], u[0])


def lerp(a: Vec2, b: Vec2, t: float) -> Vec2:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def point_on_circle(c: Vec2, r: float, angle: float) -> Vec2:
    return (c[0] + r * math.cos(angle), c[1] + r * math.sin(angle))


def angle_of(c: Vec2, p: Vec2) -> float:
    return math.atan2(p[1] - c[1], p[0] - c[0])


def arc_from_points(c: Vec2, start: Vec2, end: Vec2) -> ArcCurve:
    """The counterclockwise arc around ``c`` from ``start`` to ``end`` (a full circle when they coincide)."""
    a0 = angle_of(c, start)
    sweep = (angle_of(c, end) - a0) % TWO_PI
    if sweep < 1e-12:
        sweep = TWO_PI
    return ArcCurve(c, dist(c, start), a0, sweep)


def arc_param(arc: ArcCurve, p: Vec2) -> float:
    """Angle travelled from the arc start to the direction of ``p`` (in [0, 2 pi))."""
    return (angle_of(arc.c, p) - arc.a0) % TWO_PI


def circle_param(circle: Circ, p: Vec2) -> float:
    return angle_of(circle.c, p) % TWO_PI


def seg_param(seg: Seg, p: Vec2) -> float:
    d = sub(seg.b, seg.a)
    n2 = dot(d, d)
    if n2 == 0.0:
        return 0.0
    return dot(sub(p, seg.a), d) / n2


def param_on(curve: Curve, p: Vec2) -> float:
    """Parameter of the point of the curve closest in direction to ``p`` (segment: t in [0, 1])."""
    if isinstance(curve, Seg):
        return seg_param(curve, p)
    if isinstance(curve, ArcCurve):
        return arc_param(curve, p)
    return circle_param(curve, p)


def param_span(curve: Curve) -> float:
    """Largest parameter value of the curve (1 for a segment, the sweep for an arc, 2 pi for a circle)."""
    if isinstance(curve, Seg):
        return 1.0
    if isinstance(curve, ArcCurve):
        return curve.sweep
    return TWO_PI


def point_at(curve: Curve, param: float) -> Vec2:
    if isinstance(curve, Seg):
        return lerp(curve.a, curve.b, param)
    if isinstance(curve, ArcCurve):
        return point_on_circle(curve.c, curve.r, curve.a0 + param)
    return point_on_circle(curve.c, curve.r, param)


def param_tolerance(curve: Curve) -> float:
    """``LEN_TOL`` expressed in the curve's own parameter."""
    if isinstance(curve, Seg):
        return LEN_TOL / max(curve.length, 1e-12)
    return LEN_TOL / max(curve.r, 1e-12)


def closest_param(curve: Curve, p: Vec2) -> float:
    """Parameter of the point of the (finite) curve nearest to ``p``."""
    if isinstance(curve, Seg):
        return min(1.0, max(0.0, seg_param(curve, p)))
    if isinstance(curve, Circ):
        return circle_param(curve, p)
    s = arc_param(curve, p)
    if s <= curve.sweep:
        return s
    # outside the span: the nearer end
    if dist(p, curve.start) <= dist(p, curve.end):
        return 0.0
    return curve.sweep


def distance_to(curve: Curve, p: Vec2) -> float:
    """Distance from ``p`` to the finite curve."""
    return dist(p, point_at(curve, closest_param(curve, p)))


def _on_arc(arc: ArcCurve, p: Vec2, tol: float) -> bool:
    s = arc_param(arc, p)
    ang_tol = tol / max(arc.r, 1e-12)
    return s <= arc.sweep + ang_tol or s >= TWO_PI - ang_tol


def _line_line(a: Seg, b: Seg, ext_a: bool, ext_b: bool) -> list[Vec2]:
    d1, d2 = sub(a.b, a.a), sub(b.b, b.a)
    denom = cross(d1, d2)
    if abs(denom) < 1e-12 * max(1.0, dot(d1, d1) ** 0.5 * dot(d2, d2) ** 0.5):
        return []
    w = sub(b.a, a.a)
    t = cross(w, d2) / denom
    u = cross(w, d1) / denom
    ta, tb = param_tolerance(a), param_tolerance(b)
    if not ext_a and not (-ta <= t <= 1.0 + ta):
        return []
    if not ext_b and not (-tb <= u <= 1.0 + tb):
        return []
    return [lerp(a.a, a.b, t)]


def _line_circle(seg: Seg, c: Vec2, r: float, ext_seg: bool) -> list[Vec2]:
    d = sub(seg.b, seg.a)
    f = sub(seg.a, c)
    qa = dot(d, d)
    if qa == 0.0:
        return []
    qb = 2.0 * dot(f, d)
    qc = dot(f, f) - r * r
    disc = qb * qb - 4.0 * qa * qc
    scale_ref = max(r * r, 1.0)
    if disc < -1e-9 * scale_ref * qa:
        return []
    disc = max(disc, 0.0)
    root = math.sqrt(disc)
    ts = {(-qb - root) / (2.0 * qa), (-qb + root) / (2.0 * qa)} if root > 1e-12 * max(abs(qb), 1.0) else {-qb / (2.0 * qa)}
    tol = param_tolerance(seg)
    points = []
    for t in sorted(ts):
        if ext_seg or -tol <= t <= 1.0 + tol:
            p = lerp(seg.a, seg.b, t)
            # land exactly on the circle
            points.append(point_on_circle(c, r, angle_of(c, p)))
    return points


def _circle_circle(c1: Vec2, r1: float, c2: Vec2, r2: float) -> list[Vec2]:
    d = dist(c1, c2)
    if d < 1e-12:
        return []
    if d > r1 + r2 + LEN_TOL or d < abs(r1 - r2) - LEN_TOL:
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2.0 * d)
    h2 = r1 * r1 - a * a
    h = math.sqrt(h2) if h2 > 0.0 else 0.0
    ex, ey = (c2[0] - c1[0]) / d, (c2[1] - c1[1]) / d
    mx, my = c1[0] + a * ex, c1[1] + a * ey
    if h < 1e-9 * max(r1, 1.0):
        return [(mx, my)]
    return [(mx - h * ey, my + h * ex), (mx + h * ey, my - h * ex)]


def intersect(a: Curve, b: Curve, *, ext_a: bool = False, ext_b: bool = False) -> list[Vec2]:
    """Intersection points of two curves.

    ``ext_a`` / ``ext_b`` extend that curve to an infinite line (segment) or a full
    circle (arc). Collinear overlaps and concentric circles give no points.
    """
    if isinstance(a, Seg) and isinstance(b, Seg):
        return _line_line(a, b, ext_a, ext_b)
    if isinstance(a, Seg):
        points = _line_circle(a, b.c, b.r, ext_a)  # type: ignore[union-attr]
        if isinstance(b, ArcCurve) and not ext_b:
            points = [p for p in points if _on_arc(b, p, LEN_TOL)]
        return points
    if isinstance(b, Seg):
        return intersect(b, a, ext_a=ext_b, ext_b=ext_a)
    points = _circle_circle(a.c, a.r, b.c, b.r)
    if isinstance(a, ArcCurve) and not ext_a:
        points = [p for p in points if _on_arc(a, p, LEN_TOL)]
    if isinstance(b, ArcCurve) and not ext_b:
        points = [p for p in points if _on_arc(b, p, LEN_TOL)]
    return points


def dedupe(points: list[Vec2], tol: float = LEN_TOL) -> list[Vec2]:
    out: list[Vec2] = []
    for p in points:
        if all(dist(p, q) > tol for q in out):
            out.append(p)
    return out


def tangent_directions_at(curve: Curve, p: Vec2) -> Vec2:
    """Unit tangent (direction of increasing parameter) of the curve at ``p``."""
    if isinstance(curve, Seg):
        return unit(sub(curve.b, curve.a))
    radial = unit(sub(p, curve.c))
    return (-radial[1], radial[0])


def reflect(p: Vec2, a: Vec2, b: Vec2) -> Vec2:
    """Mirror image of ``p`` in the line through ``a`` and ``b``."""
    d = unit(sub(b, a))
    w = sub(p, a)
    along = dot(w, d)
    foot = (a[0] + d[0] * along, a[1] + d[1] * along)
    return (2.0 * foot[0] - p[0], 2.0 * foot[1] - p[1])


def rotate(p: Vec2, center: Vec2, angle: float) -> Vec2:
    ca, sa = math.cos(angle), math.sin(angle)
    x, y = p[0] - center[0], p[1] - center[1]
    return (center[0] + x * ca - y * sa, center[1] + x * sa + y * ca)


def circumcircle(a: Vec2, b: Vec2, c: Vec2) -> tuple[Vec2, float] | None:
    """Centre and radius of the circle through three points, or None when they are collinear."""
    d = 2.0 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    scale_ref = max(dist(a, b), dist(b, c), dist(a, c), 1e-12)
    if abs(d) < 1e-9 * scale_ref * scale_ref:
        return None
    a2, b2, c2 = dot(a, a), dot(b, b), dot(c, c)
    ux = (a2 * (b[1] - c[1]) + b2 * (c[1] - a[1]) + c2 * (a[1] - b[1])) / d
    uy = (a2 * (c[0] - b[0]) + b2 * (a[0] - c[0]) + c2 * (b[0] - a[0])) / d
    return (ux, uy), dist((ux, uy), a)
