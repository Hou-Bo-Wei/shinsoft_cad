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

__all__ = ["make_assembly_file", "make_dimensioned_plate", "make_harness_assembly", "make_part_file"]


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
