"""Shared builders for document-UI tests (commands only, no direct mutation)."""

from __future__ import annotations

from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def rect_sketch_params(width: float = 40.0, height: float = 30.0, plane: str = "top") -> dict:
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_rectangle(0, 0, width, height)
    return {"sketch": sketch.to_dict()}


def add_sketch(controller, plane: str = "top", name: str = "") -> str:
    result = controller.execute(
        "feature_add",
        {"part_id": controller.part_id, "type": "sketch", "params": rect_sketch_params(plane=plane), "name": name},
    )
    assert result.ok, result.message
    return result.data["feature_id"]


def add_extrude(controller, sketch_id: str, depth: float = 10, mode: str = "add") -> str:
    result = controller.execute(
        "feature_add",
        {
            "part_id": controller.part_id,
            "type": "extrude",
            "params": {"sketch": sketch_id, "depth": depth, "mode": mode},
        },
    )
    assert result.ok, result.message
    return result.data["feature_id"]
