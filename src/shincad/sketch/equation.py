"""Equation-driven curves (方程式驅動曲線): ``y = f(x)`` and parametric ``x(t), y(t)``.

Expressions use the safe evaluator of :mod:`shincad.core.params` (no ``eval``): numbers, ``+ - * / // % **``,
``pi`` and ``e``, and the whitelisted functions (``sin``, ``cos``, ``sqrt``, ``abs``, ...; trigonometric functions
work in **degrees**, like everywhere else in ShinCAD). The curve becomes a spline through densely sampled points; the
sample count is chosen so the cubic spline stays within :data:`TOLERANCE` of the exact curve.

A curve is described by a small JSON record (the ``source`` of a linked sketch entity, see :mod:`shincad.sketch.external`)::

    {"type": "equation", "kind": "explicit", "expr": "10*sin(x*6)", "start": 0, "end": 60, "samples": 48}
    {"type": "equation", "kind": "parametric", "x": "20*cos(t)", "y": "10*sin(t)", "start": 0, "end": 360, "samples": 64}

``samples`` is optional (computed when missing); the stored value keeps later rebuilds identical.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from shincad.core.params import ParameterError, ParameterTable
from shincad.sketch.errors import SketchError

__all__ = ["KINDS", "MAX_SAMPLES", "TOLERANCE", "curve_points", "describe", "make_source"]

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


def _interpolation_error(f: Callable[[float], Vec2], ts: list[float]) -> float:
    """Largest distance between the exact curve at interval midpoints and a 4-point cubic through the samples."""
    pts = [f(t) for t in ts]
    worst = 0.0
    n = len(ts)
    for k in range(n - 1):
        mid = f(0.5 * (ts[k] + ts[k + 1]))
        i0, i1, i2, i3 = max(k - 1, 0), k, k + 1, min(k + 2, n - 1)
        if k == 0:
            i0, i1, i2, i3 = 0, 1, 2, min(3, n - 1)
            w = (0.3125, 0.9375, -0.3125, 0.0625)  # midpoint of the first interval from the first four samples
            if n < 4:
                continue
            est = tuple(sum(wi * pts[i][a] for wi, i in zip(w, (i0, i1, i2, i3))) for a in (0, 1))
        elif k == n - 2:
            if n < 4:
                continue
            w = (0.0625, -0.3125, 0.9375, 0.3125)
            idx = (n - 4, n - 3, n - 2, n - 1)
            est = tuple(sum(wi * pts[i][a] for wi, i in zip(w, idx)) for a in (0, 1))
        else:
            est = tuple((-pts[i0][a] + 9 * pts[i1][a] + 9 * pts[i2][a] - pts[i3][a]) / 16.0 for a in (0, 1))
        worst = max(worst, math.hypot(mid[0] - est[0], mid[1] - est[1]))
    return worst


def _auto_samples(f: Callable[[float], Vec2], start: float, end: float) -> int:
    n = 33
    while True:
        if _interpolation_error(f, _grid(start, end, n)) <= TOLERANCE or n >= MAX_SAMPLES:
            return min(n, MAX_SAMPLES)
        n = min(2 * (n - 1) + 1, MAX_SAMPLES)


def make_source(spec: dict) -> dict:
    """A validated source record with ``samples`` filled in (it is what the sketch stores)."""
    if spec.get("type") not in (None, "equation"):
        raise SketchError("不是方程式曲線的來源")
    record = {"type": "equation", **{k: v for k, v in spec.items() if k != "type"}}
    f, start, end = _functions(record)
    samples = record.get("samples")
    if samples is None:
        record["samples"] = _auto_samples(f, start, end)
    elif isinstance(samples, bool) or not isinstance(samples, int) or not MIN_SAMPLES <= samples <= MAX_SAMPLES:
        raise SketchError(f"取樣點數必須是 {MIN_SAMPLES}～{MAX_SAMPLES} 的整數，收到：{samples!r}")
    for key in ("start", "end"):
        record[key] = float(record[key])
    return record


def curve_points(source: dict) -> tuple[list[Vec2], bool]:
    """The sample points of an equation source and whether the curve closes on itself."""
    f, start, end = _functions(source)
    samples = source.get("samples")
    if isinstance(samples, bool) or not isinstance(samples, int) or not MIN_SAMPLES <= samples <= MAX_SAMPLES:
        raise SketchError("方程式曲線缺少有效的取樣點數")
    points = [f(t) for t in _grid(start, end, samples)]
    for x, y in points:
        if not (math.isfinite(x) and math.isfinite(y)) or abs(x) > 1e6 or abs(y) > 1e6:
            raise SketchError("方程式曲線的值超出範圍（±1e6 mm）或不是有限數值")
    closed = source.get("kind") == "parametric" and math.dist(points[0], points[-1]) <= _CLOSE * (1.0 + max(abs(c) for p in points for c in p))
    if closed:
        points = points[:-1]
    if len(points) < (3 if closed else 2):
        raise SketchError("方程式曲線的點數不足")
    return points, closed


def describe(source: dict) -> str:
    """Short zh-TW text of the equation for messages and the property form."""
    if source.get("kind") == "explicit":
        return f"y = {source.get('expr')}（x：{source.get('start'):g}～{source.get('end'):g}）"
    return f"x = {source.get('x')}，y = {source.get('y')}（t：{source.get('start'):g}～{source.get('end'):g}）"
