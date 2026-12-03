"""Wave Y: the standard parts library (catalog, generated parts, cache) and Smart Fastener insertion."""

from __future__ import annotations

import math
import os
import time

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad import stdparts
from shincad.assembly.bom import build_bom
from shincad.assembly.library import library
from shincad.assembly.model import get_assembly
from shincad.assembly.problem import get_status
from shincad.core.fileio import load_document
from shincad.kernel.topology import list_faces
from wave_v_helpers import new_session, pose_of


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_STDPARTS", str(tmp_path / "stdparts"))


def test_catalog_lists_every_required_standard():
    names = {s.standard for s in stdparts.all_standards()}
    assert {"ISO 4762", "ISO 4017", "ISO 4032", "ISO 7089", "ISO 15", "ISO 2338"} <= names  # Wave AF added ISO 4026, ISO 4035, DIN 127
    cap = stdparts.get_standard("iso 4762")
    assert {"M3", "M4", "M5", "M6", "M8", "M10", "M12"} <= set(cap.sizes)  # Wave AF widened it to M2..M20
    assert 20.0 in cap.lengths("M6") and 5.0 not in cap.lengths("M6")
    assert stdparts.get_standard("4017").standard == "ISO 4017"
    assert stdparts.get_standard("ISO 15").sizes[0] == "6000" and stdparts.get_standard("ISO 15").sizes[-1] == "6010"
    with pytest.raises(ValueError, match="沒有標準件"):
        stdparts.get_standard("DIN 912")
    assert stdparts.parse_size("M6x20") == ("M6", 20.0) and stdparts.parse_size("M6") == ("M6", None)


def test_specs_validate_size_and_length():
    kind = stdparts.get_standard("ISO 4762")
    assert kind.spec("M6", 20).designation == "ISO 4762 M6x20"
    with pytest.raises(ValueError, match="需要指定長度"):
        kind.spec("M6")
    with pytest.raises(ValueError, match="沒有長度"):
        kind.spec("M6", 21)
    with pytest.raises(ValueError, match="沒有尺寸"):
        kind.spec("M7", 20)
    assert stdparts.get_standard("ISO 4032").spec("M8").designation == "ISO 4032 M8"


@pytest.mark.parametrize(
    "standard,size,length,zmin,zmax",
    [
        ("ISO 4762", "M6", 20, -20.0, 6.0),
        ("ISO 4017", "M8", 30, -30.0, 5.3),
        ("ISO 4032", "M10", None, 0.0, 8.4),
        ("ISO 7089", "M6", None, 0.0, 1.6),
        ("ISO 15", "6005", None, 0.0, 12.0),
        ("ISO 2338", "6", 20, -20.0, 0.0),
    ],
)
def test_every_standard_builds_a_single_solid_with_its_bearing_face_at_zero(standard, size, length, zmin, zmax):
    path = stdparts.ensure_part(standard, size, length)
    document = load_document(path)
    part = document.parts[0]
    box = part.shape.BoundingBox()
    assert (box.zmin, box.zmax) == pytest.approx((zmin, zmax), abs=1e-6)
    assert len(part.shape.Solids()) == 1
    assert part.configs.description == stdparts.spec_of(standard, size, length)[1].designation
    assert part.material and part.material["density"] > 7000


def test_iso4762_m6x20_volume_matches_the_dimensions():
    shape = shape_of(stdparts.ensure_part("ISO 4762", "M6", 20))
    socket = 0.5 * 3 * math.sqrt(3) * (5 / math.sqrt(3)) ** 2 * 3  # hexagon area (AF 5) * depth 3
    expected = math.pi * 5**2 * 6 + math.pi * 3**2 * 20 - socket
    assert shape.Volume() == pytest.approx(expected, rel=1e-6)


def test_iso4032_nut_and_iso7089_washer_volumes():
    nut = shape_of(stdparts.ensure_part("ISO 4032", "M6"))
    hexagon = 0.5 * 3 * math.sqrt(3) * (10 / math.sqrt(3)) ** 2
    assert nut.Volume() == pytest.approx((hexagon - math.pi * 3**2) * 5.2, rel=1e-6)
    washer = shape_of(stdparts.ensure_part("ISO 7089", "M6"))
    assert washer.Volume() == pytest.approx(math.pi * (6**2 - 3.2**2) * 1.6, rel=1e-6)


def test_parts_are_cached_and_not_rebuilt():
    first = stdparts.ensure_part("ISO 4762", "M6", 20)
    stamp = first.stat().st_mtime_ns
    time.sleep(0.02)
    again = stdparts.ensure_part("ISO 4762", "M6", 20)
    assert again == first and again.stat().st_mtime_ns == stamp
    assert os.fspath(first).startswith(os.environ["SHINCAD_STDPARTS"])


def test_mate_faces_find_the_shank_and_the_bearing_face():
    shape = shape_of(stdparts.ensure_part("ISO 4762", "M6", 20))
    faces = stdparts.mate_faces(shape)
    radius, index = faces.cylinder_near(3.0)
    assert radius == pytest.approx(3.0) and list_faces(shape)[index].surface_type == "cylinder"
    stop = list_faces(shape)[faces.stop]
    assert stop.normal[2] == pytest.approx(-1.0) and stop.center[2] == pytest.approx(0.0)
    assert stdparts.mate_faces(shape_of(stdparts.ensure_part("ISO 2338", "6", 20))).stop is None


# -- stdpart_insert ----------------------------------------------------------------------------------------------


@pytest.fixture
def plate_rig(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 100, 100), thickness=10, holes=[(50, 50, 3.3)], name="板")
    document, session = new_session()
    plate_id = session.execute("component_insert", {"path": str(plate), "fixed": True}).data["component_id"]
    shape = shape_of(plate)
    return {
        "document": document, "session": session, "plate": plate_id, "shape": shape,
        "hole": find_face(shape, "cylinder", radius=3.3),
        "top": find_face(shape, "plane", normal=(0, 0, 1)),
        "bottom": find_face(shape, "plane", normal=(0, 0, -1)),
    }


def test_stdpart_list_command(plate_rig):
    result = plate_rig["session"].execute("stdpart_list", {})
    assert result.ok
    standards = {s["standard"]: s for s in result.data["standards"]}
    assert {"ISO 4762", "ISO 4017", "ISO 4032", "ISO 7089", "ISO 15", "ISO 2338"} <= set(standards)
    assert 20.0 in standards["ISO 4762"]["lengths_mm"]["M6"]
    assert "lengths_mm" not in standards["ISO 4032"]
    only = plate_rig["session"].execute("stdpart_list", {"standard": "ISO 15"})
    assert [s["standard"] for s in only.data["standards"]] == ["ISO 15"]


def test_insert_without_a_hole_places_it_beside_the_plate(plate_rig):
    r = plate_rig["session"].execute("stdpart_insert", {"standard": "ISO 4762", "size": "M6", "length": 20})
    assert r.ok, r.message
    assert r.data["designation"] == "ISO 4762 M6x20" and "mates" not in r.data
    assert get_assembly(plate_rig["document"]).component(r.data["component_id"]).name == "ISO 4762 M6x20-1"


def test_insert_errors_are_plain_chinese(plate_rig):
    session = plate_rig["session"]
    r = session.execute("stdpart_insert", {"standard": "ISO 4762", "size": "M6", "length": 21})
    assert not r.ok and "沒有長度" in r.message
    r = session.execute("stdpart_insert", {"standard": "ISO 4762", "size": "M6"})
    assert not r.ok and "需要指定長度" in r.message
    r = session.execute("stdpart_insert", {"standard": "XYZ", "size": "M6"})
    assert not r.ok and "沒有標準件" in r.message
    r = session.execute(
        "stdpart_insert",
        {"standard": "ISO 4762", "size": "M12", "length": 40, "hole": {"component": plate_rig["plate"], "index": plate_rig["hole"]}},
    )
    assert not r.ok and "不相符" in r.message
    r = session.execute(
        "stdpart_insert",
        {"standard": "ISO 4762", "size": "M6", "length": 20, "hole": {"component": plate_rig["plate"], "index": plate_rig["top"]}},
    )
    assert not r.ok and "圓柱面" in r.message


def test_smart_fastener_screw_goes_into_the_hole_and_sits_on_the_plate(plate_rig):
    session, document = plate_rig["session"], plate_rig["document"]
    hole = {"component": plate_rig["plate"], "index": plate_rig["hole"]}
    stop = {"component": plate_rig["plate"], "index": plate_rig["top"]}
    r = session.execute(
        "stdpart_insert", {"standard": "ISO 4762", "size": "M6", "length": 20, "hole": hole, "stop": stop}
    )
    assert r.ok, r.message
    assert len(r.data["mates"]) == 2
    pose = pose_of(document, r.data["component_id"])
    assert pose[:3, 3] == pytest.approx([50, 50, 10], abs=1e-6)  # head underside on the plate top, on the hole axis
    assert pose[:3, 2] == pytest.approx([0, 0, 1], abs=1e-6)  # shank points down into the plate
    assert get_status(document).solved
    assert r.data["degrees_of_freedom"] == 1  # it can still spin about its axis
    assert [m.type for m in get_assembly(document).mates] == ["concentric", "coincident"]


def test_screw_from_the_other_side_with_flip_and_no_stop_face(plate_rig):
    session, document = plate_rig["session"], plate_rig["document"]
    hole = {"component": plate_rig["plate"], "index": plate_rig["hole"]}
    r = session.execute("stdpart_insert", {"standard": "ISO 4762", "size": "M6", "length": 20, "hole": hole, "flip": True})
    assert r.ok, r.message
    assert len(r.data["mates"]) == 1 and "止擋面" in r.data["note"]
    pose = pose_of(document, r.data["component_id"])
    assert pose[:3, 2] == pytest.approx([0, 0, -1], abs=1e-6)  # inserted from below
    assert pose[2, 3] == pytest.approx(0.0, abs=1e-6)  # at the lower end of the hole


def test_washer_and_nut_stack_on_the_screw(plate_rig):
    session, document = plate_rig["session"], plate_rig["document"]
    plate = plate_rig["plate"]
    hole = {"component": plate, "index": plate_rig["hole"]}
    screw = session.execute(
        "stdpart_insert",
        {"standard": "ISO 4762", "size": "M6", "length": 30, "hole": hole, "stop": {"component": plate, "index": plate_rig["top"]}},
    )
    assert screw.ok, screw.message
    screw_id = screw.data["component_id"]
    screw_shape = library.load(get_assembly(document).component(screw_id).part_path)[0]
    shank = stdparts.mate_faces(screw_shape).cylinder_near(3.0)[1]
    # washer under the plate: on the screw's shank, against the plate's underside
    washer = session.execute(
        "stdpart_insert",
        {"standard": "ISO 7089", "size": "M6", "hole": {"component": screw_id, "index": shank},
         "stop": {"component": plate, "index": plate_rig["bottom"]}},
    )
    assert washer.ok, washer.message
    wpose = pose_of(document, washer.data["component_id"])
    assert wpose[:3, 3] == pytest.approx([50, 50, 0], abs=1e-6) and wpose[:3, 2] == pytest.approx([0, 0, -1], abs=1e-6)
    # the nut against the washer's lower face
    washer_shape = library.load(get_assembly(document).component(washer.data["component_id"]).part_path)[0]
    top_local = next(f.index for f in list_faces(washer_shape) if f.surface_type == "plane" and f.normal[2] > 0.99)
    nut = session.execute(
        "stdpart_insert",
        {"standard": "ISO 4032", "size": "M6", "hole": {"component": screw_id, "index": shank},
         "stop": {"component": washer.data["component_id"], "index": top_local}},
    )
    assert nut.ok, nut.message
    npose = pose_of(document, nut.data["component_id"])
    assert npose[:3, 3] == pytest.approx([50, 50, -1.6], abs=1e-6) and npose[:3, 2] == pytest.approx([0, 0, -1], abs=1e-6)
    assert get_status(document).solved
    # the BOM shows the standard designations
    rows = {r.name: r for r in build_bom(get_assembly(document))}
    assert {r.description for r in rows.values()} >= {"ISO 4762 M6x30", "ISO 7089 M6", "ISO 4032 M6"}


def test_bearing_and_dowel_pin_use_the_matching_cylinder(tmp_path, plate_rig):
    session, document = plate_rig["session"], plate_rig["document"]
    housing = make_part_file(tmp_path / "housing.shcad", box=(0, 0, 100, 100), thickness=12, holes=[(50, 50, 23.5)], name="殼")
    shape = shape_of(housing)
    house = session.execute("component_insert", {"path": str(housing), "position": [200, 0, 0], "fixed": True}).data["component_id"]
    r = session.execute(
        "stdpart_insert",
        {"standard": "ISO 15", "size": "6005",
         "hole": {"component": house, "index": find_face(shape, "cylinder", radius=23.5)},
         "stop": {"component": house, "index": find_face(shape, "plane", normal=(0, 0, 1))}},
    )
    assert r.ok, r.message
    assert pose_of(document, r.data["component_id"])[:3, 3] == pytest.approx([250, 50, 12], abs=1e-6)
    pin = session.execute(
        "stdpart_insert",
        {"standard": "ISO 2338", "size": "6", "length": 12,
         "hole": {"component": plate_rig["plate"], "index": plate_rig["hole"]},
         "stop": {"component": plate_rig["plate"], "index": plate_rig["top"]}},
    )
    assert pin.ok, pin.message
    assert len(pin.data["mates"]) == 1  # a pin has no bearing face: concentric only
