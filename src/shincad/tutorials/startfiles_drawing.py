"""Start files of the drawing lessons (no Qt): small parts and an assembly built by code, and a drawing document over them.

``drawing_start(...)`` writes the model next to the drawing in the lesson's work folder and returns the ``.shdrw``; the
lesson window then opens that file. Old PDF / DXF exports of an earlier run are removed so the export steps start false.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import shincad.sketch  # noqa: F401  (registers the sketch / extrude feature types)
from shincad.core.document import Document
from shincad.core.fileio import save_document
from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.solver import solve_sketch
from shincad.tutorials import sketch_ops
from shincad.tutorials.model import StartFile

__all__ = [
    "add_feature", "assembly_drawing_start", "bracket_part", "drawing_start", "pin_part", "plate_part", "wedge_part",
]

_EXPORT_SUFFIXES = (".pdf", ".dxf")


def add_feature(session: Session, part_id: str, type_name: str, params: dict[str, Any]) -> str:
    result = session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})
    if not result.ok or result.data.get("state") == "error":
        raise RuntimeError(f"start file: {type_name} failed: {result.message or result.data.get('message')}")
    return result.data["feature_id"]


def _new_part(name: str, material: str = "") -> tuple[Document, Session, str]:
    document = Document(name=name)
    session = Session(document)
    part_id = session.execute("part_create", {"name": name}).data["part_id"]
    if material:
        session.execute("part_material_set", {"part_id": part_id, "name": material})
    return document, session, part_id


def _corner_edges(corners: list[tuple[float, float, float]]) -> list[dict]:
    return [
        {"kind": "edge", "selector": {"filters": [{"direction": {"dir": [0, 0, 1]}}], "pick": {"nearest": list(c)}}}
        for c in corners
    ]


def plate_part(path: Path) -> Path:
    """支撐板: 100 x 60 x 10 plate with two dimensioned Ø10 holes and R5 corners (the part of lesson 10)."""
    document, session, part_id = _new_part("支撐板", "鋁合金 6061")
    sketch = Sketch(SketchPlane.named("top"))
    sketch_ops.add_center_rectangle(sketch, 100.0, 60.0)
    lines = [line for line in sketch.lines if not line.construction]
    sketch.add_constraint("distance", [lines[0].p1, lines[0].p2], 100.0)
    sketch.add_constraint("distance", [lines[1].p1, lines[1].p2], 60.0)
    solve_sketch(sketch, apply=True)
    base = add_feature(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    add_feature(session, part_id, "extrude", {"sketch": base, "depth": 10, "mode": "add"})
    holes = Sketch(SketchPlane.named("top"))
    origin = sketch_ops.ensure_origin(holes)
    for x in (-30.0, 30.0):
        circle, centre = holes.add_circle_xy(x, 0.0, 5.0)
        holes.add_constraint("diameter", [circle], 10.0)
        holes.add_constraint("hdistance", [origin, centre] if x > 0 else [centre, origin], 30.0)
        holes.add_constraint("horizontal", [origin, centre])
    solve_sketch(holes, apply=True)
    hole_sketch = add_feature(session, part_id, "sketch", {"sketch": holes.to_dict()})
    add_feature(session, part_id, "extrude", {"sketch": hole_sketch, "depth": 10, "mode": "cut"})
    corners = [(sx * 50.0, sy * 30.0, 5.0) for sx in (-1, 1) for sy in (-1, 1)]
    add_feature(session, part_id, "fillet", {"edges": _corner_edges(corners), "radius": 5})
    save_document(document, path)
    return path


def wedge_part(path: Path) -> Path:
    """斜面座: 80 x 50 block with a 45 degree slope, a counterbored hole through the top and a small fillet (lesson 11)."""
    from shincad.kernel import references as refs
    from shincad.kernel.topology import list_edges, list_faces

    document, session, part_id = _new_part("斜面座", "鋼 AISI 1020")
    profile = Sketch(SketchPlane.named("front"))
    pts = [(0.0, 0.0), (80.0, 0.0), (80.0, 10.0), (60.0, 30.0), (0.0, 30.0)]
    ids = [profile.add_point(x, y) for x, y in pts]
    for a, b in zip(ids, ids[1:] + ids[:1]):
        profile.add_line(a, b)
    base = add_feature(session, part_id, "sketch", {"sketch": profile.to_dict()})
    add_feature(session, part_id, "extrude", {"sketch": base, "depth": 50, "mode": "add", "reverse": True})
    part = document.parts[0]
    top = max((f for f in list_faces(part.shape) if f.surface_type == "plane"), key=lambda f: f.center[2])
    add_feature(session, part_id, "hole", {
        "face": {"kind": "face", "selector": refs.face_reference(part.shape, top.index)}, "points": [[25.0, 25.0]],
        "diameter": 10, "end": "through_all", "hole_type": "counterbore", "cbore_diameter": 18, "cbore_depth": 8,
    })
    edges = [
        e for e in list_edges(part.shape)
        if e.curve_type == "line" and e.direction and abs(abs(e.direction[1]) - 1) < 1e-6
        and abs(e.center[0] - 60.0) < 1e-6 and abs(e.center[2] - 30.0) < 1e-6
    ]
    if edges:
        add_feature(session, part_id, "fillet", {
            "edges": [{"kind": "edge", "selector": refs.edge_reference(part.shape, edges[0].index)}], "radius": 3,
        })
    save_document(document, path)
    return path


def bracket_part(path: Path, name: str, width: float, depth: float, thickness: float, holes: list[tuple[float, float]], diameter: float,
                 material: str = "鋁合金 6061") -> Path:
    """A rectangular plate [0,width] x [0,depth] x [0,thickness] with through holes (parts of the assembly lesson)."""
    document, session, part_id = _new_part(name, material)
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0.0, 0.0, width, depth)
    base = add_feature(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    add_feature(session, part_id, "extrude", {"sketch": base, "depth": thickness, "mode": "add"})
    cut = Sketch(SketchPlane.named("top"))
    for x, y in holes:
        cut.add_circle_xy(x, y, diameter / 2.0)
    cut_id = add_feature(session, part_id, "sketch", {"sketch": cut.to_dict()})
    add_feature(session, part_id, "extrude", {"sketch": cut_id, "depth": thickness, "mode": "cut"})
    save_document(document, path)
    return path


def pin_part(path: Path, name: str, radius: float, height: float, material: str = "鋼 AISI 1020") -> Path:
    document, session, part_id = _new_part(name, material)
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_circle_xy(0.0, 0.0, radius)
    sid = add_feature(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    add_feature(session, part_id, "extrude", {"sketch": sid, "depth": height, "mode": "add"})
    save_document(document, path)
    return path


def _clean_exports(folder: Path) -> None:
    for item in folder.iterdir():
        if item.is_file() and item.suffix.lower() in _EXPORT_SUFFIXES:
            item.unlink()


def drawing_start(
    make_part: Callable[[Path], Path], part_name: str, drawing_name: str, description: str = "", *, sheet_size: str = "A3",
    sheet_format: str = "", after: Callable[[Document, Path], None] | None = None,
) -> StartFile:
    """A start file that is an empty drawing over a part: ``make_part(folder / part_name.shcad)`` builds the part."""

    def make(folder: Path) -> Path:
        from shincad.drawing.fileio import new_drawing_document, save_drawing

        folder.mkdir(parents=True, exist_ok=True)
        _clean_exports(folder)
        part_path = make_part(folder / f"{part_name}.shcad")
        document = new_drawing_document(str(part_path), drawing_name, sheet_size=sheet_size, sheet_format=sheet_format)
        if after is not None:
            after(document, folder)
        path = folder / f"{drawing_name}.shdrw"
        save_drawing(document, path)
        return path

    return StartFile(make, description)


def assembly_drawing_start(
    build_assembly: Callable[[Path], Path], drawing_name: str, description: str = "", *, sheet_size: str = "A3",
    sheet_format: str = "",
) -> StartFile:
    """A start file that is an empty drawing over an assembly file built by ``build_assembly(folder)``."""

    def make(folder: Path) -> Path:
        from shincad.drawing.fileio import new_drawing_document, save_drawing

        folder.mkdir(parents=True, exist_ok=True)
        _clean_exports(folder)
        assembly_path = build_assembly(folder)
        document = new_drawing_document(str(assembly_path), drawing_name, sheet_size=sheet_size, sheet_format=sheet_format)
        path = folder / f"{drawing_name}.shdrw"
        save_drawing(document, path)
        return path

    return StartFile(make, description)


def clamp_assembly(folder: Path) -> Path:
    """夾板組合件: a base plate, a cover plate and two pins through both (one pin file used twice), with an explode step set."""
    from shincad.assembly.fileio import new_assembly_document, save_assembly

    base = bracket_part(folder / "底板.shcad", "底板", 80.0, 50.0, 8.0, [(20.0, 25.0), (60.0, 25.0)], 8.0)
    cover = bracket_part(folder / "蓋板.shcad", "蓋板", 80.0, 50.0, 6.0, [(20.0, 25.0), (60.0, 25.0)], 8.0)
    pin = pin_part(folder / "定位銷.shcad", "定位銷", 3.9, 20.0)
    document = new_assembly_document("夾板組合件")
    session = Session(document)
    ids: dict[str, str] = {}
    for key, path, position in (
        ("base", base, None), ("cover", cover, [0, 0, 8]), ("pin1", pin, [20, 25, -4]), ("pin2", pin, [60, 25, -4]),
    ):
        params: dict[str, Any] = {"path": str(path)}
        if position is not None:
            params["position"] = position
        result = session.execute("component_insert", params)
        if not result.ok:
            raise RuntimeError(f"start file: component_insert failed: {result.message}")
        ids[key] = result.data["component_id"]
    for components, distance, name in (([ids["cover"]], 35.0, "蓋板上移"), ([ids["pin1"], ids["pin2"]], 70.0, "銷上移")):
        result = session.execute("explode_step_add", {"components": components, "direction": {"axis": "z"}, "distance": distance, "name": name})
        if not result.ok:
            raise RuntimeError(f"start file: explode_step_add failed: {result.message}")
    path = folder / "夾板組合件.shasm"
    save_assembly(document, path)
    return path
