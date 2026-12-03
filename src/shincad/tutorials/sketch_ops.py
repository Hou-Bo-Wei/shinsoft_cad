"""Sketch helpers shared by the demo operations of both hosts (no Qt)."""

from __future__ import annotations

from typing import Any

from shincad.sketch.model import Sketch

__all__ = ["add_center_rectangle", "dimension_spec", "ensure_origin"]


def ensure_origin(sketch: Sketch) -> str:
    """The fixed point at the sketch origin (created when missing)."""
    for point in sketch.points:
        if abs(point.x) < 1e-9 and abs(point.y) < 1e-9 and any(
            c.type == "fixed" and c.refs == (point.id,) for c in sketch.constraints
        ):
            return point.id
    point_id = sketch.add_point(0.0, 0.0)
    sketch.add_constraint("fixed", [point_id])
    return point_id


def add_center_rectangle(sketch: Sketch, width: float, height: float) -> str:
    """A rectangle centred on the origin whose centre is tied to it by a construction diagonal (like the editor's tool)."""
    half_w, half_h = width / 2.0, height / 2.0
    ids = sketch.add_rectangle(-half_w, -half_h, half_w, half_h)
    diagonal = sketch.add_line(ids.p1, ids.p3, construction=True)
    sketch.add_constraint("midpoint", [ensure_origin(sketch), diagonal])
    return ids.bottom


def _nth(items: list, index: Any, what: str):  # type: ignore[no-untyped-def]
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(items):
        raise ValueError(f"草圖裡沒有第 {index} 個{what}（目前有 {len(items)} 個）")
    return items[index]


def dimension_spec(sketch: Sketch, params: dict[str, Any]) -> tuple[str, tuple[str, ...], float]:
    """``(constraint type, entity ids, value)`` for the ``sketch_dimension`` operation ``params``."""
    kind = params["type"]
    value = float(params["value"])
    lines = [line for line in sketch.lines if not line.construction]
    circles = [circle for circle in sketch.circles if not circle.construction]
    if kind == "length":
        line = _nth(lines, params.get("line"), "直線")
        return "distance", (line.p1, line.p2), value
    if kind in ("diameter", "radius"):
        return kind, (_nth(circles, params.get("circle"), "圓").id,), value
    if kind in ("hdistance", "vdistance", "distance"):
        pair = params.get("points")
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("points 要給兩個點的編號，例如 [0, 1]")
        points = sketch.points
        return kind, (_nth(points, pair[0], "點").id, _nth(points, pair[1], "點").id), value
    if kind == "angle":
        pair = params.get("lines")
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("lines 要給兩條直線的編號，例如 [0, 1]")
        return "angle", (_nth(lines, pair[0], "直線").id, _nth(lines, pair[1], "直線").id), value
    raise ValueError(f"不認得的尺寸種類 {kind!r}（length、diameter、radius、hdistance、vdistance、distance、angle）")
