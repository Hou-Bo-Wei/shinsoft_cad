"""Sketch helpers shared by the demo operations of both hosts (no Qt)."""

from __future__ import annotations

from typing import Any

from shincad.sketch.model import Sketch

__all__ = ["add_center_rectangle", "dimension_spec", "ensure_origin", "resolve_token"]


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


_KIND_TOKENS = {"line": "lines", "cline": "lines", "circle": "circles", "arc": "arcs", "point": "points"}
_POINT_ATTRS = {"p1", "p2", "center", "start", "end"}


def resolve_token(sketch: Sketch, token: str) -> str:
    """The id a token stands for: ``origin``, ``point:3``, ``line:0`` (the n-th non-construction line), ``cline:0`` (the
    n-th construction line), ``circle:1``, ``arc:0``; ``line:0.p1`` (``p1``, ``p2``, ``center``, ``start``, ``end``) is
    one of the entity's points."""
    if token == "origin":
        return ensure_origin(sketch)
    name, _, attr = token.partition(".")
    kind, _, number = name.partition(":")
    if kind not in _KIND_TOKENS or not number.isdigit():
        raise ValueError(f"不認得的草圖圖元代號 {token!r}（origin、line:0、cline:0、circle:0、arc:0、point:0、line:0.p1）")
    items = list(getattr(sketch, _KIND_TOKENS[kind]))
    if kind in ("line", "circle", "arc"):
        items = [e for e in items if not e.construction]
    elif kind == "cline":
        items = [e for e in items if e.construction]
    found = _nth(items, int(number), {"line": "直線", "cline": "建構線", "circle": "圓", "arc": "圓弧", "point": "點"}[kind])
    if not attr:
        return found.id
    if attr not in _POINT_ATTRS or not hasattr(found, attr):
        raise ValueError(f"{token!r}：{kind} 沒有 {attr}")
    return getattr(found, attr)


def _nth(items: list, index: Any, what: str):  # type: ignore[no-untyped-def]
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(items):
        raise ValueError(f"草圖裡沒有第 {index} 個{what}（目前有 {len(items)} 個）")
    return items[index]


def _point_ref(sketch: Sketch, item: Any) -> str:
    """A point of a dimension: its index in the sketch, or a token (``origin``, ``line:0.p2``, ``point:3``)."""
    if isinstance(item, str):
        return resolve_token(sketch, item)
    return _nth(sketch.points, item, "點").id


def dimension_spec(sketch: Sketch, params: dict[str, Any]) -> tuple[str, tuple[str, ...], float]:
    """``(constraint type, entity ids, value)`` for the ``sketch_dimension`` operation ``params``."""
    kind = params["type"]
    value = float(params["value"])
    lines = [line for line in sketch.lines if not line.construction]
    circles = [circle for circle in sketch.circles if not circle.construction]
    if kind == "length":
        which = params.get("line")
        line = sketch.get(resolve_token(sketch, which)) if isinstance(which, str) else _nth(lines, which, "直線")
        return "distance", (line.p1, line.p2), value
    if kind in ("diameter", "radius"):
        return kind, (_nth(circles, params.get("circle"), "圓").id,), value
    if kind in ("hdistance", "vdistance", "distance"):
        pair = params.get("points")
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("points 要給兩個點的編號，例如 [0, 1]")
        return kind, tuple(_point_ref(sketch, item) for item in pair), value
    if kind == "angle":
        pair = params.get("lines")
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("lines 要給兩條直線的編號，例如 [0, 1]")
        return "angle", (_nth(lines, pair[0], "直線").id, _nth(lines, pair[1], "直線").id), value
    raise ValueError(f"不認得的尺寸種類 {kind!r}（length、diameter、radius、hdistance、vdistance、distance、angle）")
