"""Parametric view of sketch curves for the operations that need *intersections with splines and ellipses*.

A :class:`PCurve` evaluates a point and its derivative at a parameter ``u`` in ``[0, span]``. Lines, arcs and
circles keep the parameter of :mod:`shincad.sketch.curves` (segment 0..1, arc / circle: angle), a spline uses
``u = segment index + t`` and an ellipse the ellipse parameter measured from the start of its span. Pure geometry:
no sketch model, no GUI.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from shincad.sketch import curves as cv
from shincad.sketch import spline as spl

Vec2 = tuple[float, float]

_NEWTON_STEPS = 8


class PCurve:
    """A curve ``u -> point`` on ``[0, span]``; ``closed`` curves wrap around (``point(span) == point(0)``)."""

    span: float = 1.0
    closed: bool = False
    #: Polyline vertices per unit of the parameter range (a rough sampling density).
    samples: int = 32

    def point(self, u: float) -> Vec2:  # pragma: no cover - interface
        raise NotImplementedError

    def deriv(self, u: float) -> Vec2:  # pragma: no cover - interface
        raise NotImplementedError

    def deriv2(self, u: float) -> Vec2:
        h = 1e-4 * max(self.span, 1e-9)
        a, b = self.deriv(u - h), self.deriv(u + h)
        return ((b[0] - a[0]) / (2.0 * h), (b[1] - a[1]) / (2.0 * h))

    def vertices(self) -> list[float]:
        """Parameters of the polyline vertices (0 and ``span`` included)."""
        count = max(1, self.samples)
        return [self.span * k / count for k in range(count + 1)]

    def polyline(self, u0: float | None = None, u1: float | None = None) -> list[Vec2]:
        """Points along the curve from ``u0`` to ``u1`` (default: all of it); ``u1 < u0`` wraps a closed curve."""
        a = 0.0 if u0 is None else u0
        b = self.span if u1 is None else u1
        if self.closed and b < a:
            b += self.span
        count = max(2, int(math.ceil(self.samples * abs(b - a) / max(self.span, 1e-12))))
        return [self.point(self._wrap(a + (b - a) * k / count)) for k in range(count + 1)]

    def _wrap(self, u: float) -> float:
        if self.closed:
            u %= self.span
        return u

    def curvature(self, u: float) -> float:
        """Signed curvature (positive when the curve turns to the left)."""
        d1, d2 = self.deriv(u), self.deriv2(u)
        speed = math.hypot(*d1)
        return 0.0 if speed < 1e-12 else (d1[0] * d2[1] - d1[1] * d2[0]) / speed**3

    def closest(self, pos: Vec2) -> float:
        """Parameter of the point of the curve nearest to ``pos``."""
        best_u, best_d = 0.0, math.inf
        for u in self.vertices():
            p = self.point(u)
            d = (p[0] - pos[0]) ** 2 + (p[1] - pos[1]) ** 2
            if d < best_d:
                best_u, best_d = u, d
        step = self.span / max(1, self.samples)
        lo, hi = best_u - step, best_u + step
        if not self.closed:
            lo, hi = max(0.0, lo), min(self.span, hi)
        for _ in range(40):  # golden-section search around the best vertex
            m1, m2 = lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0
            d1 = _sq(self.point(self._wrap(m1)), pos)
            d2 = _sq(self.point(self._wrap(m2)), pos)
            if d1 < d2:
                hi = m2
            else:
                lo = m1
        return self._wrap(0.5 * (lo + hi))


def _sq(a: Vec2, b: Vec2) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


class SplinePCurve(PCurve):
    """A chain of cubic Bezier segments; ``u`` beyond the ends extrapolates the first / last cubic."""

    def __init__(self, segments: list[spl.Bezier], closed: bool = False) -> None:
        self.segments = segments
        self.closed = closed
        self.span = float(len(segments))
        self.samples = 24 * len(segments)

    def _locate(self, u: float) -> tuple[spl.Bezier, float]:
        n = len(self.segments)
        index = min(n - 1, max(0, int(math.floor(u))))
        return self.segments[index], u - index

    def point(self, u: float) -> Vec2:
        seg, t = self._locate(u)
        return spl.bezier_point(seg, t)

    def deriv(self, u: float) -> Vec2:
        seg, t = self._locate(u)
        return spl.bezier_derivative(seg, t)

    def deriv2(self, u: float) -> Vec2:
        seg, t = self._locate(u)
        a = 6.0 * (1.0 - t)
        b = 6.0 * t
        return (
            a * (seg[2][0] - 2 * seg[1][0] + seg[0][0]) + b * (seg[3][0] - 2 * seg[2][0] + seg[1][0]),
            a * (seg[2][1] - 2 * seg[1][1] + seg[0][1]) + b * (seg[3][1] - 2 * seg[2][1] + seg[1][1]),
        )

    def vertices(self) -> list[float]:
        per = max(1, self.samples // max(1, len(self.segments)))
        return [i + k / per for i in range(len(self.segments)) for k in range(per)] + [self.span]


class EllipsePCurve(PCurve):
    """An ellipse (or the counterclockwise span ``sweep`` from parameter ``t0``); ``u`` is measured from ``t0``."""

    def __init__(self, geom: spl.EllipseGeom, t0: float, sweep: float) -> None:
        self.geom = geom
        self.t0 = t0
        self.span = sweep
        self.closed = abs(sweep - spl.TWO_PI) < 1e-12
        self.samples = max(24, int(math.ceil(96 * sweep / spl.TWO_PI)))

    def point(self, u: float) -> Vec2:
        return self.geom.point(self.t0 + u)

    def deriv(self, u: float) -> Vec2:
        g = self.geom
        t = self.t0 + u
        ca, sb = -g.a * math.sin(t), g.b * math.cos(t)
        return (ca * g.ux - sb * g.uy, ca * g.uy + sb * g.ux)

    def deriv2(self, u: float) -> Vec2:
        g = self.geom
        t = self.t0 + u
        ca, sb = -g.a * math.cos(t), -g.b * math.sin(t)
        return (ca * g.ux - sb * g.uy, ca * g.uy + sb * g.ux)


class SegPCurve(PCurve):
    def __init__(self, seg: cv.Seg) -> None:
        self.seg = seg
        self.span = 1.0
        self.samples = 1

    def point(self, u: float) -> Vec2:
        return cv.lerp(self.seg.a, self.seg.b, u)

    def deriv(self, u: float) -> Vec2:
        return cv.sub(self.seg.b, self.seg.a)

    def deriv2(self, u: float) -> Vec2:
        return (0.0, 0.0)


class ArcPCurve(PCurve):
    """A circle (``sweep == 2 pi``) or a counterclockwise arc; ``u`` is the angle from the start."""

    def __init__(self, c: Vec2, r: float, a0: float, sweep: float) -> None:
        self.c, self.r, self.a0 = c, r, a0
        self.span = sweep
        self.closed = abs(sweep - spl.TWO_PI) < 1e-12
        self.samples = max(8, int(math.ceil(96 * sweep / spl.TWO_PI)))

    def point(self, u: float) -> Vec2:
        return cv.point_on_circle(self.c, self.r, self.a0 + u)

    def deriv(self, u: float) -> Vec2:
        a = self.a0 + u
        return (-self.r * math.sin(a), self.r * math.cos(a))

    def deriv2(self, u: float) -> Vec2:
        a = self.a0 + u
        return (-self.r * math.cos(a), -self.r * math.sin(a))


def from_cv(curve: cv.Curve) -> PCurve:
    """Wrap a line / circle / arc of :mod:`shincad.sketch.curves` (the parameter stays the same)."""
    if isinstance(curve, cv.Seg):
        return SegPCurve(curve)
    if isinstance(curve, cv.ArcCurve):
        return ArcPCurve(curve.c, curve.r, curve.a0, curve.sweep)
    return ArcPCurve(curve.c, curve.r, 0.0, cv.TWO_PI)


@dataclass(frozen=True)
class Hit:
    u_a: float
    u_b: float
    point: Vec2


def _seg_cross(p: Vec2, r: Vec2, q: Vec2, s: Vec2) -> tuple[float, float] | None:
    """Fractions (t, w) with ``p + t r == q + w s`` for two segments, None when they miss or are parallel."""
    denom = r[0] * s[1] - r[1] * s[0]
    if abs(denom) < 1e-14:
        return None
    qp = (q[0] - p[0], q[1] - p[1])
    t = (qp[0] * s[1] - qp[1] * s[0]) / denom
    w = (qp[0] * r[1] - qp[1] * r[0]) / denom
    eps = 1e-9
    if -eps <= t <= 1.0 + eps and -eps <= w <= 1.0 + eps:
        return (min(1.0, max(0.0, t)), min(1.0, max(0.0, w)))
    return None


def _refine(a: PCurve, b: PCurve, ua: float, ub: float) -> tuple[float, float]:
    for _ in range(_NEWTON_STEPS):
        pa, pb = a.point(ua), b.point(ub)
        fx, fy = pa[0] - pb[0], pa[1] - pb[1]
        if fx * fx + fy * fy < 1e-24:
            break
        da, db = a.deriv(ua), b.deriv(ub)
        det = -da[0] * db[1] + da[1] * db[0]
        if abs(det) < 1e-14:
            break
        # solve [da, -db] [dua, dub]^T = -f
        dua = (-fx * -db[1] - (-db[0]) * -fy) / det
        dub = (da[0] * -fy - da[1] * -fx) / det
        ua += dua
        ub += dub
    return ua, ub


def intersections(a: PCurve, b: PCurve) -> list[Hit]:
    """Where two curves cross (parameters inside both spans); tangential touches may be missed."""
    va, vb = a.vertices(), b.vertices()
    pa = [a.point(u) for u in va]
    pb = [b.point(u) for u in vb]
    hits: list[Hit] = []
    tol = 1e-6
    for i in range(len(pa) - 1):
        r = (pa[i + 1][0] - pa[i][0], pa[i + 1][1] - pa[i][1])
        for j in range(len(pb) - 1):
            s = (pb[j + 1][0] - pb[j][0], pb[j + 1][1] - pb[j][1])
            found = _seg_cross(pa[i], r, pb[j], s)
            if found is None:
                continue
            ua = va[i] + found[0] * (va[i + 1] - va[i])
            ub = vb[j] + found[1] * (vb[j + 1] - vb[j])
            ua, ub = _refine(a, b, ua, ub)
            if not (-tol <= ua <= a.span + tol and -tol <= ub <= b.span + tol):
                continue
            ua, ub = min(a.span, max(0.0, ua)), min(b.span, max(0.0, ub))
            p = a.point(ua)
            if any(math.hypot(p[0] - h.point[0], p[1] - h.point[1]) < 1e-6 for h in hits):
                continue
            hits.append(Hit(ua, ub, p))
    return hits
