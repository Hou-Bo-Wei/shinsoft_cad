"""Equation-driven curves (方程式驅動曲線): ``y = f(x)`` and parametric ``x(t), y(t)``.

Expressions use the safe evaluator of :mod:`shincad.core.params` (no ``eval``): numbers, ``+ - * / // % **``,
``pi`` and ``e``, and the whitelisted functions (``sin``, ``cos``, ``sqrt``, ``abs``, ...; trigonometric functions
work in **degrees**, like everywhere else in ShinCAD). A curve that is exactly a straight line, a circle or a circular
arc becomes that entity (:func:`curve_geometry`); any other becomes a spline through sampled points, placed adaptively
(more samples where the curve bends) so that the cubic spline stays within :data:`TOLERANCE` of the exact curve.

A curve is described by a small JSON record (the ``source`` of a linked sketch entity, see :mod:`shincad.sketch.external`)::

    {"type": "equation", "kind": "explicit", "expr": "10*sin(x*6)", "start": 0, "end": 60, "samples": 48}
    {"type": "equation", "kind": "parametric", "x": "20*cos(t)", "y": "10*sin(t)", "start": 0, "end": 360, "samples": 64}

``samples`` is optional (computed when missing: the adaptive sample parameters are then stored as ``ts``); the stored
values keep later rebuilds identical. Giving ``samples`` asks for that many evenly spaced samples.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from shincad.core.params import ParameterError, ParameterTable
from shincad.sketch.errors import SketchError

__all__ = ["KINDS", "MAX_SAMPLES", "TOLERANCE", "curve_geometry", "curve_points", "describe", "make_source"]

Vec2 = tuple[float, float]

KINDS = ("explicit", "parametric")
TOLERANCE = 2e-3
MIN_SAMPLES = 8
MAX_SAMPLES = 400
_CLOSE = 1e-7


def _evaluator(expr: Any, variable: str, what: str) -> Callable[[float], float]:
    if isinstance(expr, bool) or not isinstance(expr, (str, int, float)):
        raise SketchError(f"{what}必須是運算式字串，收到：{expr!r}")
    text = str(expr).strip()
    if not text:
        raise SketchError(f"{what}不可為空")
    table = ParameterTable()

    def evaluate(value: float) -> float:
        table.set(variable, value)
        try:
            return table.evaluate(text)
        except ParameterError as exc:
            raise SketchError(f"{what}「{text}」在 {variable}={value:g} 無法計算：{exc}") from None

    # report syntax errors and unknown names up front, not at the first sample (a value error such as 1/0 is not one)
    try:
        evaluate(1.0)
    except SketchError as exc:
        if any(word in str(exc) for word in ("syntax", "not allowed", "unknown", "takes")):
            raise
    return evaluate


def _number(spec: dict, key: str, label: str) -> float:
    value = spec.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SketchError(f"方程式曲線的{label}必須是有限數值，收到：{value!r}")
    return float(value)


def _functions(spec: dict) -> tuple[Callable[[float], Vec2], float, float]:
    kind = spec.get("kind")
    if kind not in KINDS:
        raise SketchError(f"方程式曲線的 kind 必須是 {'、'.join(KINDS)}，收到：{kind!r}")
    start, end = _number(spec, "start", "起點"), _number(spec, "end", "終點")
    if not end > start:
        raise SketchError("方程式曲線的終點必須大於起點")
    if kind == "explicit":
        f = _evaluator(spec.get("expr"), "x", "y(x) 運算式")
        return (lambda t: (t, f(t))), start, end
    fx = _evaluator(spec.get("x"), "t", "x(t) 運算式")
    fy = _evaluator(spec.get("y"), "t", "y(t) 運算式")
    return (lambda t: (fx(t), fy(t))), start, end


def _grid(start: float, end: float, n: int) -> list[float]:
    return [start + (end - start) * k / (n - 1) for k in range(n)]


def _lagrange(nodes: list[float], values: list[Vec2], t: float) -> Vec2:
    """The polynomial through ``(nodes, values)`` at ``t`` (a handful of nodes only)."""
    x = y = 0.0
    for i, ti in enumerate(nodes):
        w = 1.0
        for j, tj in enumerate(nodes):
            if j != i:
                w *= (t - tj) / (ti - tj)
        x += w * values[i][0]
        y += w * values[i][1]
    return (x, y)


def _interval_errors(f: Callable[[float], Vec2], ts: list[float], pts: list[Vec2]) -> list[float]:
    """Per interval: distance between the exact curve at its middle and a cubic through the four nearest samples."""
    n = len(ts)
    errors: list[float] = []
    for k in range(n - 1):
        mid_t = 0.5 * (ts[k] + ts[k + 1])
        mid = f(mid_t)
        lo = min(max(k - 1, 0), max(n - 4, 0))
        idx = list(range(lo, min(lo + 4, n)))
        est = _lagrange([ts[i] for i in idx], [pts[i] for i in idx], mid_t)
        errors.append(math.hypot(mid[0] - est[0], mid[1] - est[1]))
    return errors


def _adaptive_params(f: Callable[[float], Vec2], start: float, end: float) -> list[float]:
    """Sample parameters: an even start, then every interval whose middle misses the interpolation by more than
    :data:`TOLERANCE` is halved (at most :data:`MAX_SAMPLES` samples)."""
    ts = _grid(start, end, 17)
    while len(ts) < MAX_SAMPLES:
        pts = [f(t) for t in ts]
        errors = _interval_errors(f, ts, pts)
        bad = sorted((k for k, e in enumerate(errors) if e > TOLERANCE), key=lambda k: -errors[k])
        if not bad:
            break
        room = MAX_SAMPLES - len(ts)
        chosen = sorted(bad[:room])
        ts = sorted([*ts, *(0.5 * (ts[k] + ts[k + 1]) for k in chosen)])
    return ts


def _auto_samples(f: Callable[[float], Vec2], start: float, end: float) -> int:
    return len(_adaptive_params(f, start, end))


# -- exact curves: lines and circles -------------------------------------------------------------------------------

_EXACT = 1e-7  # relative: how close a sample has to be to the line / circle for the curve to count as exactly it


def _exact_entity(f: Callable[[float], Vec2], start: float, end: float) -> tuple | None:
    """``("line", a, b)``, ``("circle", c, r)`` or ``("arc", c, start, end)`` when the curve is exactly one; else None."""
    ts = _grid(start, end, 65)
    ts = sorted({*ts, *(0.5 * (a + b) for a, b in zip(ts, ts[1:]))})
    pts = [f(t) for t in ts]
    if not all(math.isfinite(x) and math.isfinite(y) for x, y in pts):
        return None
    size = max(max(abs(c) for c in p) for p in pts) + 1.0
    a, b = pts[0], pts[-1]
    chord = math.dist(a, b)
    # a straight line, traversed once from a to b
    if chord > _EXACT * size:
        d = ((b[0] - a[0]) / chord, (b[1] - a[1]) / chord)
        along = [(p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1] for p in pts]
        off = max(abs(-(p[0] - a[0]) * d[1] + (p[1] - a[1]) * d[0]) for p in pts)
        if off <= _EXACT * size and all(u2 >= u1 - _EXACT * size for u1, u2 in zip(along, along[1:])):
            return ("line", a, b)
    # a circle: through three samples, all the others on it, the angle going one way only
    m = pts[len(pts) // 3]
    n = pts[2 * len(pts) // 3]
    ax, ay, bx, by, cx, cy = m[0], m[1], n[0], n[1], pts[-2][0], pts[-2][1]
    det = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(det) < 1e-12 * size * size:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / det
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / det
    radius = math.hypot(ax - ux, ay - uy)
    if radius < _EXACT * size or any(abs(math.hypot(p[0] - ux, p[1] - uy) - radius) > _EXACT * size for p in pts):
        return None
    angles = [math.atan2(p[1] - uy, p[0] - ux) for p in pts]
    sweep = 0.0
    steps = []
    for a1, a2 in zip(angles, angles[1:]):
        step = (a2 - a1 + math.pi) % (2.0 * math.pi) - math.pi
        steps.append(step)
        sweep += step
    if not (all(s > 1e-12 for s in steps) or all(s < -1e-12 for s in steps)):
        return None
    if abs(sweep) > 2.0 * math.pi + 1e-6:
        return None  # more than one turn: not a plain circle
    if abs(abs(sweep) - 2.0 * math.pi) <= 1e-6 * 2.0 * math.pi + 1e-9:
        return ("circle", (ux, uy), radius)
    if sweep > 0:
        return ("arc", (ux, uy), a, b)
    return ("arc", (ux, uy), b, a)


def make_source(spec: dict) -> dict:
    """A validated source record (it is what the sketch stores): ``samples`` (and, for a curve that is no line or
    circle, the adaptive sample parameters ``ts``) filled in."""
    if spec.get("type") not in (None, "equation"):
        raise SketchError("不是方程式曲線的來源")
    record = {"type": "equation", **{k: v for k, v in spec.items() if k != "type"}}
    f, start, end = _functions(record)
    samples = record.get("samples")
    ts = record.get("ts")
    if ts is not None:
        _check_ts(ts, start, end)
        record["samples"] = len(ts)
    elif samples is None:
        if _exact_entity(f, start, end) is not None:
            record["samples"] = MIN_SAMPLES  # an exact line / circle needs no samples; this keeps the record valid
        else:
            record["ts"] = _adaptive_params(f, start, end)
            record["samples"] = len(record["ts"])
    elif isinstance(samples, bool) or not isinstance(samples, int) or not MIN_SAMPLES <= samples <= MAX_SAMPLES:
        raise SketchError(f"取樣點數必須是 {MIN_SAMPLES}～{MAX_SAMPLES} 的整數，收到：{samples!r}")
    for key in ("start", "end"):
        record[key] = float(record[key])
    return record


def _check_ts(ts: Any, start: float, end: float) -> None:
    ok = (
        isinstance(ts, list)
        and MIN_SAMPLES <= len(ts) <= MAX_SAMPLES
        and all(isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t) for t in ts)
        and all(t2 > t1 for t1, t2 in zip(ts, ts[1:]))
        and abs(ts[0] - start) <= 1e-9 * (1 + abs(start)) and abs(ts[-1] - end) <= 1e-9 * (1 + abs(end))
    )
    if not ok:
        raise SketchError(f"取樣參數 ts 必須是 {MIN_SAMPLES}～{MAX_SAMPLES} 個遞增的數值，從起點到終點")


def curve_points(source: dict) -> tuple[list[Vec2], bool]:
    """The sample points of an equation source and whether the curve closes on itself."""
    f, start, end = _functions(source)
    samples = source.get("samples")
    if isinstance(samples, bool) or not isinstance(samples, int) or not MIN_SAMPLES <= samples <= MAX_SAMPLES:
        raise SketchError("方程式曲線缺少有效的取樣點數")
    if source.get("ts") is not None:
        _check_ts(source["ts"], start, end)
        params = [float(t) for t in source["ts"]]
    else:
        params = _grid(start, end, samples)
    points = [f(t) for t in params]
    for x, y in points:
        if not (math.isfinite(x) and math.isfinite(y)) or abs(x) > 1e6 or abs(y) > 1e6:
            raise SketchError("方程式曲線的值超出範圍（±1e6 mm）或不是有限數值")
    closed = source.get("kind") == "parametric" and math.dist(points[0], points[-1]) <= _CLOSE * (1.0 + max(abs(c) for p in points for c in p))
    if closed:
        points = points[:-1]
    if len(points) < (3 if closed else 2):
        raise SketchError("方程式曲線的點數不足")
    return points, closed


def curve_geometry(source: dict) -> tuple:
    """The entity geometry of an equation source, as ``sketch.external`` takes it: ``("line", a, b)``,
    ``("circle", centre, radius)``, ``("arc", centre, start, end)`` for a curve that is exactly one of those,
    otherwise ``("spline", points, closed)``."""
    points, closed = curve_points(source)  # also validates the equation at the samples
    f, start, end = _functions(source)
    exact = _exact_entity(f, start, end)
    if exact is not None:
        return exact
    return ("spline", tuple(points), closed)


def describe(source: dict) -> str:
    """Short zh-TW text of the equation for messages and the property form."""
    if source.get("kind") == "explicit":
        return f"y = {source.get('expr')}（x：{source.get('start'):g}～{source.get('end'):g}）"
    return f"x = {source.get('x')}，y = {source.get('y')}（t：{source.get('start'):g}～{source.get('end'):g}）"
