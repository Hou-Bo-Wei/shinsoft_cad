"""Wave AF: the larger standard parts catalog and the 智慧扣件 (fill a hole pattern with screw, washer and nut)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad import stdparts
from shincad.assembly.interference import check_interference
from shincad.assembly.library import library
from shincad.assembly.model import get_assembly
from shincad.assembly.problem import get_status
from wave_v_helpers import insert, new_session, pose_of


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_STDPARTS", str(tmp_path / "stdparts"))


HOLES = [(10, 10, 3.2), (50, 10, 3.2), (10, 30, 3.2), (50, 30, 3.2)]


@pytest.fixture
def plate(tmp_path):
    path = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), thickness=8, holes=HOLES, name="孔板")
    document, session = new_session()
    plate_id = insert(session, path, fixed=True)
    hole = find_face(shape_of(path), "cylinder", near=(10, 10, 4))
    return {"document": document, "session": session, "plate": plate_id, "hole": hole, "path": path}


def test_catalog_has_the_new_standards_and_sizes():
    names = {s.standard for s in stdparts.all_standards()}
    assert {"ISO 4026", "ISO 4035", "DIN 127"} <= names
    cap = stdparts.get_standard("ISO 4762")
    assert cap.sizes[0] == "M2" and cap.sizes[-1] == "M20" and "M14" in cap.sizes
    assert 12.0 in stdparts.get_standard("iso 4026").lengths("M6")
    assert stdparts.get_standard("DIN 127").spec("M6").designation == "DIN 127 M6"
    assert stdparts.get_standard("4035").role == "nut"


@pytest.mark.parametrize(
    "standard,size,length,zmin,zmax",
    [
        ("ISO 4026", "M6", 12, -12.0, 0.0),
        ("ISO 4035", "M8", None, 0.0, 4.0),
        ("DIN 127", "M6", None, 0.0, 3.2),
        ("ISO 4762", "M20", 40, -40.0, 20.0),
        ("ISO 4762", "M2", 8, -8.0, 2.0),
        ("ISO 4032", "M14", None, 0.0, 12.8),
        ("ISO 7089", "M2.5", None, 0.0, 0.5),
    ],
)
def test_new_parts_are_generated_with_the_right_extent(standard, size, length, zmin, zmax):
    shape = shape_of(stdparts.ensure_part(standard, size, length))
    box = shape.BoundingBox()
    assert (box.zmin, box.zmax) == pytest.approx((zmin, zmax), abs=1e-6)
    assert shape.Volume() > 0


def test_set_screw_sits_in_a_hole_with_a_concentric_mate_only(plate):
    r = plate["session"].execute(
        "stdpart_insert",
        {"standard": "ISO 4026", "size": "M6", "length": 8, "hole": {"component": plate["plate"], "index": plate["hole"]}},
    )
    assert r.ok, r.message
    assert len(r.data["mates"]) == 1
    assert get_status(plate["document"]).solved


def test_drop_style_insert_finds_the_entrance_face_itself(plate):
    r = plate["session"].execute(
        "stdpart_insert",
        {"standard": "ISO 4762", "size": "M6", "length": 12, "auto_stop": True,
         "hole": {"component": plate["plate"], "index": plate["hole"]}},
    )
    assert r.ok, r.message
    assert len(r.data["mates"]) == 2  # concentric + coincident
    z = pose_of(plate["document"], r.data["component_id"])[2, 3]
    assert z == pytest.approx(8.0, abs=1e-6)  # the head sits on the top face
    # looking from below puts it under the plate instead
    r2 = plate["session"].execute(
        "stdpart_insert",
        {"standard": "ISO 4762", "size": "M6", "length": 12, "auto_stop": True, "toward": [0, 0, -1],
         "hole": {"component": plate["plate"], "index": plate["hole"]}},
    )
    assert r2.ok, r2.message
    pose = pose_of(plate["document"], r2.data["component_id"])
    assert pose[2, 3] == pytest.approx(0.0, abs=1e-6) and pose[2, 2] == pytest.approx(-1.0)


def test_smart_fasteners_fill_a_four_hole_pattern_with_screw_washer_and_nut(plate):
    session, document = plate["session"], plate["document"]
    r = session.execute(
        "stdpart_smart_fasteners",
        {"holes": [{"component": plate["plate"], "index": plate["hole"]}], "washer": True, "nut": True, "nut_washer": True},
    )
    assert r.ok, r.message
    assert r.data["count"] == 4
    assembly = get_assembly(document)
    assert len(assembly.components) == 1 + 4 * 4  # plate + (washer, screw, far washer, nut) per hole
    first = r.data["fasteners"][0]
    assert first["size"] == "M6"
    assert first["length"] >= 8 + 1.6 * 2 + 5.2  # long enough for plate, two washers and the nut
    status = get_status(document)
    assert status.solved and not [m for m, (state, _) in status.mates.items() if state == "error"]
    # the four screws really sit in the four holes, heads on the washers on the top face (z = 8 + 1.6)
    screws = [f["screw"] for f in r.data["fasteners"]]
    spots = sorted((round(pose_of(document, s)[0, 3]), round(pose_of(document, s)[1, 3])) for s in screws)
    assert spots == sorted((x, y) for x, y, _ in HOLES)
    assert {round(float(pose_of(document, s)[2, 3]), 6) for s in screws} == {9.6}
    # nut under the plate: its bearing face on the plate's underside (z = 0 minus the washer)
    nut_ids = [f["components"][-1] for f in r.data["fasteners"]]
    assert {round(float(pose_of(document, n)[2, 3]), 6) for n in nut_ids} == {-1.6}
    assert all(pose_of(document, n)[2, 2] == pytest.approx(-1.0) for n in nut_ids)
    # nothing interferes (the shank is thinner than the hole)
    assert check_interference(assembly) == []


def test_smart_fasteners_one_undo_step_and_a_single_hole_without_similar(plate):
    session, document = plate["session"], plate["document"]
    r = session.execute(
        "stdpart_smart_fasteners",
        {"holes": [{"component": plate["plate"], "index": plate["hole"]}], "similar": False, "standard": "ISO 4017", "size": "M6", "length": 16},
    )
    assert r.ok, r.message
    assert r.data["count"] == 1 and len(get_assembly(document).components) == 2
    assert session.undo()
    assert len(get_assembly(document).components) == 1


def test_smart_fasteners_with_spring_washer_and_thin_nut(plate):
    r = plate["session"].execute(
        "stdpart_smart_fasteners",
        {"holes": [{"component": plate["plate"], "index": plate["hole"]}], "similar": False, "nut": True,
         "nut_standard": "ISO 4035", "spring_washer": True},
    )
    assert r.ok, r.message
    names = [get_assembly(plate["document"]).component(c).name for c in r.data["fasteners"][0]["components"]]
    assert any(n.startswith("DIN 127") for n in names) and any(n.startswith("ISO 4035") for n in names)


def test_smart_fasteners_ask_for_a_cylindrical_face(plate):
    top = find_face(shape_of(plate["path"]), "plane", normal=(0, 0, 1))
    r = plate["session"].execute("stdpart_smart_fasteners", {"holes": [{"component": plate["plate"], "index": top}]})
    assert not r.ok and "圓柱" in r.message


def test_smart_fasteners_rotated_plate(tmp_path):
    """The plate lies on its side: the screws still go in from the side facing the viewer."""
    path = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 20), thickness=6, holes=[(10, 10, 2.2), (30, 10, 2.2)], name="板")
    document, session = new_session()
    plate_id = insert(session, path, fixed=True, rotation=[90, 0, 0])
    hole = find_face(shape_of(path), "cylinder", near=(10, 10, 3))
    r = session.execute(
        "stdpart_smart_fasteners", {"holes": [{"component": plate_id, "index": hole}], "toward": [0, -1, 0], "size": "M4"}
    )
    assert r.ok, r.message
    assert r.data["count"] == 2
    for fastener in r.data["fasteners"]:
        pose = pose_of(document, fastener["screw"])
        assert abs(pose[1, 2]) == pytest.approx(1.0, abs=1e-6)  # the screw axis is along Y now
