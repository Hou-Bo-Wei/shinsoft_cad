"""Interpolating cubic spline (SolidWorks 雲形線) and ellipse math: pure geometry, no sketch model.

Representation of a spline
--------------------------
The solver (SolveSpace) only moves *points*; the curve is computed from them afterwards. A spline is a
chain of cubic Bezier segments through its through-points with C1 continuity at the joints:

* tangents are the C2 "natural" cubic spline tangents (tridiagonal system, chord-length parameter);
* a through-point may carry an explicit *tangent handle* (a sketch point): the tangent there is
  ``handle - point`` (direction and weight) and the neighbouring segments follow it;
* a closed spline is periodic (no end conditions).

Because the curve is a function of ordinary sketch points, relations and dimensions on the points
(coincident, fixed, distance, ...) need nothing special from the solver. Tangency of a spline end with
a line or an arc is expressed through the end's handle point (see ``solver.py``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

Vec2 = tuple[float, float]
Bezier = tuple[Vec2, Vec2, Vec2, Vec2]

TWO_PI = 2.0 * math.pi
_MIN_CHORD = 1e-9
#: Gauss-Legendre 3-point rule on [0, 1] (exact for polynomials up to degree 5).
_GAUSS = ((0.5 - 0.5 * math.sqrt(0.6), 5.0 / 18.0), (0.5, 8.0 / 18.0), (0.5 + 0.5 * math.sqrt(0.6), 5.0 / 18.0))


class SplineError(ValueError):
    """The spline cannot be built from these points."""


def _chords(points: Sequence[Vec2], closed: bool) -> list[float]:
    count = len(points)
    segs = count if closed else count - 1
    chords = [math.hypot(points[(i + 1) % count][0] - points[i][0], points[(i + 1) % count][1] - points[i][1]) for i in range(segs)]
    if any(h < _MIN_CHORD for h in chords):
        raise SplineError("雲形線相鄰的兩個點不可重合")
    return chords


def _reference_length(chords: Sequence[float], i: int, closed: bool) -> float:
    """Scale that turns an explicit handle vector into a derivative: the mean of the chords next to point ``i``."""
    count = len(chords) if closed else len(chords) + 1
    if closed:
        return 0.5 * (chords[i - 1] + chords[i % len(chords)])
    if i == 0:
        return chords[0]
    if i == count - 1:
        return chords[-1]
    return 0.5 * (chords[i - 1] + chords[i])


def spline_tangents(points: Sequence[Vec2], closed: bool = False, explicit: Sequence[Vec2 | None] | None = None) -> list[Vec2]:
    """Derivative vectors (w.r.t. the cumulative chord length) of the interpolating spline at each point.

    ``explicit[i]`` (the handle vector ``handle - point``) pins the tangent at point ``i``.
    """
    count = len(points)
    if count < 2:
        raise SplineError("雲形線至少要兩個點")
    if closed and count < 3:
        raise SplineError("封閉的雲形線至少要三個點")
    chords = _chords(points, closed)
    fixed: dict[int, Vec2] = {}
    if explicit is not None:
        for i, vec in enumerate(explicit):
            if vec is None:
                continue
            if math.hypot(vec[0], vec[1]) < _MIN_CHORD:
                raise SplineError("雲形線的切線控制點不可與它的點重合")
            scale = _reference_length(chords, i, closed)
            fixed[i] = (vec[0] / scale, vec[1] / scale)
    if count == 2 and not closed and not fixed:
        d = ((points[1][0] - points[0][0]) / chords[0], (points[1][1] - points[0][1]) / chords[0])
        return [d, d]
    matrix = np.zeros((count, count))
    rhs = np.zeros((count, 2))
    pts = np.asarray(points, dtype=float)

    def h(i: int) -> float:
        return chords[i % len(chords)] if closed else chords[i]

    def delta(i: int) -> np.ndarray:
        j = (i + 1) % count
        return (pts[j] - pts[i % count]) / h(i)

    for i in range(count):
        if i in fixed:
            matrix[i, i] = 1.0
            rhs[i] = fixed[i]
        elif closed:
            prev, nxt = (i - 1) % count, (i + 1) % count
            hp, hn = h(i - 1), h(i)
            matrix[i, prev] += hn
            matrix[i, i] += 2.0 * (hp + hn)
            matrix[i, nxt] += hp
            rhs[i] = 3.0 * (hn * delta(i - 1) + hp * delta(i))
        elif i == 0:
            matrix[i, 0] = 2.0
            matrix[i, 1] = 1.0
            rhs[i] = 3.0 * delta(0)
        elif i == count - 1:
            matrix[i, i - 1] = 1.0
            matrix[i, i] = 2.0
            rhs[i] = 3.0 * delta(count - 2)
        else:
            hp, hn = h(i - 1), h(i)
            matrix[i, i - 1] = hn
            matrix[i, i] = 2.0 * (hp + hn)
            matrix[i, i + 1] = hp
            rhs[i] = 3.0 * (hn * delta(i - 1) + hp * delta(i))
    try:
        solution = np.linalg.solve(matrix, rhs)
    except np.linalg.LinAlgError:  # a degenerate configuration: fall back to Catmull-Rom tangents
        solution = np.zeros((count, 2))
        for i in range(count):
            a, b = pts[(i - 1) % count], pts[(i + 1) % count]
            if not closed and i == 0:
                a = pts[0]
            if not closed and i == count - 1:
                b = pts[-1]
            span = np.linalg.norm(b - a)
            solution[i] = (b - a) / span if span > 0 else (1.0, 0.0)
        for i, vec in fixed.items():
            solution[i] = vec
    return [(float(row[0]), float(row[1])) for row in solution]


def bezier_segments(points: Sequence[Vec2], closed: bool = False, explicit: Sequence[Vec2 | None] | None = None) -> list[Bezier]:
    """The spline as cubic Bezier segments (``len(points) - 1`` open, ``len(points)`` closed)."""
    tangents = spline_tangents(points, closed, explicit)
    chords = _chords(points, closed)
    count = len(points)
    out: list[Bezier] = []
    for i in range(len(chords)):
        j = (i + 1) % count
        p0, p3 = points[i], points[j]
        third = chords[i] / 3.0
        c1 = (p0[0] + third * tangents[i][0], p0[1] + third * tangents[i][1])
        c2 = (p3[0] - third * tangents[j][0], p3[1] - third * tangents[j][1])
        out.append((p0, c1, c2, p3))
    return out


def bezier_point(seg: Bezier, t: float) -> Vec2:
    u = 1.0 - t
    w0, w1, w2, w3 = u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t
    return (
        w0 * seg[0][0] + w1 * seg[1][0] + w2 * seg[2][0] + w3 * seg[3][0],
        w0 * seg[0][1] + w1 * seg[1][1] + w2 * seg[2][1] + w3 * seg[3][1],
    )


def bezier_derivative(seg: Bezier, t: float) -> Vec2:
    u = 1.0 - t
    w0, w1, w2 = 3.0 * u * u, 6.0 * u * t, 3.0 * t * t
    return (
        w0 * (seg[1][0] - seg[0][0]) + w1 * (seg[2][0] - seg[1][0]) + w2 * (seg[3][0] - seg[2][0]),
        w0 * (seg[1][1] - seg[0][1]) + w1 * (seg[2][1] - seg[1][1]) + w2 * (seg[3][1] - seg[2][1]),
    )


def sample_segments(segments: Sequence[Bezier], per_segment: int = 16) -> list[Vec2]:
    """Polyline through the curve: exact end points, ``per_segment`` chords per Bezier segment."""
    out: list[Vec2] = [segments[0][0]]
    for seg in segments:
        for k in range(1, per_segment):
            out.append(bezier_point(seg, k / per_segment))
        out.append(seg[3])
    return out


def segments_area(segments: Sequence[Bezier]) -> float:
    """Exact ``integral of 1/2 (x dy - y dx)`` along the chain (the shoelace contribution, origin at (0, 0))."""
    total = 0.0
    for seg in segments:
        for t, weight in _GAUSS:
            x, y = bezier_point(seg, t)
            dx, dy = bezier_derivative(seg, t)
            total += weight * 0.5 * (x * dy - y * dx)
    return total


def segments_bbox(segments: Sequence[Bezier], per_segment: int = 48) -> tuple[float, float, float, float]:
    pts = sample_segments(segments, per_segment)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def closest_on_polyline(poly: Sequence[Vec2], pos: Vec2) -> tuple[float, Vec2]:
    """(distance, nearest point) from ``pos`` to a polyline."""
    best = (math.inf, poly[0])
    for a, b in zip(poly, poly[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0.0 else max(0.0, min(1.0, ((pos[0] - a[0]) * dx + (pos[1] - a[1]) * dy) / length2))
        q = (a[0] + t * dx, a[1] + t * dy)
        d = math.hypot(pos[0] - q[0], pos[1] - q[1])
        if d < best[0]:
            best = (d, q)
    return best


def handle_scale(points: Sequence[Vec2], closed: bool, index: int) -> float:
    """What a handle vector at ``index`` is measured against: a handle of exactly this length is "weight 1"."""
    return _reference_length(_chords(points, closed), index, closed)


def natural_handle(points: Sequence[Vec2], closed: bool, index: int) -> Vec2:
    """A handle vector (point -> handle) that reproduces the automatic tangent at ``index``."""
    tangent = spline_tangents(points, closed)[index]
    scale = _reference_length(_chords(points, closed), index, closed)
    return (tangent[0] * scale, tangent[1] * scale)


# -- ellipse -------------------------------------------------------------------------------------


class EllipseGeom:
    """An ellipse given by its centre, the end of a major-axis radius and the end of a minor-axis radius.

    ``a`` runs along the first axis, ``b`` is the component of the second one that is perpendicular to it
    (so a slightly skewed minor point still gives a proper ellipse). Parameter ``t``:
    ``P(t) = C + a cos t * u + b sin t * n`` with ``u`` the unit major direction and ``n`` its left normal.
    """

    __slots__ = ("cx", "cy", "a", "b", "ux", "uy")

    def __init__(self, center: Vec2, major: Vec2, minor: Vec2) -> None:
        dx, dy = major[0] - center[0], major[1] - center[1]
        a = math.hypot(dx, dy)
        if a < _MIN_CHORD:
            raise SplineError("橢圓的長軸半徑不可為 0")
        self.cx, self.cy, self.a = center[0], center[1], a
        self.ux, self.uy = dx / a, dy / a
        b = abs((minor[0] - center[0]) * -self.uy + (minor[1] - center[1]) * self.ux)
        if b < _MIN_CHORD:
            raise SplineError("橢圓的短軸半徑不可為 0")
        self.b = b

    def point(self, t: float) -> Vec2:
        ca, sb = self.a * math.cos(t), self.b * math.sin(t)
        return (self.cx + ca * self.ux - sb * self.uy, self.cy + ca * self.uy + sb * self.ux)

    def param(self, p: Vec2) -> float:
        """Parameter of the point of the ellipse in the direction of ``p`` (in the stretched frame)."""
        dx, dy = p[0] - self.cx, p[1] - self.cy
        along = dx * self.ux + dy * self.uy
        across = -dx * self.uy + dy * self.ux
        return math.atan2(across / self.b, along / self.a)

    def sample(self, t0: float, sweep: float, segments: int = 96) -> list[Vec2]:
        count = max(2, int(math.ceil(segments * abs(sweep) / TWO_PI)))
        return [self.point(t0 + sweep * i / count) for i in range(count + 1)]

    def area_integral(self, t0: float, sweep: float) -> float:
        """Exact ``integral of 1/2 (x dy - y dx)`` along the arc (origin at (0, 0))."""
        p0, p1 = self.point(t0), self.point(t0 + sweep)
        return 0.5 * self.a * self.b * sweep + 0.5 * (self.cx * (p1[1] - p0[1]) - self.cy * (p1[0] - p0[0]))

    def bbox(self, t0: float, sweep: float) -> tuple[float, float, float, float]:
        pts = self.sample(t0, sweep, 256)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))


def arc_sweep(t0: float, t1: float) -> float:
    """Counterclockwise sweep in (0, 2 pi] from parameter ``t0`` to ``t1``."""
    sweep = (t1 - t0) % TWO_PI
    return sweep if sweep > 1e-12 else TWO_PI
