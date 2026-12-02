"""Builders for assembly tests and probes: small parts saved as .shcad files, found faces and edges."""

from __future__ import annotations

from pathlib import Path

import shincad.sketch  # noqa: F401  (registers the sketch/extrude feature types)
from shincad.core.document import Document
from shincad.core.fileio import save_document
from shincad.core.session import Session
from shincad.kernel.topology import list_edges, list_faces
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _add(session: Session, part_id: str, type_name: str, params: dict) -> str:
    result = session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data
    return result.data["feature_id"]


def make_part_file(
    path: Path,
    *,
    box: tuple[float, float, float, float] | None = None,  # x0, y0, x1, y1 of the footprint
    thickness: float = 10.0,
    holes: list[tuple[float, float, float]] = (),  # x, y, radius (cut through)
    cylinders: list[tuple[float, float, float, float]] = (),  # x, y, radius, height (added from z=0)
    name: str = "零件",
) -> Path:
    """A part with a rectangular plate, optional through holes, or just cylinders; saved to ``path``."""
    document = Document(name=name)
    session = Session(document)
    part_id = session.execute("part_create", {"name": name}).data["part_id"]
    if box is not None:
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_rectangle(*box)
        sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
        _add(session, part_id, "extrude", {"sketch": sid, "depth": thickness, "mode": "add"})
    for x, y, radius, height in cylinders:
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_circle_xy(x, y, radius)
        sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
        _add(session, part_id, "extrude", {"sketch": sid, "depth": height, "mode": "add"})
    if holes:
        sketch = Sketch(SketchPlane.named("top"))
        for x, y, radius in holes:
            sketch.add_circle_xy(x, y, radius)
        sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
        _add(session, part_id, "extrude", {"sketch": sid, "depth": thickness, "mode": "cut"})
    save_document(document, path)
    return path


def find_face(shape, surface_type: str, *, normal=None, near=None, radius=None) -> int:
    """Index of the face with ``surface_type`` and (optionally) outward normal / nearest to a point / radius."""
    best, best_score = None, None
    for face in list_faces(shape):
        if face.surface_type != surface_type:
            continue
        if normal is not None and (face.normal is None or sum(a * b for a, b in zip(face.normal, normal)) < 0.99):
            continue
        if radius is not None and (face.radius is None or abs(face.radius - radius) > 1e-6):
            continue
        score = 0.0 if near is None else sum((a - b) ** 2 for a, b in zip(face.center, near))
        if best_score is None or score < best_score:
            best, best_score = face.index, score
    assert best is not None, f"no {surface_type} face found"
    return best


def find_circle_edge(shape, *, near, radius=None) -> int:
    best, best_d = None, None
    for edge in list_edges(shape):
        if edge.curve_type != "circle" or (radius is not None and abs(edge.radius - radius) > 1e-6):
            continue
        d = sum((a - b) ** 2 for a, b in zip(edge.center, near))
        if best_d is None or d < best_d:
            best, best_d = edge.index, d
    assert best is not None
    return best


def shape_of(path):
    from shincad.assembly.library import library

    shape, error = library.load(path)
    assert shape is not None, error
    return shape


def build_crank_slider(session, folder: Path):
    """Crank (30) -> rod (90) -> slider on the X axis, all flat in the XY plane with Z-axis pins.

    The mechanism has exactly one degree of freedom. Returns (component ids, part shapes by key).
    """
    parts = {
        "base": make_part_file(folder / "base.shcad", box=(-40, -40, 200, 40), thickness=4, holes=[(0, 0, 4)], name="底座"),
        "crank": make_part_file(folder / "crank.shcad", box=(-8, -8, 38, 8), thickness=4, holes=[(0, 0, 4), (30, 0, 4)], name="曲柄"),
        "rod": make_part_file(folder / "rod.shcad", box=(-8, -8, 98, 8), thickness=4, holes=[(0, 0, 4), (90, 0, 4)], name="連桿"),
        "slider": make_part_file(folder / "slider.shcad", box=(-10, -10, 10, 10), thickness=4, holes=[(0, 0, 4)], name="滑塊"),
    }
    ids = {}
    for key, position in (("base", None), ("crank", [0, 0, 0]), ("rod", [30, 0, 0]), ("slider", [120, 0, 0])):
        params = {"path": str(parts[key])}
        if position is not None:
            params["position"] = position
        result = session.execute("component_insert", params)
        assert result.ok, result.message
        ids[key] = result.data["component_id"]
    shapes = {key: shape_of(path) for key, path in parts.items()}

    def add(params):
        result = session.execute("mate_add", params)
        assert result.ok, result.message

    def joint(a, near_a, b, near_b):
        add({"type": "concentric", "refs": [
            {"kind": "face", "component": ids[a], "index": find_face(shapes[a], "cylinder", near=near_a)},
            {"kind": "face", "component": ids[b], "index": find_face(shapes[b], "cylinder", near=near_b)}]})

    joint("base", (0, 0, 2), "crank", (0, 0, 2))
    joint("crank", (30, 0, 2), "rod", (0, 0, 2))
    joint("rod", (90, 0, 2), "slider", (0, 0, 2))
    for key in ("crank", "rod", "slider"):
        add({"type": "coincident", "alignment": "aligned", "refs": [
            {"kind": "plane", "name": "top"}, {"kind": "plane", "name": "top", "component": ids[key]}]})
    add({"type": "coincident", "alignment": "aligned", "refs": [
        {"kind": "plane", "name": "front"}, {"kind": "plane", "name": "front", "component": ids["slider"]}]})
    return ids, shapes


def make_part_with_datums(path: Path, *, box=(0, 0, 60, 40), thickness: float = 10.0, name: str = "零件") -> Path:
    """A plate plus a reference plane 15 mm above the top datum plane and a reference axis along Z at (10, 10)."""
    document = Document(name=name)
    session = Session(document)
    part_id = session.execute("part_create", {"name": name}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(*box)
    sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "extrude", {"sketch": sid, "depth": thickness, "mode": "add"})
    _add(session, part_id, "ref_plane", {"mode": "offset", "base": {"kind": "datum", "name": "top"}, "offset": 15})
    _add(session, part_id, "ref_axis", {
        "mode": "points", "points": [{"kind": "point", "xyz": [10, 10, 0]}, {"kind": "point", "xyz": [10, 10, 5]}]})
    save_document(document, path)
    return path
