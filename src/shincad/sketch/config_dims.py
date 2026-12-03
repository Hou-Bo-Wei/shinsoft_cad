"""Sketch dimensions as configuration/design-table columns (no Qt).

A design table column ``c3@草圖1`` addresses the dimension constraint ``c3`` of the sketch feature named 草圖1. The
value of a dimension is changed on the stored sketch data and solved again, so the geometry follows (the result is what
a configuration stores as that sketch's override). Angle dimensions are not offered: their stored and shown values
differ by the sector the user placed the label in, which only the sketch editor can resolve.
"""

from __future__ import annotations

from typing import Any

from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch
from shincad.sketch.solver import solve_sketch

__all__ = ["dimension_value", "dimensions_of", "set_dimension_value"]

#: Dimension types whose stored value is the number the user sees.
_PLAIN_TYPES = ("distance", "hdistance", "vdistance", "radius", "diameter", "edge_distance")


def dimensions_of(sketch_data: dict[str, Any]) -> list[tuple[str, str, float]]:
    """``(constraint id, type, value)`` of the driving dimensions that can be set from a table."""
    sketch = Sketch.from_dict(sketch_data)
    return [
        (c.id, c.type, float(c.value))
        for c in sketch.constraints
        if c.type in _PLAIN_TYPES and not c.reference and c.value is not None
    ]


def dimension_value(sketch_data: dict[str, Any], constraint_id: str) -> float | None:
    for cid, _type, value in dimensions_of(sketch_data):
        if cid == constraint_id:
            return value
    return None


def set_dimension_value(sketch_data: dict[str, Any], constraint_id: str, value: float) -> dict[str, Any]:
    """The sketch data with dimension ``constraint_id`` set to ``value`` and the sketch solved again."""
    sketch = Sketch.from_dict(sketch_data)
    constraint = next((c for c in sketch.constraints if c.id == constraint_id), None)
    if constraint is None or constraint.type not in _PLAIN_TYPES or constraint.reference:
        raise SketchError(f"草圖沒有可由表格設定的尺寸 {constraint_id!r}（不含角度尺寸與從動尺寸）")
    sketch.set_constraint_value(constraint_id, value)
    result = solve_sketch(sketch, apply=True)
    if result.status != "ok":
        raise SketchError(f"尺寸 {constraint_id} 設為 {value:g} 後草圖無解（{result.status}）")
    return sketch.to_dict()
