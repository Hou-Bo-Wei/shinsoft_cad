"""Wave M engine tests: mates on reference geometry, angle mate through 0/180, exploded view."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import make_part_file, make_part_with_datums
from shincad.assembly import poses as P
from shincad.assembly.explode import explode_offsets, exploded_poses
from shincad.assembly.fileio import load_assembly, new_assembly_document, save_assembly
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, get_assembly
from shincad.assembly.problem import get_status
from shincad.core.commands import default_registry
from shincad.core.session import Session


@pytest.fixture
def session():
    return Session(new_assembly_document())


@pytest.fixture
def parts(tmp_path):
    base = make_part_file(tmp_path / "base.shcad", box=(0, 0, 80, 60), thickness=10, name="底座")
    arm = make_part_with_datums(tmp_path / "arm.shcad", name="臂")
    slab = make_part_file(tmp_path / "slab.shcad", box=(0, 0, 30, 20), thickness=6, name="蓋板")
    return base, arm, slab


def ok(result):
    assert result.ok, result.message
    return result.data


def insert(session, path, **extra):
    return ok(session.execute("component_insert", {"path": str(path), **extra}))["component_id"]


def transform(session, cid):
    return P.from_list(get_assembly(session.document).component(cid).transform)


# --------------------------------------------------------------------------- reference geometry mates


def test_component_datum_features_are_listed_for_the_ai(session, parts):
    arm = insert(session, parts[1])
    geometry = ok(session.execute("component_geometry", {"component_id": arm}))
    kinds = {d["type"]: d for d in geometry["datums"]}
    assert set(kinds) == {"ref_plane", "ref_axis"}
    assert kinds["ref_plane"]["normal_or_direction"] == [0.0, 0.0, 1.0]
    assert kinds["ref_axis"]["normal_or_direction"] == [0.0, 0.0, 1.0]


def test_mate_component_front_plane_to_assembly_right_plane(session, parts):
    insert(session, parts[0])
    slab = insert(session, parts[2], position=[200, 100, 50], fixed=False)
    ok(session.execute("mate_add", {"type": "coincident", "alignment": "anti_aligned", "refs": [
        {"kind": "plane", "name": "right"}, {"kind": "plane", "name": "front", "component": slab}]}))
    pose = transform(session, slab)
    # the front plane (XZ, normal -Y) of the slab now lies in the assembly's right plane (YZ, normal +X)
    normal = pose[:3, :3] @ np.array([0.0, -1.0, 0.0])
    assert normal == pytest.approx([-1.0, 0.0, 0.0], abs=1e-6) or normal == pytest.approx([1.0, 0.0, 0.0], abs=1e-6)
    assert pose[0, 3] == pytest.approx(0.0, abs=1e-6)


def test_mate_on_a_reference_plane_and_a_reference_axis(session, parts):
    insert(session, parts[0])
    arm = insert(session, parts[1], position=[300, 20, 40], fixed=False)
    datums = ok(session.execute("component_geometry", {"component_id": arm}))["datums"]
    plane_id = next(d["id"] for d in datums if d["type"] == "ref_plane")
    ok(session.execute("mate_add", {"type": "coincident", "alignment": "aligned", "refs": [
        {"kind": "plane", "name": "top"}, {"kind": "ref_plane", "component": arm, "feature": plane_id}]}))
    pose = transform(session, arm)
    assert pose[2, 3] + 15.0 == pytest.approx(0.0, abs=1e-6)  # the 15 mm plane sits on the assembly's top plane
    axis_name = next(d["name"] for d in datums if d["type"] == "ref_axis")
    result = session.execute("mate_add", {"type": "concentric", "alignment": "aligned", "refs": [
        {"kind": "ref_axis", "component": arm, "feature": axis_name},
        {"kind": "plane", "name": "front"}]})
    assert not result.ok  # an axis cannot be concentric with a plane: a clear message, nothing added
    assert "同軸心" in result.message
    assert len(get_assembly(session.document).mates) == 1


def test_unknown_reference_feature_is_a_clear_error(session, parts):
    insert(session, parts[0])
    arm = insert(session, parts[1], fixed=False)
    result = session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "plane", "name": "top"}, {"kind": "ref_plane", "component": arm, "feature": "nope"}]})
    assert not result.ok and "基準面" in result.message and "可用" in result.message


def test_reference_mates_survive_save_and_reload(session, parts, tmp_path):
    insert(session, parts[0])
    arm = insert(session, parts[1], position=[300, 20, 40], fixed=False)
    datums = ok(session.execute("component_geometry", {"component_id": arm}))["datums"]
    plane = next(d["id"] for d in datums if d["type"] == "ref_plane")
    ok(session.execute("mate_add", {"type": "coincident", "alignment": "aligned", "refs": [
        {"kind": "plane", "name": "top"}, {"kind": "ref_plane", "component": arm, "feature": plane}]}))
    path = tmp_path / "ref.shasm"
    save_assembly(session.document, path)
    reopened = load_assembly(path)
    assembly = get_assembly(reopened)
    assert assembly.mates[0].refs[1].kind == "ref_plane" and assembly.mates[0].refs[1].feature == plane
    assert get_status(reopened).mates[assembly.mates[0].id][0] == "ok"
    library.invalidate()


# --------------------------------------------------------------------------- angle mate through 0 / 180


def test_angle_mate_between_component_and_assembly_plane_through_0_and_180(session, parts):
    insert(session, parts[0])
    slab = insert(session, parts[2], position=[0, 0, 40], fixed=False)
    ok(session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "origin"}, {"kind": "origin", "component": slab}]}))
    mate = ok(session.execute("mate_add", {"type": "angle", "value": 40.0, "alignment": "aligned", "refs": [
        {"kind": "plane", "name": "top"}, {"kind": "plane", "name": "top", "component": slab}]}))["mate_id"]
    for value in (0.0, 180.0, 0.001, 179.999, 90.0, 0.0, 180.0):
        ok(session.execute("mate_edit", {"mate_id": mate, "value": value}))
        pose = transform(session, slab)
        n = pose[:3, :3] @ np.array([0.0, 0.0, 1.0])
        measured = math.degrees(math.atan2(np.linalg.norm(np.cross([0, 0, 1], n)), n[2]))
        assert measured == pytest.approx(value, abs=1e-3), value


# --------------------------------------------------------------------------- exploded view


def three(session, parts):
    base = insert(session, parts[0])
    arm = insert(session, parts[1], position=[0, 0, 12], fixed=False)
    slab = insert(session, parts[2], position=[0, 0, 40], fixed=False)
    return base, arm, slab


def test_explode_steps_are_display_offsets_and_leave_the_poses_alone(session, parts):
    base, arm, slab = three(session, parts)
    before = {c.id: np.array(c.transform) for c in get_assembly(session.document).components}
    step = ok(session.execute("explode_step_add", {"components": [arm], "direction": {"axis": "z"}, "distance": 40}))
    assert step["offsets"][arm] == [0.0, 0.0, 40.0]
    ok(session.execute("explode_step_add", {"components": [slab], "direction": {"vector": [1, 0, 0]}, "distance": 25}))
    assembly = get_assembly(session.document)
    assert assembly.explode.active and len(assembly.explode.steps) == 2
    assert [s.name for s in assembly.explode.steps] == ["步驟1", "步驟2"]
    after = {c.id: np.array(c.transform) for c in assembly.components}
    assert all(np.allclose(before[k], after[k]) for k in before)
    offsets = explode_offsets(assembly)
    assert np.allclose(offsets[arm], [0, 0, 40]) and np.allclose(offsets[slab], [25, 0, 0])
    moved = exploded_poses(dict(after), offsets, 0.5)
    assert moved[arm][2, 3] == pytest.approx(after[arm][2, 3] + 20.0)


def test_auto_spacing_spreads_several_components_in_order(session, parts):
    base, arm, slab = three(session, parts)
    ok(session.execute("explode_step_add", {
        "components": [slab, arm], "direction": {"axis": "z"}, "distance": 30, "auto_space": True, "spacing": 20}))
    offsets = explode_offsets(get_assembly(session.document))
    # the arm is lower than the slab, so it moves 30 and the slab 50: the stack order is kept
    assert offsets[arm][2] == pytest.approx(30.0) and offsets[slab][2] == pytest.approx(50.0)


def test_direction_can_follow_a_face_normal_and_reverse_flips_it(session, parts):
    base, arm, slab = three(session, parts)
    from shincad.kernel.topology import list_faces

    shape, _ = library.load(get_assembly(session.document).component(base).part_path)
    top = next(f.index for f in list_faces(shape) if f.surface_type == "plane" and f.normal and f.normal[2] > 0.99)
    ok(session.execute("explode_step_add", {
        "components": [slab], "direction": {"ref": {"kind": "face", "component": base, "index": top}},
        "distance": 10, "reverse": True}))
    assert explode_offsets(get_assembly(session.document))[slab] == pytest.approx([0, 0, -10])


def test_toggle_edit_reorder_delete_clear_and_undo(session, parts):
    base, arm, slab = three(session, parts)
    first = ok(session.execute("explode_step_add", {"components": [arm], "direction": {"axis": "z"}}))["step_id"]
    second = ok(session.execute("explode_step_add", {"components": [slab], "direction": {"axis": "y"}}))["step_id"]
    ok(session.execute("explode_toggle", {}))
    assert not get_assembly(session.document).explode.active
    ok(session.execute("explode_animate", {"exploded": True}))
    assert get_assembly(session.document).explode.active
    ok(session.execute("explode_step_edit", {"step_id": first, "distance": 70, "name": "上移"}))
    ok(session.execute("explode_step_reorder", {"step_id": second, "index": 0}))
    assert [s.id for s in get_assembly(session.document).explode.steps] == [second, first]
    assert get_assembly(session.document).explode.step(first).distance == 70
    ok(session.execute("explode_step_delete", {"step_id": second}))
    session.undo()
    assert len(get_assembly(session.document).explode.steps) == 2
    info = ok(session.execute("explode_info", {}))
    assert info["exploded"] and len(info["steps"]) == 2
    ok(session.execute("explode_clear", {}))
    assert "explode" not in session.document.assembly_data
    assert not session.execute("explode_toggle", {}).ok  # nothing to toggle
    bad = session.execute("explode_step_add", {"components": ["nope"], "direction": {"axis": "x"}})
    assert not bad.ok and "找不到" in bad.message


def test_explosion_stays_relative_when_a_component_moves(session, parts):
    base, arm, slab = three(session, parts)
    ok(session.execute("explode_step_add", {"components": [slab], "direction": {"axis": "z"}, "distance": 30}))
    ok(session.execute("component_move", {"component_id": slab, "position": [20, 10, 60]}))
    offsets = explode_offsets(get_assembly(session.document))
    assert np.allclose(offsets[slab], [0, 0, 30])  # same shift, now from the new place
    shown = exploded_poses({slab: transform(session, slab)}, offsets)
    assert shown[slab][:3, 3] == pytest.approx([20, 10, 90])


def test_explode_is_saved_only_when_there_are_steps_and_old_files_load(session, parts, tmp_path):
    base, arm, slab = three(session, parts)
    assert "explode" not in session.document.assembly_data
    ok(session.execute("explode_step_add", {"components": [arm, slab], "direction": {"axis": "z"}, "distance": 20,
                                            "auto_space": True}))
    ok(session.execute("explode_toggle", {"exploded": False}))
    path = tmp_path / "ex.shasm"
    save_assembly(session.document, path)
    reopened = load_assembly(path)
    explode = get_assembly(reopened).explode
    assert [s.components for s in explode.steps] == [[arm, slab]] and explode.active is False
    assert explode.steps[0].auto_space
    legacy = Assembly.from_dict({"components": [], "mates": [], "motors": []})
    assert legacy.explode.is_empty()


def test_deleting_a_component_drops_it_from_the_steps(session, parts):
    base, arm, slab = three(session, parts)
    ok(session.execute("explode_step_add", {"components": [arm, slab], "direction": {"axis": "z"}}))
    ok(session.execute("explode_step_add", {"components": [slab], "direction": {"axis": "x"}}))
    ok(session.execute("component_delete", {"component_id": slab}))
    steps = get_assembly(session.document).explode.steps
    assert [s.components for s in steps] == [[arm]]


def test_explode_commands_have_chinese_ai_schemas():
    registry = default_registry()
    specs = [registry.get(name) for name in registry.names() if name.startswith("explode_")]
    assert len(specs) == 8
    for spec in specs:
        assert spec.assembly_only and spec.label
        assert any("一" <= ch <= "鿿" for ch in spec.description)
