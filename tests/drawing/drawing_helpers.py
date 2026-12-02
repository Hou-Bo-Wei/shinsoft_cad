"""Builders for drawing tests and probes: a dimensioned plate with holes, a drawing document over it."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

import shincad.sketch  # noqa: E402,F401  (registers the sketch/extrude feature types)
from assembly_helpers import _add, make_part_file  # noqa: E402
from shincad.core.document import Document  # noqa: E402
from shincad.core.fileio import save_document  # noqa: E402
from shincad.core.session import Session  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402

__all__ = ["make_assembly_file", "make_dimensioned_plate", "make_featured_plate", "make_harness_assembly", "make_part_file"]


def make_dimensioned_plate(path: Path, *, width: float = 100.0, depth: float = 60.0, thickness: float = 10.0) -> Path:
    """A plate on the top plane: sketch with 寬／深 dimensions, extruded; two Ø10 through holes with their own dimensions."""
    document = Document(name="plate")
    session = Session(document)
    part_id = session.execute("part_create", {"name": "plate"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    r = sketch.add_rectangle(0, 0, width, depth)
    sketch.add_constraint("hdistance", [r.p1, r.p2], width)
    sketch.add_constraint("vdistance", [r.p1, r.p4], depth)
    sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "extrude", {"sketch": sid, "depth": thickness, "mode": "add"})
    holes = Sketch(SketchPlane.named("top"))
    for x in (width * 0.25, width * 0.75):
        circle, centre = holes.add_circle_xy(x, depth / 2, 5.0)
        holes.add_constraint("diameter", [circle], 10.0)
    hid = _add(session, part_id, "sketch", {"sketch": holes.to_dict()})
    _add(session, part_id, "extrude", {"sketch": hid, "depth": thickness, "mode": "cut"})
    save_document(document, path)
    return path


def make_featured_plate(
    path: Path,
    *,
    width: float = 100.0,
    depth: float = 60.0,
    thickness: float = 10.0,
    hole_diameter: float = 6.0,
    hole_type: str = "simple",
    fillet: float | None = 5.0,
    chamfer: float | None = 2.0,
) -> Path:
    """A plate with a 2 x 2 pattern of one hole (4X), R fillets on its corners and a chamfer on the front top edge."""
    from shincad.kernel import references as refs
    from shincad.kernel.topology import list_edges, list_faces

    document = Document(name="featured")
    session = Session(document)
    part_id = session.execute("part_create", {"name": "featured"}).data["part_id"]
    part = document.parts[0]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, width, depth)
    sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "extrude", {"sketch": sid, "depth": thickness, "mode": "add"})
    top = max((f for f in list_faces(part.shape) if f.surface_type == "plane"), key=lambda f: f.center[2])
    hole_params = {
        "face": {"kind": "face", "selector": refs.face_reference(part.shape, top.index)},
        "points": [[width * 0.2, depth * 0.25]],
        "diameter": hole_diameter,
        "end": "through_all",
        "hole_type": hole_type,
    }
    if hole_type == "counterbore":
        hole_params.update({"end": "blind", "depth": thickness - 2, "cbore_diameter": hole_diameter * 2, "cbore_depth": 3})
    hole_id = _add(session, part_id, "hole", hole_params)
    _add(
        session, part_id, "linear_pattern",
        {
            "features": [hole_id], "direction": {"kind": "datum_axis", "name": "x"}, "spacing": width * 0.6, "count": 2,
            "direction2": {"kind": "datum_axis", "name": "y"}, "spacing2": depth * 0.5, "count2": 2,
        },
    )
    if fillet:
        corners = [
            e for e in list_edges(part.shape)
            if e.curve_type == "line" and e.direction and abs(abs(e.direction[2]) - 1) < 1e-6
            and min(abs(e.center[0]), abs(e.center[0] - width)) < 1e-6 and min(abs(e.center[1]), abs(e.center[1] - depth)) < 1e-6
        ]
        assert len(corners) == 4
        _add(session, part_id, "fillet", {"edges": [{"kind": "edge", "selector": refs.edge_reference(part.shape, e.index)} for e in corners], "radius": fillet})
    if chamfer:
        front = [
            e for e in list_edges(part.shape)
            if e.curve_type == "line" and e.direction and abs(abs(e.direction[0]) - 1) < 1e-6 and abs(e.center[1]) < 1e-6 and abs(e.center[2] - thickness) < 1e-6
        ]
        assert len(front) == 1
        _add(session, part_id, "chamfer", {"edges": [{"kind": "edge", "selector": refs.edge_reference(part.shape, front[0].index)}], "distance": chamfer})
    save_document(document, path)
    return path


def make_assembly_file(folder: Path, name: str = "asm") -> Path:
    """An assembly of a plate and two pegs (one part file used twice), saved next to the part files."""
    from assembly_helpers import make_part_file as _part
    from shincad.assembly.fileio import new_assembly_document, save_assembly

    plate = _part(folder / "plate.shcad", box=(0, 0, 80, 40), thickness=8, holes=[(20, 20, 4), (60, 20, 4)], name="plate")
    peg = _part(folder / "peg.shcad", cylinders=[(0, 0, 4, 20)], name="peg")
    document = new_assembly_document(name)
    session = Session(document)
    assert session.execute("component_insert", {"path": str(plate)}).ok
    assert session.execute("component_insert", {"path": str(peg), "position": [20, 20, 8]}).ok
    assert session.execute("component_insert", {"path": str(peg), "position": [60, 20, 8]}).ok
    path = folder / f"{name}.shasm"
    save_assembly(document, path)
    return path


def make_harness_assembly(folder: Path, name: str = "harness") -> Path:
    """The routing test harness (plate, two connectors, two clips, one route, three wires) saved as an assembly."""
    from routing_helpers import FROMTO, build_harness, main_route
    from shincad.assembly.fileio import save_assembly

    session, _parts, _ids = build_harness(folder)
    main_route(session)
    result = session.execute("wire_fromto_import", {"text": FROMTO})
    assert result.ok, result.message
    path = folder / f"{name}.shasm"
    save_assembly(session.document, path)
    return path
