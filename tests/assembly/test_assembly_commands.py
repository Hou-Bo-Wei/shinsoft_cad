"""Assembly commands, files, interference and motion on real part files."""

from __future__ import annotations

import math
import shutil

import numpy as np
import pytest

from assembly_helpers import build_crank_slider, find_circle_edge, find_face, make_part_file
from shincad.assembly import poses as P
from shincad.assembly.fileio import load_assembly, new_assembly_document, save_assembly
from shincad.assembly.interference import check_interference
from shincad.assembly.library import library
from shincad.assembly.model import get_assembly
from shincad.assembly.motion import MotionError, MotionStudy
from shincad.assembly.problem import get_status
from shincad.core.commands import default_registry
from shincad.core.session import Session
from shincad.llm.assistant_tools import build_toolset


@pytest.fixture
def parts(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), holes=[(30, 20, 5)], name="板")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    return plate, pin


@pytest.fixture
def session():
    return Session(new_assembly_document())


def shape_of(path):
    shape, error = library.load(path)
    assert shape is not None, error
    return shape


def ok(result):
    assert result.ok, result.message
    return result.data


def insert(session, path, **extra):
    return ok(session.execute("component_insert", {"path": str(path), **extra}))["component_id"]


def pin_in_plate(session, parts):
    """Plate fixed at the origin, pin concentric with its hole and flush with the bottom face."""
    plate_path, pin_path = parts
    plate = insert(session, plate_path)
    pin = insert(session, pin_path)
    plate_shape, pin_shape = shape_of(plate_path), shape_of(pin_path)
    hole = find_face(plate_shape, "cylinder")
    shaft = find_face(pin_shape, "cylinder")
    ok(session.execute("mate_add", {
        "type": "concentric",
        "refs": [{"kind": "face", "component": plate, "index": hole}, {"kind": "face", "component": pin, "index": shaft}],
    }))
    plate_bottom = find_face(plate_shape, "plane", normal=(0, 0, -1))
    pin_bottom = find_face(pin_shape, "plane", normal=(0, 0, -1))
    ok(session.execute("mate_add", {
        "type": "coincident",
        "refs": [
            {"kind": "face", "component": plate, "index": plate_bottom},
            {"kind": "face", "component": pin, "index": pin_bottom},
        ],
    }))
    return plate, pin


def test_registry_has_assembly_commands_but_part_assistant_does_not_see_them():
    names = default_registry().names()
    for expected in ("component_insert", "component_move", "component_delete", "component_fix", "component_float",
                     "mate_add", "mate_edit", "mate_delete", "mate_suppress", "interference_check", "motor_add"):
        assert expected in names
    part_tools = {t["function"]["name"] for t in build_toolset().tools}
    assert "mate_add" not in part_tools and "feature_add__box" in part_tools
    assembly_tools = {t["function"]["name"] for t in build_toolset(include_assembly=True).tools}
    assert {"component_insert", "mate_add", "interference_check"} <= assembly_tools


def test_first_component_is_fixed_at_the_origin_and_the_second_goes_beside_it(session, parts):
    plate = insert(session, parts[0])
    pin = insert(session, parts[1])
    assembly = get_assembly(session.document)
    first, second = assembly.component(plate), assembly.component(pin)
    assert first.fixed and not second.fixed
    assert np.allclose(P.from_list(first.transform), np.eye(4))
    assert P.from_list(second.transform)[0, 3] > 60  # beside the plate, not overlapping it
    assert first.name == "plate-1"


def test_part_documents_reject_assembly_commands():
    from shincad.core.document import Document

    document = Document()
    result = Session(document).execute("component_insert", {"path": "x.shcad"})
    assert not result.ok and "不是組合件" in result.message


def test_pin_in_hole_has_one_rotational_dof_and_keeps_its_place(session, parts):
    plate, pin = pin_in_plate(session, parts)
    info = ok(session.execute("assembly_info", {}))
    by_id = {c["id"]: c for c in info["components"]}
    assert by_id[plate]["state"] == "fixed"
    assert by_id[pin]["state"] == "under_defined" and by_id[pin]["degrees_of_freedom"] == 1
    assert info["total_degrees_of_freedom"] == 1
    status = get_status(session.document)
    assert status.components[pin].rotational == 1 and status.components[pin].translational == 0
    transform = P.from_list(get_assembly(session.document).component(pin).transform)
    assert np.allclose(transform[:2, 3], [30, 20], atol=1e-5)  # on the hole axis
    assert transform[2, 3] == pytest.approx(0.0, abs=1e-5)  # flush with the plate's bottom face
    assert abs(transform[2, 2]) == pytest.approx(1.0)


def test_move_command_keeps_mates(session, parts):
    _, pin = pin_in_plate(session, parts)
    data = ok(session.execute("component_move", {"component_id": pin, "position": [100, 100, 100]}))
    assert data["reached_target"] is False
    position = data["position"]
    assert position[0] == pytest.approx(30, abs=1e-4) and position[1] == pytest.approx(20, abs=1e-4)
    result = session.execute("component_move", {"component_id": get_assembly(session.document).components[0].id,
                                                "position": [1, 1, 1]})
    assert not result.ok and "固定" in result.message


def test_unmated_component_moves_freely_and_float_fix_work(session, parts):
    plate = insert(session, parts[0])
    pin = insert(session, parts[1])
    data = ok(session.execute("component_move", {"component_id": pin, "position": [5, 6, 7], "rotation": [0, 90, 0]}))
    assert data["reached_target"] is True
    ok(session.execute("component_float", {"component_id": plate}))
    assert not get_assembly(session.document).component(plate).fixed
    ok(session.execute("component_fix", {"component_id": plate}))
    assert get_assembly(session.document).component(plate).fixed


def test_conflicting_mate_is_refused_with_names_and_the_document_is_restored(session, parts):
    plate, pin = pin_in_plate(session, parts)
    before = session.document.to_dict()
    plate_shape = shape_of(parts[0])
    top = find_face(plate_shape, "plane", normal=(0, 0, 1))
    pin_top = find_face(shape_of(parts[1]), "plane", normal=(0, 0, 1))
    result = session.execute("mate_add", {
        "type": "distance", "value": 40.0, "alignment": "anti_aligned",
        "refs": [{"kind": "face", "component": plate, "index": top}, {"kind": "face", "component": pin, "index": pin_top}],
    })
    assert not result.ok
    assert "衝突" in result.message and "重合1" in result.message and "距離1" in result.message
    assert session.document.to_dict() == before


def test_mate_undo_redo_and_delete(session, parts):
    _, pin = pin_in_plate(session, parts)
    assert session.undo_label == "新增結合"
    session.undo()
    assert len(get_assembly(session.document).mates) == 1
    session.redo()
    assert len(get_assembly(session.document).mates) == 2
    mate_id = get_assembly(session.document).mates[1].id
    ok(session.execute("mate_delete", {"mate_id": mate_id}))
    assert ok(session.execute("assembly_info", {}))["total_degrees_of_freedom"] == 2  # only concentric: slide + turn
    ok(session.execute("mate_suppress", {"mate_id": get_assembly(session.document).mates[0].id}))
    assert ok(session.execute("assembly_info", {}))["total_degrees_of_freedom"] == 6


def test_distance_mate_value_and_flip(session, parts):
    plate = insert(session, parts[0])
    pin = insert(session, parts[1])
    plate_top = find_face(shape_of(parts[0]), "plane", normal=(0, 0, 1))
    pin_bottom = find_face(shape_of(parts[1]), "plane", normal=(0, 0, -1))
    mate = ok(session.execute("mate_add", {
        "type": "distance", "value": 25.0,
        "refs": [{"kind": "face", "component": plate, "index": plate_top}, {"kind": "face", "component": pin, "index": pin_bottom}],
    }))["mate_id"]
    z = lambda: P.from_list(get_assembly(session.document).component(pin).transform)[2, 3]  # noqa: E731
    assert z() == pytest.approx(10.0 + 25.0, abs=1e-5)
    ok(session.execute("mate_edit", {"mate_id": mate, "flip": True}))
    assert z() == pytest.approx(10.0 - 25.0, abs=1e-5)


def test_interference_reports_overlap_when_the_distance_is_negative(session, parts):
    plate = insert(session, parts[0])
    pin = insert(session, parts[1])
    plate_top = find_face(shape_of(parts[0]), "plane", normal=(0, 0, 1))
    pin_bottom = find_face(shape_of(parts[1]), "plane", normal=(0, 0, -1))
    # pin placed over the plate, away from the hole
    ok(session.execute("component_move", {"component_id": pin, "position": [10, 10, 40]}))
    refs = [{"kind": "face", "component": plate, "index": plate_top}, {"kind": "face", "component": pin, "index": pin_bottom}]
    mate = ok(session.execute("mate_add", {"type": "distance", "value": 5.0, "refs": refs}))["mate_id"]
    assert ok(session.execute("interference_check", {}))["count"] == 0
    ok(session.execute("mate_edit", {"mate_id": mate, "value": -4.0}))
    report = ok(session.execute("interference_check", {}))
    assert report["count"] == 1
    assert report["interferences"][0]["volume"] == pytest.approx(math.pi * 25 * 4, rel=1e-3)
    found = check_interference(get_assembly(session.document))
    assert found[0].shape is not None


def test_missing_part_file_is_reported_not_fatal(session, parts, tmp_path):
    copy = tmp_path / "copy.shcad"
    shutil.copy(parts[1], copy)
    insert(session, parts[0])
    insert(session, copy)
    copy.unlink()
    result = session.execute("assembly_rebuild", {})
    assert result.ok
    assert any("找不到零件檔" in w for w in result.warnings)


def test_changed_part_file_is_picked_up_by_rebuild(session, parts, tmp_path):
    plate, pin = pin_in_plate(session, parts)
    # the hole moves; the mates follow it
    make_part_file(parts[0], box=(0, 0, 60, 40), holes=[(10, 30, 5)], name="板")
    assert library.is_stale(parts[0])
    ok(session.execute("assembly_rebuild", {}))
    transform = P.from_list(get_assembly(session.document).component(pin).transform)
    assert np.allclose(transform[:2, 3], [10, 30], atol=1e-4)


def test_assembly_file_roundtrip_with_relative_paths(session, parts, tmp_path):
    pin_in_plate(session, parts)
    folder = tmp_path / "proj"
    folder.mkdir()
    for part in parts:
        shutil.copy(part, folder / part.name)
    # point the components at the copies so the file can be moved around with its parts
    assembly = get_assembly(session.document)
    for component in assembly.components:
        component.part_path = str(folder / component.part_path.split("\\")[-1].split("/")[-1])
    session.document.assembly_data = assembly.to_dict()
    save_assembly(session.document, folder / "demo.shasm")
    moved = tmp_path / "moved"
    shutil.copytree(folder, moved)
    shutil.rmtree(folder)
    document = load_assembly(moved / "demo.shasm")
    loaded = get_assembly(document)
    assert [c.name for c in loaded.components] == ["plate-1", "pin-1"]
    assert all(str(moved) in c.part_path for c in loaded.components)
    assert len(loaded.mates) == 2
    assert get_status(document).total_dof == 1


def test_delete_component_removes_its_mates_and_motors(session, parts):
    plate, pin = pin_in_plate(session, parts)
    data = ok(session.execute("component_delete", {"component_id": pin}))
    assert len(data["removed_mates"]) == 2
    assert get_assembly(session.document).mates == []


def test_new_ids_never_reuse_deleted_ones(session, parts):
    first = insert(session, parts[0])
    ok(session.execute("component_delete", {"component_id": first}))
    assert insert(session, parts[0]) != first


# ---------------------------------------------------------------------------
# motion


@pytest.fixture
def crank_slider(tmp_path):
    session = Session(new_assembly_document())
    ids, shapes = build_crank_slider(session, tmp_path)
    return session, ids, shapes


def test_crank_slider_animates_a_full_turn_with_a_motor(crank_slider):
    session, ids, shapes = crank_slider
    info = ok(session.execute("assembly_info", {}))
    assert info["total_degrees_of_freedom"] == 1, info
    hinge = find_face(shapes["crank"], "cylinder", near=(0, 0, 2))
    motor_id = ok(session.execute("motor_add", {"component_id": ids["crank"], "axis": {"kind": "face", "index": hinge}}))["motor_id"]
    assembly = get_assembly(session.document)
    study = MotionStudy(assembly)
    study.drive_motor(assembly.motor(motor_id))
    for degrees in range(0, 361, 15):
        frame = study.step_to(float(degrees))
        theta = math.radians(degrees)
        expected = 30 * math.cos(theta) + math.sqrt(90**2 - (30 * math.sin(theta)) ** 2)
        assert frame.poses[ids["slider"]][0, 3] == pytest.approx(expected, abs=1e-3)
        assert frame.poses[ids["crank"]][0, 3] == pytest.approx(0.0, abs=1e-6)


def test_motor_cannot_drive_a_fixed_component(crank_slider):
    session, ids, shapes = crank_slider
    hinge = find_face(shapes["base"], "cylinder", near=(0, 0, 2))
    motor_id = ok(session.execute("motor_add", {"component_id": ids["base"], "axis": {"kind": "face", "index": hinge}}))["motor_id"]
    assembly = get_assembly(session.document)
    with pytest.raises(MotionError, match="固定"):
        MotionStudy(assembly).drive_motor(assembly.motor(motor_id))


def test_angle_mate_can_drive_a_study(session, parts):
    plate = insert(session, parts[0])
    pin = insert(session, parts[1])
    plate_top = find_face(shape_of(parts[0]), "plane", normal=(0, 0, 1))
    pin_side = find_face(shape_of(parts[1]), "plane", normal=(0, 0, 1))
    ok(session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "origin", "component": plate}, {"kind": "origin", "component": pin}]}))
    mate = ok(session.execute("mate_add", {"type": "angle", "value": 30.0, "alignment": "aligned", "refs": [
        {"kind": "face", "component": plate, "index": plate_top}, {"kind": "face", "component": pin, "index": pin_side}]}))["mate_id"]
    study = MotionStudy(get_assembly(session.document))
    study.drive_mate(mate)
    frame = study.step_to(60.0)
    normal = frame.poses[pin][:3, :3] @ np.array([0.0, 0.0, 1.0])
    assert math.degrees(math.acos(normal[2])) == pytest.approx(60.0, abs=1e-3)
    assert find_circle_edge(shape_of(parts[1]), near=(0, 0, 0)) >= 0
