"""Contour extraction: closed loops, holes and OCC faces from 2D sketch entities.

Endpoints are clustered by geometric distance (not Point ids) so coincident
geometry still chains into loops.
"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass, field
from typing import Any, NoReturn

import cadquery as cq

from . import spline as spl
from .errors import SketchError, SketchProfileError
from .model import Arc, Circle, Ellipse, Line, Point, Sketch, Spline

_TWO_PI = 2.0 * math.pi
_CONTACT_TOL = 1e-9
_MIN_LOOP_AREA = 1e-9
_FULL_SWEEP_ANGLE_TOL = 1e-9
_AREA_ABS_TOL = 1e-6
_AREA_REL_TOL = 1e-6
# 弧掃過角低於此值但端點仍在容差內分離時視為退化（半徑相對弦長極大）。
_DEGENERATE_SWEEP_TOL = 1e-6
# 面積用的累積概括：依附性驗證本應相對 snap 位移量有比例餘裕，取保守係數 10。
_SNAP_AREA_FACTOR = 10.0


@dataclass(frozen=True)
class LoopSegment:
    """One segment of a loop: entity id and whether the walk goes against its definition."""

    entity_id: str
    reversed: bool


@dataclass
class Loop:
    """A closed contour, normalized counterclockwise with positive area."""

    segments: list[LoopSegment] = field(default_factory=list)
    area: float = 0.0
    is_circle: bool = False

    @property
    def entity_ids(self) -> list[str]:
        return [seg.entity_id for seg in self.segments]


@dataclass
class Profile:
    """An outer loop together with the holes inside it."""

    outer: Loop
    holes: list[Loop] = field(default_factory=list)

    @property
    def area(self) -> float:
        return self.outer.area - sum(hole.area for hole in self.holes)


@dataclass
class ProfileSet:
    """All closed profiles of a sketch plus ids of entities not forming loops.

    Entities whose two endpoints tie into the same cluster node (zero-length
    lines) are discarded outright and never listed here.
    """

    profiles: list[Profile] = field(default_factory=list)
    open_entities: list[str] = field(default_factory=list)


@dataclass
class _Curve:
    """Geometric description of one usable sketch entity."""

    entity_id: str
    kind: str  # "line" or "arc" (circles are arcs with a full sweep)
    a: tuple[float, float]
    b: tuple[float, float]
    center: tuple[float, float] = (0.0, 0.0)
    radius: float = 0.0
    a0: float = 0.0
    sweep: float = 0.0
    #: kind "poly" (spline, ellipse): dense polyline from ``a`` to ``b`` and the exact
    #: integral of 1/2 (x dy - y dx) along the true curve (origin (0, 0)).
    pts: tuple[tuple[float, float], ...] = ()
    green: float = 0.0

    @property
    def is_full_circle(self) -> bool:
        return self.kind == "arc" and self.sweep >= _TWO_PI - _FULL_SWEEP_ANGLE_TOL


#: Chords per Bezier segment / per full turn of an ellipse in the polylines used for loop checks.
_SPLINE_SAMPLES = 24
_ELLIPSE_SAMPLES = 128


def _poly_curve(sketch: Sketch, entity: Spline | Ellipse, point_xy) -> _Curve:  # type: ignore[no-untyped-def]
    try:
        if isinstance(entity, Spline):
            segments = sketch.spline_segments(entity)
            pts = spl.sample_segments(segments, _SPLINE_SAMPLES)
            a = point_xy(entity.points[0])
            b = a if entity.closed else point_xy(entity.points[-1])
            green = spl.segments_area(segments)
        else:
            geom = sketch.ellipse_geometry(entity)
            t0, sweep = sketch.ellipse_span(entity)
            pts = geom.sample(t0, sweep, _ELLIPSE_SAMPLES)
            if entity.partial:
                a, b = point_xy(entity.start), point_xy(entity.end)
            else:
                a = b = point_xy(entity.major)
            green = geom.area_integral(t0, sweep)
    except SketchError as exc:
        raise SketchProfileError(str(exc)) from exc
    pts_list = list(pts)
    pts_list[0], pts_list[-1] = a, b
    return _Curve(entity_id=entity.id, kind="poly", a=a, b=b, pts=tuple(pts_list), green=green)


def _curve_of(sketch: Sketch, entity: Line | Arc | Circle | Spline | Ellipse) -> _Curve:
    def point_xy(pid: str) -> tuple[float, float]:
        pt = sketch.get(pid)
        if not isinstance(pt, Point):
            raise SketchProfileError(f"實體 {entity.id} 引用的「{pid}」不是 Point")
        return (pt.x, pt.y)

    if isinstance(entity, (Spline, Ellipse)):
        return _poly_curve(sketch, entity, point_xy)

    if isinstance(entity, Line):
        a = point_xy(entity.p1)
        b = point_xy(entity.p2)
        return _Curve(entity_id=entity.id, kind="line", a=a, b=b)
    if isinstance(entity, Circle):
        c = point_xy(entity.center)
        return _Curve(
            entity_id=entity.id,
            kind="arc",
            a=c,
            b=c,
            center=c,
            radius=entity.radius,
            a0=0.0,
            sweep=_TWO_PI,
        )
    if isinstance(entity, Arc):
        s = point_xy(entity.start)
        e = point_xy(entity.end)
        c = point_xy(entity.center)
        r = math.hypot(s[0] - c[0], s[1] - c[1])
        a0 = math.atan2(s[1] - c[1], s[0] - c[0])
        a1 = math.atan2(e[1] - c[1], e[0] - c[0])
        sweep = (a1 - a0) % _TWO_PI
        return _Curve(
            entity_id=entity.id,
            kind="arc",
            a=s,
            b=e,
            center=c,
            radius=r,
            a0=a0,
            sweep=sweep,
        )
    raise SketchProfileError(f"實體 {entity.id} 不是可組成輪廓的 Line/Arc/Circle/Spline/Ellipse")


class _Clusterer:
    """Union endpoints by geometric distance; transitive chains join automatically."""

    def __init__(self, tol: float) -> None:
        self._tol = tol
        self._reps: list[tuple[float, float]] = []

    def cluster(self, xy: tuple[float, float]) -> tuple[float, float]:
        for rep in self._reps:
            if math.hypot(xy[0] - rep[0], xy[1] - rep[1]) <= self._tol:
                return rep
        self._reps.append(xy)
        return xy


def _angle_in_range(q: float, a0: float, sweep: float) -> bool:
    return ((q - a0) % _TWO_PI) <= sweep + 1e-12


def _arc_bbox(curve: _Curve) -> tuple[float, float, float, float]:
    c, r = curve.center, curve.radius
    xs = [c[0] + r * math.cos(curve.a0), c[0] + r * math.cos(curve.a0 + curve.sweep)]
    ys = [c[1] + r * math.sin(curve.a0), c[1] + r * math.sin(curve.a0 + curve.sweep)]
    for k in range(4):
        q = k * math.pi / 2.0
        if _angle_in_range(q, curve.a0, curve.sweep) and curve.sweep < _TWO_PI - _FULL_SWEEP_ANGLE_TOL:
            xs.append(c[0] + r * math.cos(q))
            ys.append(c[1] + r * math.sin(q))
    if curve.sweep >= _TWO_PI - _FULL_SWEEP_ANGLE_TOL:
        xs = [c[0] - r, c[0] + r]
        ys = [c[1] - r, c[1] + r]
    return (min(xs), min(ys), max(xs), max(ys))


def _point_seg_distance(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 <= 0.0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2
    t = max(0.0, min(1.0, t))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _point_arc_distance(p: tuple[float, float], curve: _Curve) -> float:
    c, r = curve.center, curve.radius
    dc = math.hypot(p[0] - c[0], p[1] - c[1])
    if dc <= 1e-15:
        return r
    q = math.atan2(p[1] - c[1], p[0] - c[0])
    if _angle_in_range(q, curve.a0, curve.sweep):
        return abs(dc - r)
    ax = c[0] + r * math.cos(curve.a0)
    ay = c[1] + r * math.sin(curve.a0)
    bx = c[0] + r * math.cos(curve.a0 + curve.sweep)
    by = c[1] + r * math.sin(curve.a0 + curve.sweep)
    return min(math.hypot(p[0] - ax, p[1] - ay), math.hypot(p[0] - bx, p[1] - by))


def _seg_seg_distance(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> float:
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    denom = r[0] * s[1] - r[1] * s[0]
    if abs(denom) > 1e-9 * math.hypot(*r) * math.hypot(*s):
        qp = (c[0] - a[0], c[1] - a[1])
        t = (qp[0] * s[1] - qp[1] * s[0]) / denom
        u = (qp[0] * r[1] - qp[1] * r[0]) / denom
        if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
            return 0.0
    return min(
        _point_seg_distance(a, c, d),
        _point_seg_distance(b, c, d),
        _point_seg_distance(c, a, b),
        _point_seg_distance(d, a, b),
    )


def _seg_arc_distance(a: tuple[float, float], b: tuple[float, float], curve: _Curve) -> float:
    best = min(
        _point_seg_distance((curve.center[0] + curve.radius * math.cos(curve.a0), curve.center[1] + curve.radius * math.sin(curve.a0)), a, b),
        _point_seg_distance((curve.center[0] + curve.radius * math.cos(curve.a0 + curve.sweep), curve.center[1] + curve.radius * math.sin(curve.a0 + curve.sweep)), a, b),
    )
    best = min(best, _point_arc_distance(a, curve), _point_arc_distance(b, curve))
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    fx = a[0] - curve.center[0]
    fy = a[1] - curve.center[1]
    qa = dx * dx + dy * dy
    qb = 2.0 * (fx * dx + fy * dy)
    qc = fx * fx + fy * fy - curve.radius * curve.radius
    if qa > 0.0:
        disc = qb * qb - 4.0 * qa * qc
        if disc >= 0.0:
            root = math.sqrt(disc)
            for t in ((-qb - root) / (2.0 * qa), (-qb + root) / (2.0 * qa)):
                if 0.0 <= t <= 1.0:
                    hx = a[0] + t * dx
                    hy = a[1] + t * dy
                    if _angle_in_range(math.atan2(hy - curve.center[1], hx - curve.center[0]), curve.a0, curve.sweep):
                        return 0.0
        t_star = -qb / (2.0 * qa)
        if 0.0 < t_star < 1.0:
            px = a[0] + t_star * dx
            py = a[1] + t_star * dy
            if _angle_in_range(math.atan2(py - curve.center[1], px - curve.center[0]), curve.a0, curve.sweep):
                best = min(best, abs(math.hypot(px - curve.center[0], py - curve.center[1]) - curve.radius))
    return best


def _arc_arc_distance(u: _Curve, v: _Curve) -> float:
    best = math.inf
    c1, r1 = u.center, u.radius
    c2, r2 = v.center, v.radius
    d = math.hypot(c2[0] - c1[0], c2[1] - c1[1])
    if d <= _CONTACT_TOL:
        # a full circle's .a/.b is its center point, not a rim endpoint; feeding the
        # center into _point_arc_distance would falsely report contact through the rim
        if not u.is_full_circle and not v.is_full_circle:
            best = min(
                _point_arc_distance(u.a, v),
                _point_arc_distance(u.b, v),
                _point_arc_distance(v.a, u),
                _point_arc_distance(v.b, u),
            )
        elif abs(r1 - r2) <= _CONTACT_TOL:
            best = min(best, 0.0)
        else:
            best = min(best, abs(r1 - r2))
        # concentric: touching iff radii are equal and angle ranges overlap
        if abs(r1 - r2) <= _CONTACT_TOL:
            if u.sweep >= _TWO_PI - _FULL_SWEEP_ANGLE_TOL or v.sweep >= _TWO_PI - _FULL_SWEEP_ANGLE_TOL:
                return 0.0
            if _angle_in_range(v.a0, u.a0, u.sweep) or _angle_in_range(v.a0 + v.sweep, u.a0, u.sweep) or (
                _angle_in_range(u.a0, v.a0, v.sweep) or _angle_in_range(u.a0 + u.sweep, v.a0, v.sweep)
            ):
                if v.sweep > 0.0:
                    return 0.0
        return best
    # a full circle's .a/.b is its center point, not a rim endpoint; feeding the
    # center into _point_arc_distance would falsely report contact through the rim
    if not u.is_full_circle:
        best = min(
            _point_arc_distance(u.a, v),
            _point_arc_distance(u.b, v),
        )
    if not v.is_full_circle:
        best = min(
            _point_arc_distance(v.a, u),
            _point_arc_distance(v.b, u),
        )
    ux = (c2[0] - c1[0]) / d
    uy = (c2[1] - c1[1]) / d
    # circle-circle intersection points
    a_term = (r1 * r1 - r2 * r2 + d * d) / (2.0 * d)
    h2 = r1 * r1 - a_term * a_term
    if h2 >= 0.0:
        h = math.sqrt(h2)
        mx = c1[0] + a_term * ux
        my = c1[1] + a_term * uy
        for sign in (1.0, -1.0):
            px = mx + sign * h * (-uy)
            py = my + sign * h * ux
            qu = math.atan2(py - c1[1], px - c1[0])
            qv = math.atan2(py - c2[1], px - c2[0])
            if _angle_in_range(qu, u.a0, u.sweep) and _angle_in_range(qv, v.a0, v.sweep):
                return 0.0
    # closest pair of full circles along the center line, qualified by both angle ranges
    q_u = math.atan2(uy, ux)
    candidates = (
        (q_u, math.atan2(-uy, -ux), d - r1 - r2, d >= r1 + r2),
        (q_u, q_u, r1 - d - r2, r1 >= d + r2),
        (math.atan2(-uy, -ux), math.atan2(-uy, -ux), r2 - d - r1, r2 >= d + r1),
    )
    for qu, qv, value, valid in candidates:
        if valid and value >= -_CONTACT_TOL:
            if _angle_in_range(qu, u.a0, u.sweep) and _angle_in_range(qv, v.a0, v.sweep):
                best = min(best, value)
    # radial closest points: point of one circle nearest the other center
    for curves in ((u, v), (v, u)):
        first, second = curves
        toward = math.atan2(first.center[1] - second.center[1], first.center[0] - second.center[0])
        px = first.center[0] + first.radius * math.cos(toward)
        py = first.center[1] + first.radius * math.sin(toward)
        if _angle_in_range(toward, first.a0, first.sweep):
            q_second = math.atan2(py - second.center[1], px - second.center[0])
            if _angle_in_range(q_second, second.a0, second.sweep):
                best = min(best, abs(math.hypot(px - second.center[0], py - second.center[1]) - second.radius))
    return best


def _poly_segments(curve: _Curve) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    return list(zip(curve.pts, curve.pts[1:]))


def _poly_distance(u: _Curve, v: _Curve) -> float:
    """Distance between curves of which at least one is a polyline (spline / ellipse)."""
    bu, bv = _curves_bbox(u), _curves_bbox(v)
    gap_x = max(bu[0] - bv[2], bv[0] - bu[2], 0.0)
    gap_y = max(bu[1] - bv[3], bv[1] - bu[3], 0.0)
    if gap_x > 0.0 or gap_y > 0.0:
        return math.hypot(gap_x, gap_y)
    if u.kind != "poly":
        u, v = v, u
    best = math.inf
    for a, b in _poly_segments(u):
        lo_x, hi_x, lo_y, hi_y = min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])
        if v.kind == "poly":
            for c, d in _poly_segments(v):
                if (
                    min(c[0], d[0]) > hi_x + best or max(c[0], d[0]) < lo_x - best
                    or min(c[1], d[1]) > hi_y + best or max(c[1], d[1]) < lo_y - best
                ):
                    continue
                best = min(best, _seg_seg_distance(a, b, c, d))
        elif v.kind == "line":
            best = min(best, _seg_seg_distance(a, b, v.a, v.b))
        else:
            best = min(best, _seg_arc_distance(a, b, v))
        if best <= 0.0:
            return 0.0
    return best


def _curves_distance(u: _Curve, v: _Curve) -> float:
    if u.kind == "poly" or v.kind == "poly":
        return _poly_distance(u, v)
    if u.kind == "line" and v.kind == "line":
        return _seg_seg_distance(u.a, u.b, v.a, v.b)
    if u.kind == "line":
        return _seg_arc_distance(u.a, u.b, v)
    if v.kind == "line":
        return _seg_arc_distance(v.a, v.b, u)
    return _arc_arc_distance(u, v)


def _curves_bbox(curve: _Curve) -> tuple[float, float, float, float]:
    if curve.kind == "poly":
        xs = [p[0] for p in curve.pts]
        ys = [p[1] for p in curve.pts]
        return (min(xs), min(ys), max(xs), max(ys))
    if curve.kind == "line":
        return (
            min(curve.a[0], curve.b[0]),
            min(curve.a[1], curve.b[1]),
            max(curve.a[0], curve.b[0]),
            max(curve.a[1], curve.b[1]),
        )
    return _arc_bbox(curve)


def _bbox_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    tol: float,
) -> bool:
    return (
        a[0] <= b[2] + tol
        and b[0] <= a[2] + tol
        and a[1] <= b[3] + tol
        and b[1] <= a[3] + tol
    )


def _arc_shoelace(center: tuple[float, float], r: float, a0: float, sweep: float, ox: float, oy: float) -> float:
    cx, cy = center
    a1 = a0 + sweep
    return 0.5 * (
        r * (cx - ox) * (math.sin(a1) - math.sin(a0))
        - r * (cy - oy) * (math.cos(a1) - math.cos(a0))
        + r * r * sweep
    )


def _loop_area(curves: dict[str, _Curve], segments: list[LoopSegment]) -> float:
    # translate coordinates to the first segment's anchor before the shoelace sum;
    # near e.g. 1e9 the raw cross terms lose the ~1e1 mm² area to float rounding
    first = curves[segments[0].entity_id]
    ox, oy = first.a
    total = 0.0
    for seg in segments:
        curve = curves[seg.entity_id]
        if curve.kind == "line":
            a, b = (curve.b, curve.a) if seg.reversed else (curve.a, curve.b)
            total += 0.5 * ((a[0] - ox) * (b[1] - oy) - (b[0] - ox) * (a[1] - oy))
        elif curve.kind == "poly":
            forward = curve.green - 0.5 * (ox * (curve.b[1] - curve.a[1]) - oy * (curve.b[0] - curve.a[0]))
            total += -forward if seg.reversed else forward
        else:
            forward = _arc_shoelace(curve.center, curve.radius, curve.a0, curve.sweep, ox, oy)
            total += -forward if seg.reversed else forward
    return total


def _boundary_anchor(curves: dict[str, _Curve], loop: Loop) -> tuple[float, float]:
    """A point exactly on the loop's boundary to start parity rays from.

    Full-circle loops use a rim point instead of the center, otherwise a
    concentric ring of slightly smaller radius would wrongly report its rim
    outside the outer circle.
    """

    if loop.is_circle:
        curve = curves[loop.segments[0].entity_id]
        return (
            curve.center[0] + curve.radius * math.cos(curve.a0),
            curve.center[1] + curve.radius * math.sin(curve.a0),
        )
    seg = loop.segments[0]
    return _seg_start(curves[seg.entity_id], seg.reversed)


# Golden-ratio increment keeps ray directions spread out and away from axis
# alignment, which is where near-tangent grazing ambiguity is most likely.
_GOLDEN_FRAC = 0.6180339887498949
_RAY_COUNT = 32
_RAY_DIRECTIONS: list[tuple[float, float]] = [
    (math.cos(_TWO_PI * _GOLDEN_FRAC * (k + 1)), math.sin(_TWO_PI * _GOLDEN_FRAC * (k + 1)))
    for k in range(_RAY_COUNT)
]


def _ray_seg_crossing(
    origin: tuple[float, float],
    d: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
) -> bool | None:
    """Parity contribution of segment [a, b] for a ray from origin along d.

    Returns True/False for an unambiguous crossing/non-crossing, or None when
    the incidence is too close to the boundary to trust.
    """

    e = (b[0] - a[0], b[1] - a[1])
    w = (a[0] - origin[0], a[1] - origin[1])
    denom = d[0] * e[1] - d[1] * e[0]
    if abs(denom) <= 1e-9 * math.hypot(e[0], e[1]):
        return None
    t = (w[0] * e[1] - w[1] * e[0]) / denom
    if t < 1e-9:
        return False if t <= -1e-9 else None
    s = (w[0] * d[1] - w[1] * d[0]) / denom
    if 0.0 <= s <= 1.0:
        hit = (a[0] + s * e[0], a[1] + s * e[1])
        if min(
            math.hypot(hit[0] - a[0], hit[1] - a[1]),
            math.hypot(hit[0] - b[0], hit[1] - b[1]),
        ) < 1e-9:
            # Hit at a loop vertex shared with the neighbouring segment;
            # leave the decision to another ray direction.
            return None
        return True
    near = a if s < 0.0 else b
    wn = (near[0] - origin[0], near[1] - origin[1])
    along = wn[0] * d[0] + wn[1] * d[1]
    perp = abs(wn[0] * d[1] - wn[1] * d[0])
    if (perp if along >= 0.0 else math.hypot(wn[0], wn[1])) < 1e-9:
        return None
    return False


def _ray_arc_crossings(
    origin: tuple[float, float], d: tuple[float, float], curve: _Curve
) -> int | None:
    """Number of arc boundary points on the ray, or None when ambiguous."""

    c, r = curve.center, curve.radius
    f = (origin[0] - c[0], origin[1] - c[1])
    qb = 2.0 * (f[0] * d[0] + f[1] * d[1])
    qc = f[0] * f[0] + f[1] * f[1] - r * r
    disc = qb * qb - 4.0 * qc
    if disc < 0.0:
        # Ray never reaches the circle; sqrt(-disc)/2 is the marginal distance.
        return 0 if math.sqrt(-disc) / 2.0 > 1e-9 else None
    root = math.sqrt(disc)
    roots = ((-qb - root) / 2.0, (-qb + root) / 2.0)
    count = 0
    for t in roots:
        if t <= -1e-9:
            continue
        if t < 1e-9:
            # Hit essentially at the anchor itself: cannot classify.
            return None
        if curve.is_full_circle:
            # A tangent ray counts both roots; the doubled parity keeps the
            # total even, which is the correct answer for a closed full circle.
            count += 1
            continue
        px = origin[0] + t * d[0]
        py = origin[1] + t * d[1]
        if any(math.hypot(px - p[0], py - p[1]) < 1e-9 for p in (curve.a, curve.b)):
            # Hit at a loop vertex shared with the neighbouring segment;
            # leave the decision to another ray direction.
            return None
        q = math.atan2(py - c[1], px - c[0])
        rel = (q - curve.a0) % _TWO_PI
        if rel > curve.sweep:
            continue
        count += 1
    return count


def _check_tol(sketch: Sketch, tol: Any) -> float:
    if not isinstance(sketch, Sketch):
        raise SketchError(f"sketch 必須是 Sketch，收到：{sketch!r}")
    if isinstance(tol, bool) or not isinstance(tol, numbers.Real):
        raise SketchError(f"tol 必須是正的有限數值，收到：{tol!r}")
    value: float
    try:
        value = float(tol)
    except OverflowError:
        raise SketchError(f"tol 必須是正的有限數值，收到：{tol!r}") from None
    if not math.isfinite(value) or value <= 0.0:
        raise SketchError(f"tol 必須是正的有限數值，收到：{value!r}")
    if value > 1.0:
        raise SketchError(f"tol 不可大於 1.0，收到：{value!r}")
    return value


def _find_profiles_impl(sketch: Sketch, tol: Any) -> ProfileSet:
    tol = _check_tol(sketch, tol)

    curves: dict[str, _Curve] = {}
    for entity in sketch.entities.values():
        if entity.kind in ("point", "text"):  # text is turned into faces by ``sketch_to_faces``
            continue
        if getattr(entity, "construction", False):
            continue
        curves[entity.id] = _curve_of(sketch, entity)  # type: ignore[arg-type]

    clusterer = _Clusterer(tol)
    nodes: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
    for eid, curve in curves.items():
        nodes[eid] = (clusterer.cluster(curve.a), clusterer.cluster(curve.b))

    # closed single-entity loops: circles and arcs whose ends cluster together
    circle_loops: dict[str, Loop] = {}
    chained: dict[str, _Curve] = {}
    degenerate_open: list[str] = []
    for eid, curve in curves.items():
        na, nb = nodes[eid]
        same_node = math.hypot(na[0] - nb[0], na[1] - nb[1]) <= _CONTACT_TOL
        if curve.kind == "arc" and same_node:
            chord = math.hypot(curve.b[0] - curve.a[0], curve.b[1] - curve.a[1])
            if chord > 0.0 and curve.sweep < _DEGENERATE_SWEEP_TOL:
                raise SketchProfileError(
                    f"弧 {eid} 幾乎退化：半徑 {curve.radius:.9g} 相對於弦長 {chord:.3e} "
                    f"過大，掃過角僅 {curve.sweep:.3e} rad，無法可靠組成輪廓"
                )
            full = _Curve(
                entity_id=eid,
                kind="arc",
                a=curve.a,
                b=curve.a,
                center=curve.center,
                radius=curve.radius,
                a0=curve.a0,
                sweep=_TWO_PI,
            )
            curves[eid] = full
            r2 = curve.radius * curve.radius
            if not math.isfinite(r2 * math.pi):
                raise SketchProfileError(
                    f"圓 {eid} 的數值過大（半徑 {curve.radius:.3e}），面積計算無法表示"
                )
            circle_loops[eid] = Loop(
                segments=[LoopSegment(entity_id=eid, reversed=False)],
                area=math.pi * curve.radius**2,
                is_circle=True,
            )
        elif curve.kind == "line" and same_node:
            # zero-length line: both ends sit inside tol, it cannot join or close
            # anything and would only pollute open_entities, so drop it entirely
            continue
        else:
            chained[eid] = curve

    adjacency: dict[tuple[float, float], list[tuple[str, bool, tuple[float, float]]]] = {}
    for eid, curve in chained.items():
        na, nb = nodes[eid]
        adjacency.setdefault(na, []).append((eid, False, nb))
        adjacency.setdefault(nb, []).append((eid, True, na))

    # branch points are hard errors
    for node, entries in adjacency.items():
        if len(entries) >= 3:
            ids = "、".join(sorted(e[0] for e in entries))
            raise SketchProfileError(
                f"輪廓在 ({node[0]:.9g}, {node[1]:.9g}) 發生分岔（實體：{ids}）"
            )

    open_ids: list[str] = list(degenerate_open)
    # strip open chains starting at degree-1 nodes
    stack = [node for node, entries in adjacency.items() if len(entries) == 1]
    while stack:
        node = stack.pop()
        entries = adjacency.get(node)
        if not entries:
            continue
        eid, _rev, to = entries.pop(0)
        open_ids.append(eid)
        twin_list = adjacency.get(to, [])
        for index, twin in enumerate(twin_list):
            if twin[0] == eid:
                twin_list.pop(index)
                break
        if len(twin_list) == 1:
            stack.append(to)

    loops: list[Loop] = list(circle_loops.values())

    def drop_twin(node_key: tuple[float, float], eid: str) -> None:
        pool = adjacency.get(node_key)
        if pool:
            for index, twin in enumerate(pool):
                if twin[0] == eid:
                    pool.pop(index)
                    break

    for node in sorted(adjacency):
        entries = adjacency.get(node)
        while entries:
            seed = entries.pop(0)
            drop_twin(seed[2], seed[0])
            segments = [LoopSegment(entity_id=seed[0], reversed=seed[1])]
            cur = seed[2]
            prev = seed[0]
            while cur != node:
                pool = adjacency.get(cur)
                if not pool:
                    break
                pick = None
                for idx, cand in enumerate(pool):
                    if cand[0] != prev:
                        pick = pool.pop(idx)
                        break
                if pick is None:
                    pick = pool.pop(0)
                drop_twin(pick[2], pick[0])
                segments.append(LoopSegment(entity_id=pick[0], reversed=pick[1]))
                prev = pick[0]
                cur = pick[2]
            if cur != node:
                break
            loops.append(_finish_loop(curves, segments))

    _normalize_and_validate(curves, loops, tol)

    profiles = _nest_loops(curves, loops)
    profiles.sort(
        key=lambda p: (
            _loops_bbox(curves, p.outer)[0],
            _loops_bbox(curves, p.outer)[1],
            tuple(sorted(p.outer.entity_ids)),
        )
    )
    return ProfileSet(profiles=profiles, open_entities=sorted(set(open_ids)))


def _finish_loop(curves: dict[str, _Curve], segments: list[LoopSegment]) -> Loop:
    is_circle = len(segments) == 1 and curves[segments[0].entity_id].kind == "arc" and curves[segments[0].entity_id].is_full_circle
    return Loop(segments=segments, area=0.0, is_circle=is_circle)


def _seg_start(curve: _Curve, seg_reversed: bool) -> tuple[float, float]:
    return curve.b if seg_reversed else curve.a


def _seg_end(curve: _Curve, seg_reversed: bool) -> tuple[float, float]:
    return curve.a if seg_reversed else curve.b


def _check_loop_chained(
    curves: dict[str, _Curve], segments: list[LoopSegment], tol: float
) -> None:
    count = len(segments)
    for i in range(count):
        nxt = (i + 1) % count
        end = _seg_end(curves[segments[i].entity_id], segments[i].reversed)
        start = _seg_start(curves[segments[nxt].entity_id], segments[nxt].reversed)
        gap = math.hypot(end[0] - start[0], end[1] - start[1])
        if gap > tol:
            raise SketchProfileError(
                f"輪廓片段未頭尾相接：實體 {segments[i].entity_id} 與 {segments[nxt].entity_id}"
                f"（間隙 {gap:.3e}）"
            )


def _adjacent_error(u: _Curve, v: _Curve, detail: str) -> NoReturn:
    raise SketchProfileError(
        f"輪廓自交：實體 {u.entity_id} 與 {v.entity_id}（{detail}）"
    )


def _near_junction(
    p: tuple[float, float], junctions: list[tuple[float, float]], tol: float
) -> bool:
    for j in junctions:
        if math.hypot(p[0] - j[0], p[1] - j[1]) <= tol:
            return True
    return False


def _adjacent_junctions(
    u: _Curve, u_rev: bool, v: _Curve, v_rev: bool
) -> list[tuple[float, float]]:
    return [_seg_end(u, u_rev), u.a, u.b, v.a, v.b]


def _check_adjacent_line_line(
    u: _Curve,
    v: _Curve,
    u_rev: bool,
    v_rev: bool,
    tol: float,
) -> None:
    ua, ub = _seg_start(u, u_rev), _seg_end(u, u_rev)
    va, vb = _seg_start(v, v_rev), _seg_end(v, v_rev)
    back = (ua[0] - ub[0], ua[1] - ub[1])
    fwd = (vb[0] - va[0], vb[1] - va[1])
    lu = math.hypot(*back)
    lv = math.hypot(*fwd)
    if lu <= 0.0 or lv <= 0.0:
        return
    cross = back[0] * fwd[1] - back[1] * fwd[0]
    dot = back[0] * fwd[0] + back[1] * fwd[1]
    if dot > 0.0 and abs(cross) <= 1e-9 * lu * lv:
        # folded back: the neighbour goes back over this segment's own line
        overlap_len = min(lu, lv)
        if overlap_len > _CONTACT_TOL:
            _adjacent_error(u, v, f"相鄰線段共線重疊 {overlap_len:.3e} mm")


def _circle_line_contacts(
    seed: tuple[float, float],
    d: tuple[float, float],
    center: tuple[float, float],
    radius: float,
    tol: float,
) -> list[tuple[float, float]]:
    """Line-circle contacts of p(t) = seed + t*d with roots clipped to the segment.

    Solves |seed + t*d - center| = radius along the true line, so the seed may
    lie anywhere. A slightly negative determinant from a near-tangency is
    clamped to a single contact instead of dropping both roots.
    """
    fx = seed[0] - center[0]
    fy = seed[1] - center[1]
    dm2 = d[0] * d[0] + d[1] * d[1]
    if dm2 <= 1e-24:
        fm = math.hypot(fx, fy)
        return [seed] if 0.0 < fm <= radius + tol and fm >= radius - tol else []
    h = fx * d[0] + fy * d[1]
    qc = fx * fx + fy * fy - radius * radius
    disc = h * h - dm2 * qc
    scale = max(h * h, dm2 * abs(qc))
    if disc < 0.0:
        if disc < -1e-15 * scale:
            return []
        disc = 0.0
    sq = math.sqrt(disc)
    out = []
    for t in ((-h - sq) / dm2, (-h + sq) / dm2):
        if -_CONTACT_TOL <= t <= 1.0 + _CONTACT_TOL:
            out.append((seed[0] + t * d[0], seed[1] + t * d[1]))
    return out


def _check_adjacent_line_arc(
    u: _Curve,
    v: _Curve,
    u_rev: bool,
    v_rev: bool,
    junctions: list[tuple[float, float]],
    tol: float,
) -> None:
    line = u if u.kind == "line" else v
    arc = v if u.kind == "line" else u
    if line is u:
        la, lb = (_seg_start(u, u_rev), _seg_end(u, u_rev))
    else:
        la, lb = (_seg_start(v, v_rev), _seg_end(v, v_rev))
    ldx = lb[0] - la[0]
    ldy = lb[1] - la[1]
    llen = math.hypot(ldx, ldy)
    if llen <= 0.0:
        return
    # sample the line la + t*(ldx,ldy); _circle_line_contacts returns t in [0,1]
    contacts = _circle_line_contacts(la, (ldx, ldy), arc.center, arc.radius, tol)
    for p in contacts:
        # is p actually within the line segment [la, lb]?
        if llen > 0:
            t_p = ((p[0] - la[0]) * ldx + (p[1] - la[1]) * ldy) / (llen * llen)
            # cross-check perpendicular distance to the infinite line
            perp = abs((p[0] - la[0]) * ldy - (p[1] - la[1]) * ldx) / llen
            if t_p < -_CONTACT_TOL or t_p > 1.0 + _CONTACT_TOL or perp > tol:
                continue
        if _near_junction(p, junctions, tol):
            continue
        q = math.atan2(p[1] - arc.center[1], p[0] - arc.center[0])
        if _angle_in_range(q, arc.a0, arc.sweep):
            _adjacent_error(
                u, v, f"相鄰線與弧交於非接合點 ({p[0]:.9g}, {p[1]:.9g})"
            )


def _sweep_overlap(a0: float, sa: float, b0: float, sb: float) -> float:
    """Length of overlap between angular intervals [a0, a0+sa] and [b0, b0+sb] on a circle."""
    rel = (b0 - a0) % _TWO_PI
    # interval A normalized to [0, 2pi); B starts at rel (mod 2pi), plus shifted copy rel - 2pi
    no_wrap = rel > 0.0 and rel + sb <= _TWO_PI + 1e-12
    if no_wrap:
        return max(0.0, min(sa, rel + sb) - max(0.0, rel))
    # B wraps: covers [rel, 2pi) and B-shifted [rel-2pi, rel-2pi+sb)
    overlap = max(0.0, sa - rel) + max(
        0.0, min(sa, rel + sb - _TWO_PI) - 0.0
    )
    return overlap


def _check_adjacent_arc_arc(
    u: _Curve,
    v: _Curve,
    u_rev: bool,
    v_rev: bool,
    junctions: list[tuple[float, float]],
    tol: float,
) -> None:
    c1, c2 = u.center, v.center
    r1, r2 = u.radius, v.radius
    dx = c2[0] - c1[0]
    dy = c2[1] - c1[1]
    d = math.hypot(dx, dy)
    if d <= 1e-9:
        # concentric
        if abs(r1 - r2) <= 1e-9:
            overlap = _sweep_overlap(u.a0, u.sweep, v.a0, v.sweep)
            if overlap * max(r1, r2) > max(tol, 1e-9):
                _adjacent_error(
                    u, v, f"同心同半徑弧重疊 {overlap:.3e} rad"
                )
        return
    if d > r1 + r2 + tol or d < abs(r1 - r2) - tol:
        return
    a_term = (r1 * r1 - r2 * r2 + d * d) / (2.0 * d)
    h = math.sqrt(max(0.0, r1 * r1 - a_term * a_term))
    ux, uy = dx / d, dy / d
    px, py = c1[0] + a_term * ux, c1[1] + a_term * uy
    qx, qy = -uy, ux
    for sign in (1.0, -1.0):
        p = (px + sign * h * qx, py + sign * h * qy)
        if _near_junction(p, junctions, tol):
            continue
        q_u = math.atan2(p[1] - c1[1], p[0] - c1[0])
        q_v = math.atan2(p[1] - c2[1], p[0] - c2[0])
        if _angle_in_range(q_u, u.a0, u.sweep) and _angle_in_range(q_v, v.a0, v.sweep):
            _adjacent_error(u, v, f"相鄰弧交於非接合點 ({p[0]:.9g}, {p[1]:.9g})")


def _check_adjacent_pair(
    u: _Curve, v: _Curve, u_rev: bool, v_rev: bool, tol: float
) -> None:
    if u.kind == "poly" or v.kind == "poly":
        return  # a spline / ellipse only meets its neighbour at the joint (checked against itself separately)
    junctions = _adjacent_junctions(u, u_rev, v, v_rev)
    kinds = (u.kind, v.kind)
    if kinds == ("line", "line"):
        _check_adjacent_line_line(u, v, u_rev, v_rev, tol)
    elif "line" in kinds:
        _check_adjacent_line_arc(u, v, u_rev, v_rev, junctions, tol)
    else:
        _check_adjacent_arc_arc(u, v, u_rev, v_rev, junctions, tol)


def _segments_cross(a, b, c, d) -> bool:  # type: ignore[no-untyped-def]
    def orient(p, q, r) -> float:  # type: ignore[no-untyped-def]
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1, d2, d3, d4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return d1 * d2 < 0.0 and d3 * d4 < 0.0


def _check_poly_self_intersection(curve: _Curve) -> None:
    segs = _poly_segments(curve)
    closed = math.hypot(curve.a[0] - curve.b[0], curve.a[1] - curve.b[1]) <= _CONTACT_TOL
    count = len(segs)
    for i in range(count):
        for j in range(i + 2, count):
            if closed and i == 0 and j == count - 1:
                continue
            if _segments_cross(*segs[i], *segs[j]):
                raise SketchProfileError(f"輪廓自交：曲線 {curve.entity_id} 與自己相交")


def _normalize_and_validate(curves: dict[str, _Curve], loops: list[Loop], tol: float) -> None:
    for loop in loops:
        for eid in loop.entity_ids:
            if curves[eid].kind == "poly":
                _check_poly_self_intersection(curves[eid])
        if not loop.is_circle:
            loop.area = _loop_area(curves, loop.segments)
            if loop.area < 0.0:
                loop.area = -loop.area
                loop.segments = [
                    LoopSegment(entity_id=seg.entity_id, reversed=not seg.reversed)
                    for seg in reversed(loop.segments)
                ]
        if abs(loop.area) < _MIN_LOOP_AREA:
            raise SketchProfileError(
                f"輪廓面積接近 0（{loop.area:.3e} mm²）：實體 {loop.entity_ids}"
            )
        _check_loop_chained(curves, loop.segments, tol)

    for loop in loops:
        segments = loop.segments
        count = len(segments)
        for i in range(count):
            for j in range(i + 1, count):
                adjacent = j == i + 1 or (i == 0 and j == count - 1)
                if adjacent:
                    seg_u = segments[i]
                    seg_v = segments[j]
                    _check_adjacent_pair(
                        curves[seg_u.entity_id], curves[seg_v.entity_id],
                        seg_u.reversed, seg_v.reversed, tol,
                    )
                    continue
                distance = _curves_distance(curves[segments[i].entity_id], curves[segments[j].entity_id])
                if distance < _CONTACT_TOL:
                    raise SketchProfileError(
                        f"輪廓自交：實體 {segments[i].entity_id} 與 {segments[j].entity_id}"
                        f"（距離 {distance:.3e}）"
                    )

    bboxes = {eid: _curves_bbox(curve) for eid, curve in curves.items()}
    loop_bboxes: list[tuple[float, float, float, float]] = []
    for loop in loops:
        box = (math.inf, math.inf, -math.inf, -math.inf)
        for eid in loop.entity_ids:
            eb = bboxes[eid]
            box = (
                min(box[0], eb[0]),
                min(box[1], eb[1]),
                max(box[2], eb[2]),
                max(box[3], eb[3]),
            )
        loop_bboxes.append(box)

    for i in range(len(loops)):
        for j in range(i + 1, len(loops)):
            ids_i = sorted(loops[i].entity_ids)
            ids_j = sorted(loops[j].entity_ids)
            if ids_i == ids_j:
                continue
            if not _bbox_overlap(loop_bboxes[i], loop_bboxes[j], _CONTACT_TOL):
                continue
            worst = math.inf
            for eid_i in loops[i].entity_ids:
                for eid_j in loops[j].entity_ids:
                    d = _curves_distance(curves[eid_i], curves[eid_j])
                    if d < worst:
                        worst = d
            if worst < _CONTACT_TOL:
                raise SketchProfileError(
                    f"輪廓相交或接觸：實體 {ids_i} 與 {ids_j}（最小距離 {worst:.3e}）"
                )


def _loops_bbox(curves: dict[str, _Curve], loop: Loop) -> tuple[float, float, float, float]:
    box = (math.inf, math.inf, -math.inf, -math.inf)
    for eid in loop.entity_ids:
        eb = _curves_bbox(curves[eid])
        box = (
            min(box[0], eb[0]),
            min(box[1], eb[1]),
            max(box[2], eb[2]),
            max(box[3], eb[3]),
        )
    return box


def _ray_loop_crossings(
    origin: tuple[float, float], d: tuple[float, float], curves: dict[str, _Curve], loop: Loop
) -> int | None:
    total = 0
    for seg in loop.segments:
        curve = curves[seg.entity_id]
        if curve.kind == "line":
            a, b = (curve.b, curve.a) if seg.reversed else (curve.a, curve.b)
            part = _ray_seg_crossing(origin, d, a, b)
            if part is None:
                return None
            total += 1 if part else 0
        elif curve.kind == "poly":
            for a, b in _poly_segments(curve):
                crossing = _ray_seg_crossing(origin, d, a, b)
                if crossing is None:
                    return None
                total += 1 if crossing else 0
        else:
            part = _ray_arc_crossings(origin, d, curve)
            if part is None:
                return None
            total += part
    return total


def _loop_contains(curves: dict[str, _Curve], outer: Loop, inner: Loop) -> bool:
    """Whether the closed region bounded by ``outer`` contains loop ``inner``.

    Exact geometry: two circles resolve analytically, everything else follows a
    ray from a boundary anchor of ``inner`` and counts crossings of ``outer``'s
    exact boundary by parity.
    """

    if outer.is_circle and inner.is_circle:
        u = curves[outer.entity_ids[0]]
        v = curves[inner.entity_ids[0]]
        d = math.hypot(u.center[0] - v.center[0], u.center[1] - v.center[1])
        return d + v.radius < u.radius
    anchor = _boundary_anchor(curves, inner)
    for d in _RAY_DIRECTIONS:
        n = _ray_loop_crossings(anchor, d, curves, outer)
        if n is None:
            continue
        if n % 2 == 1:
            return True
        return False
    raise SketchProfileError(
        f"無法判定輪廓 {inner.entity_ids} 與 {outer.entity_ids} 的巢狀關係"
    )


def _nest_loops(curves: dict[str, _Curve], loops: list[Loop]) -> list[Profile]:
    """Group closed loops into profiles with holes, by exact geometric nesting.

    ``depth[i]`` counts how many other loops contain loop i; loops at odd
    depth are holes and attach to the smallest-area even-depth container, so
    islands inside holes keep their own profile.
    """

    boxes = [_loops_bbox(curves, loop) for loop in loops]
    contains: list[list[bool]] = [[False] * len(loops) for _ in loops]
    for i in range(len(loops)):
        for j in range(len(loops)):
            if i == j:
                continue
            if not (loops[i].is_circle and loops[j].is_circle):
                if not _bbox_overlap(boxes[i], boxes[j], _CONTACT_TOL):
                    continue
            if _loop_contains(curves, loops[i], loops[j]):
                contains[i][j] = True
    depth = [sum(contains[i][j] for i in range(len(loops))) for j in range(len(loops))]
    profiles: list[Profile] = []
    holes_of: dict[int, list[Loop]] = {i: [] for i in range(len(loops))}
    for j in range(len(loops)):
        if depth[j] % 2 == 1:
            parent = None
            parent_area = math.inf
            for i in range(len(loops)):
                if not contains[i][j] or depth[i] % 2 != 0:
                    continue
                if abs(loops[i].area) < parent_area:
                    parent = i
                    parent_area = abs(loops[i].area)
            if parent is None:
                raise SketchProfileError(f"輪廓 {loops[j].entity_ids} 找不到所屬的外輪廓")
            holes_of[parent].append(loops[j])
    for i in range(len(loops)):
        if depth[i] % 2 == 0:
            profiles.append(Profile(outer=loops[i], holes=holes_of[i]))
    return profiles


def find_profiles(sketch: Sketch, tol: float = 1e-6) -> ProfileSet:
    """Extract closed loops and profiles from a sketch's non-construction entities."""
    return _find_profiles_impl(sketch.expanded() if isinstance(sketch, Sketch) else sketch, tol)


def _loop_snap(
    sketch: Sketch, loop: Loop, tol: float
) -> tuple[dict[str, dict[str, tuple[float, float]]], float]:
    """Cluster a loop's endpoints per junction so built edges share exact coordinates.

    Returns the snap table ``{entity_id: {"a": xy, "b": xy}}`` (loop-local, so the
    outer loop and each hole cluster independently) and the total accumulated
    endpoint shift used to widen area tolerance proportionally.
    """

    clusterer = _Clusterer(tol)
    snap: dict[str, dict[str, tuple[float, float]]] = {}
    shift = 0.0

    def attach(entity_id: str, key: str, xy: tuple[float, float]) -> tuple[float, float]:
        snapped = clusterer.cluster(xy)
        nonlocal shift
        shift += math.hypot(snapped[0] - xy[0], snapped[1] - xy[1])
        snap.setdefault(entity_id, {})[key] = snapped
        return snapped

    for segment in loop.segments:
        eid = segment.entity_id
        entity = sketch.get(eid)
        if isinstance(entity, Line):
            p1 = sketch.get(entity.p1)
            p2 = sketch.get(entity.p2)
            if not (isinstance(p1, Point) and isinstance(p2, Point)):
                raise SketchProfileError(f"線 {eid} 的端點不是 Point")
            attach(eid, "a", (p1.x, p1.y))
            attach(eid, "b", (p2.x, p2.y))
        elif isinstance(entity, Arc):
            s = sketch.get(entity.start)
            e = sketch.get(entity.end)
            c = sketch.get(entity.center)
            if not (isinstance(s, Point) and isinstance(e, Point) and isinstance(c, Point)):
                raise SketchProfileError(f"弧 {eid} 的端點或中心不是 Point")
            attach(eid, "a", (s.x, s.y))
            attach(eid, "b", (e.x, e.y))
        elif isinstance(entity, Circle):
            continue
        elif isinstance(entity, (Spline, Ellipse)):
            curve = _curve_of(sketch, entity)
            attach(eid, "a", curve.a)
            attach(eid, "b", curve.b)
        else:
            raise SketchProfileError(f"實體 {eid} 不能用於輪廓")
    return snap, shift


def _spline_edge(sketch: Sketch, entity: Spline, snap: dict[str, dict[str, tuple[float, float]]] | None) -> cq.Edge:
    """One B-spline edge (degree 3, C1 joints) made of the spline's Bezier segments."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.Geom import Geom_BSplineCurve
    from OCP.gp import gp_Pnt
    from OCP.TColgp import TColgp_Array1OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

    try:
        segments = sketch.spline_segments(entity)
    except SketchError as exc:
        raise SketchProfileError(str(exc)) from exc
    poles: list[tuple[float, float]] = [segments[0][0]]
    for seg in segments:
        poles.extend([seg[1], seg[2], seg[3]])
    if snap is not None and entity.id in snap:
        poles[0] = snap[entity.id]["a"]
        poles[-1] = snap[entity.id]["b"]
    if entity.closed:
        poles[-1] = poles[0]
    count = len(segments)
    pole_array = TColgp_Array1OfPnt(1, len(poles))
    for i, (x, y) in enumerate(poles, start=1):
        px, py, pz = sketch.plane.to_3d(x, y)
        pole_array.SetValue(i, gp_Pnt(px, py, pz))
    knots = TColStd_Array1OfReal(1, count + 1)
    mults = TColStd_Array1OfInteger(1, count + 1)
    for i in range(count + 1):
        knots.SetValue(i + 1, float(i))
        mults.SetValue(i + 1, 4 if i in (0, count) else 3)
    curve = Geom_BSplineCurve(pole_array, knots, mults, 3)
    return cq.Edge(BRepBuilderAPI_MakeEdge(curve).Edge())


def _ellipse_edge(sketch: Sketch, entity: Ellipse) -> cq.Edge:
    try:
        geom = sketch.ellipse_geometry(entity)
        t0, sweep = sketch.ellipse_span(entity)
    except SketchError as exc:
        raise SketchProfileError(str(exc)) from exc
    plane = sketch.plane
    center3 = plane.to_3d(geom.cx, geom.cy)
    along = plane.to_3d(geom.cx + geom.ux, geom.cy + geom.uy)
    xdir = cq.Vector(along[0] - center3[0], along[1] - center3[1], along[2] - center3[2])
    if entity.partial:
        angle1, angle2 = math.degrees(t0), math.degrees(t0 + sweep)
    else:
        angle1 = angle2 = 360.0
    return cq.Edge.makeEllipse(
        geom.a, geom.b, cq.Vector(*center3), cq.Vector(*plane.normal), xdir, angle1, angle2
    )


def _edge_for(
    sketch: Sketch, eid: str, snap: dict[str, dict[str, tuple[float, float]]] | None = None
) -> cq.Edge:
    entity = sketch.get(eid)
    if isinstance(entity, Spline):
        return _spline_edge(sketch, entity, snap)
    if isinstance(entity, Ellipse):
        return _ellipse_edge(sketch, entity)
    if isinstance(entity, Circle):
        c = sketch.get(entity.center)
        if not isinstance(c, Point):
            raise SketchProfileError(f"圓 {entity.id} 的中心不是 Point")
        center3 = sketch.plane.to_3d(c.x, c.y)
        return cq.Edge.makeCircle(entity.radius, cq.Vector(*center3), cq.Vector(*sketch.plane.normal))
    if isinstance(entity, Arc):
        s = sketch.get(entity.start)
        e = sketch.get(entity.end)
        c = sketch.get(entity.center)
        if not (isinstance(s, Point) and isinstance(e, Point) and isinstance(c, Point)):
            raise SketchProfileError(f"弧 {entity.id} 的端點或中心不是 Point")
        # radius from the original start point; snapped endpoints may drift slightly
        r = math.hypot(s.x - c.x, s.y - c.y)
        sa = snap[eid]["a"] if snap and eid in snap else (s.x, s.y)
        sb = snap[eid]["b"] if snap and eid in snap else (e.x, e.y)
        same_ends = math.hypot(sa[0] - sb[0], sa[1] - sb[1]) <= 1e-9
        if same_ends:
            center3 = sketch.plane.to_3d(c.x, c.y)
            return cq.Edge.makeCircle(r, cq.Vector(*center3), cq.Vector(*sketch.plane.normal))
        a0 = math.atan2(sa[1] - c.y, sa[0] - c.x)
        a1 = math.atan2(sb[1] - c.y, sb[0] - c.x)
        sweep = (a1 - a0) % _TWO_PI
        mid_angle = a0 + sweep / 2.0
        mid = (c.x + r * math.cos(mid_angle), c.y + r * math.sin(mid_angle))
        s3 = sketch.plane.to_3d(sa[0], sa[1])
        m3 = sketch.plane.to_3d(mid[0], mid[1])
        e3 = sketch.plane.to_3d(sb[0], sb[1])
        return cq.Edge.makeThreePointArc(cq.Vector(*s3), cq.Vector(*m3), cq.Vector(*e3))
    if isinstance(entity, Line):
        p1 = sketch.get(entity.p1)
        p2 = sketch.get(entity.p2)
        if not (isinstance(p1, Point) and isinstance(p2, Point)):
            raise SketchProfileError(f"線 {entity.id} 的端點不是 Point")
        pa = snap[eid]["a"] if snap and eid in snap else (p1.x, p1.y)
        pb = snap[eid]["b"] if snap and eid in snap else (p2.x, p2.y)
        a3 = sketch.plane.to_3d(pa[0], pa[1])
        b3 = sketch.plane.to_3d(pb[0], pb[1])
        return cq.Edge.makeLine(cq.Vector(*a3), cq.Vector(*b3))
    raise SketchProfileError(f"實體 {eid} 不能用於輪廓")


def _extent_of(sketch: Sketch, profile: Profile) -> float:
    """Extent (max of x- and y-range) of the profile's outer loop, used to scale tolerances."""

    xs: list[float] = []
    ys: list[float] = []
    for eid in profile.outer.entity_ids:
        for pid in sketch.point_ids_of(eid):
            point = sketch.get(pid)
            if isinstance(point, Point):
                xs.append(point.x)
                ys.append(point.y)
    if not xs:
        return 1.0
    return max(max(xs) - min(xs), max(ys) - min(ys))


def _precise_area(face: cq.Face) -> float:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, props, 1e-10, True)
    return float(props.Mass())


def _assemble(edges: list[cq.Edge], tol: float) -> cq.Wire:
    """Wire of the edges; spline / ellipse ends may miss their neighbours by a solver-sized hair."""
    try:
        wire = cq.Wire.assembleEdges(edges)
        if wire.isValid() and wire.IsClosed():
            return wire
    except Exception:  # noqa: BLE001 - OCC raises assorted low level types
        pass
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TopTools import TopTools_HSequenceOfShape

    sequence = TopTools_HSequenceOfShape()
    for edge in edges:
        sequence.Append(edge.wrapped)
    joined = TopTools_HSequenceOfShape()
    ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(sequence, tol * 10.0, False, joined)
    if joined.Length() != 1:
        raise SketchProfileError("輪廓的邊沒有接成一圈（雲形線／橢圓的端點與鄰邊對不上）")
    return cq.Wire(joined.Value(1))


def profile_to_face(profile: Profile, sketch: Sketch, tol: float = 1e-6) -> cq.Face:
    """Build one OCC face from a profile on the sketch's plane."""
    if not isinstance(profile, Profile):
        raise SketchError(f"profile 必須是 Profile，收到：{type(profile).__name__}")
    tol = _check_tol(sketch, tol)
    viewed: set[str] = set()
    for loop in (profile.outer, *profile.holes):
        for entity_id in loop.entity_ids:
            if entity_id in viewed:
                continue
            viewed.add(entity_id)
            entity = sketch.get(entity_id)
            if getattr(entity, "construction", False):
                raise SketchProfileError(f"建構圖元 {entity_id} 不能用於輪廓")
    try:
        outer_snap, outer_shift = _loop_snap(sketch, profile.outer, tol)
        outer_edges = [
            _edge_for(sketch, eid, outer_snap) for eid in profile.outer.entity_ids
        ]
        outer_wire = _assemble(outer_edges, tol)
        hole_wires: list[cq.Wire] = []
        shift = outer_shift
        for hole in profile.holes:
            hole_snap, hole_shift = _loop_snap(sketch, hole, tol)
            shift += hole_shift
            hole_edges = [_edge_for(sketch, eid, hole_snap) for eid in hole.entity_ids]
            hole_wires.append(_assemble(hole_edges, tol))
        face = cq.Face.makeFromWires(outer_wire, hole_wires)
    except SketchProfileError:
        raise
    except Exception as exc:  # noqa: BLE001 - OCC raises assorted low level types
        raise SketchProfileError(f"無法從輪廓建立面：實體 {profile.outer.entity_ids}") from exc
    if not face.isValid():
        raise SketchProfileError(f"建立的面無效：實體 {profile.outer.entity_ids}")
    expected = profile.area
    tolerance = (
        max(_AREA_ABS_TOL, _AREA_REL_TOL * max(abs(expected), 1.0))
        + _SNAP_AREA_FACTOR * shift * max(1.0, _extent_of(sketch, profile))
    )
    curved = any(
        isinstance(sketch.get(eid), (Spline, Ellipse)) for loop in (profile.outer, *profile.holes) for eid in loop.entity_ids
    )
    # OCC's default surface integration is only good to ~1e-5 on spline boundaries
    area = _precise_area(face) if curved else face.Area()
    if abs(area - expected) > tolerance:
        raise SketchProfileError(
            f"面積驗證失敗：預期 {expected:.9g} mm²，實際 {area:.9g} mm²"
        )
    normal = face.normalAt()
    plane_normal = sketch.plane.normal
    if normal.x * plane_normal[0] + normal.y * plane_normal[1] + normal.z * plane_normal[2] < 0.0:
        face = cq.Face(face.wrapped.Reversed())
    return face


def sketch_to_faces(sketch: Sketch, tol: float = 1e-6) -> list[cq.Face]:
    """Extract every closed profile of the sketch as faces on its plane."""
    if isinstance(sketch, Sketch):
        sketch = sketch.expanded()  # block instances become real geometry
    ps = find_profiles(sketch, tol)
    if ps.open_entities:
        raise SketchProfileError(
            f"輪廓片段未頭尾相接：實體 {'、'.join(ps.open_entities)}"
        )
    return [profile_to_face(profile, sketch, tol) for profile in ps.profiles] + text_to_faces(sketch)


def text_to_faces(sketch: Sketch) -> list[cq.Face]:
    """The glyph faces of every non-construction ``Text`` of the sketch, placed on the sketch plane."""
    texts = [t for t in sketch.texts if not t.construction]
    if not texts:
        return []
    from . import text as text_engine

    plane = sketch.plane
    frame = cq.Plane(origin=plane.origin, xDir=plane.x_dir, normal=plane.normal)
    faces: list[cq.Face] = []
    for entity in texts:
        for face in text_engine.text_faces(sketch, entity):
            placed = face.transformShape(frame.rG)
            normal = placed.normalAt()
            if normal.x * plane.normal[0] + normal.y * plane.normal[1] + normal.z * plane.normal[2] < 0.0:
                placed = cq.Face(placed.wrapped.Reversed())
            faces.append(placed)
    return faces


def sketch_to_wire(sketch: Sketch, tol: float = 1e-6) -> cq.Wire:
    """The sketch's non-construction lines and arcs as one connected wire (open or closed).

    Used for sweep paths, which unlike profiles need not be closed. Raises
    ``SketchProfileError`` when there is nothing to chain, the pieces fall into
    more than one chain, or three or more pieces meet at one end (a branch).
    """
    if isinstance(sketch, Sketch):
        sketch = sketch.expanded()
    tol = _check_tol(sketch, tol)
    ids = [
        entity.id
        for entity in sketch.entities.values()
        if isinstance(entity, (Line, Arc, Circle, Spline, Ellipse)) and not entity.construction
    ]
    if not ids:
        raise SketchProfileError("草圖裡沒有線、弧或圓可以組成路徑")
    curves = {eid: _curve_of(sketch, sketch.get(eid)) for eid in ids}
    clusterer = _Clusterer(tol)
    ends: dict[tuple[float, float], int] = {}
    for curve in curves.values():
        if curve.is_full_circle and curve.kind == "arc" and curve.a == curve.b:
            continue
        for xy in (curve.a, curve.b):
            node = clusterer.cluster(xy)
            ends[node] = ends.get(node, 0) + 1
    if any(count > 2 for count in ends.values()):
        raise SketchProfileError("路徑在某個點分岔（三條以上的線交會），路徑必須是一條不分岔的連續曲線")
    try:
        edges = [_edge_for(sketch, eid) for eid in ids]
        from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
        from OCP.TopTools import TopTools_HSequenceOfShape

        sequence = TopTools_HSequenceOfShape()
        for edge in edges:
            sequence.Append(edge.wrapped)
        joined = TopTools_HSequenceOfShape()
        ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(sequence, tol * 10.0, False, joined)
    except SketchProfileError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SketchProfileError(f"無法把草圖圖元接成路徑：{exc}") from None
    wires = [cq.Wire(joined.Value(i)) for i in range(1, joined.Length() + 1)]
    if len(wires) != 1:
        raise SketchProfileError(f"草圖的圖元沒有連成一條路徑（分成 {len(wires)} 段），請讓線的端點相接")
    return wires[0]
