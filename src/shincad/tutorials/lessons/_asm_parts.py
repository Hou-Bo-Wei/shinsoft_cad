"""Small part files for the assembly lessons (built by code, never committed): plates, pins, gears, a hinge arm...

Every part is made from extrusions that start on the top plane (z = 0 upwards) and through-all cuts, so the shape is
deterministic and the face numbers used by the lessons' demos are stable (the lesson tests check them).
No Qt here; the assembly lessons ``l07``-``l09`` use these helpers in their ``StartFile`` builders.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import shincad.sketch  # noqa: F401  (registers the sketch/extrude feature types)
from shincad.core.document import Document
from shincad.core.fileio import save_document
from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

__all__ = ["Cut", "Disc", "Rect", "make_part", "save_assembly_file"]


class Rect:
    """A box footprint ``x0, y0, x1, y1`` extruded ``depth`` mm up from z = 0."""

    def __init__(self, x0: float, y0: float, x1: float, y1: float, depth: float) -> None:
        self.args = (x0, y0, x1, y1, depth)


class Disc:
    """A cylinder of ``radius`` at ``(x, y)``, ``depth`` mm tall, standing on z = 0 (``down``: hanging below z = 0)."""

    def __init__(self, x: float, y: float, radius: float, depth: float, down: bool = False) -> None:
        self.args = (x, y, radius, depth, down)


class Cut:
    """A round hole of ``radius`` at ``(x, y)``, cut through everything."""

    def __init__(self, x: float, y: float, radius: float) -> None:
        self.args = (x, y, radius)


def _feature(session: Session, part_id: str, type_name: str, params: dict[str, Any]) -> str:
    result = session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})
    if not result.ok or result.data.get("state") != "ok":
        raise RuntimeError(f"tutorial part: {type_name} failed: {result.message or result.data}")
    return result.data["feature_id"]


def make_part(folder: Path, name: str, *shapes: Rect | Disc | Cut, material: str = "") -> Path:
    """Build a part from ``shapes`` (in order) and save it to ``folder/<name>.shcad``."""
    from shincad.core.fileio import FILE_EXTENSION

    document = Document(name=name)
    session = Session(document)
    part_id = session.execute("part_create", {"name": name}).data["part_id"]
    for shape in shapes:
        sketch = Sketch(SketchPlane.named("top"))
        if isinstance(shape, Rect):
            x0, y0, x1, y1, depth = shape.args
            sketch.add_rectangle(x0, y0, x1, y1)
            params: dict[str, Any] = {"depth": depth, "mode": "add"}
        elif isinstance(shape, Disc):
            x, y, radius, depth, down = shape.args
            sketch.add_circle_xy(x, y, radius)
            params = {"depth": depth, "mode": "add", "reverse": down}
        else:
            x, y, radius = shape.args
            sketch.add_circle_xy(x, y, radius)
            params = {"end": "through_all_both", "mode": "cut"}
        params["sketch"] = _feature(session, part_id, "sketch", {"sketch": sketch.to_dict()})
        _feature(session, part_id, "extrude", params)
    if material:
        result = session.execute("part_material_set", {"part_id": part_id, "name": material})
        if not result.ok:
            raise RuntimeError(f"tutorial part: material {material!r}: {result.message}")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}{FILE_EXTENSION}"
    save_document(document, path)
    return path


def save_assembly_file(folder: Path, name: str, steps: list[tuple[str, dict[str, Any]]] | None = None) -> Path:
    """A new assembly saved to ``folder/<name>.shasm`` after running the Session commands in ``steps`` on it."""
    from shincad.assembly.fileio import FILE_EXTENSION, new_assembly_document, save_assembly

    document = new_assembly_document(name)
    session = Session(document)
    for command_name, params in steps or ():
        result = session.execute(command_name, params)
        if not result.ok:
            raise RuntimeError(f"tutorial start file: {command_name} failed: {result.message}")
    path = folder / f"{name}{FILE_EXTENSION}"
    save_assembly(document, path)
    return path
