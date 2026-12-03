"""Wave AQ: circle-edge coincident mate, MateXpert, clearance and hole alignment, face references with undo, SpeedPak."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from assembly_helpers import find_circle_edge, find_face, make_part_file, shape_of
from shincad.assembly import matexpert, nested, speedpak
from shincad.assembly.fileio import save_assembly
from shincad.assembly.library import SPEEDPAK, library
from shincad.assembly.model import Assembly, get_assembly, set_assembly
from shincad.assembly.problem import get_status
from shincad.core.fileio import load_document
from wave_v_helpers import edge, face, insert, new_session, position_of


def pose(document, cid) -> np.ndarray:
    return np.array(get_assembly(document).component(cid).transform)


# -- circle edge <-> plane ---------------------------------------------------------------------------------


def test_circle_edge_coincident_with_a_plane_puts_the_circle_into_the_plane(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 30), thickness=10, name="plate")
    disc = make_part_file(tmp_path / "disc.shcad", cylinders=[(0, 0, 5, 4)], name="disc")
    document, session = new_session()
    cp = insert(session, plate)
    cd = insert(session, disc, position=[60, 5, 30])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    bottom_edge = find_circle_edge(shape_of(disc), near=(0, 0, 0), radius=5)
    result = session.execute("mate_add", {"type": "coincident", "refs": [edge(cd, bottom_edge), face(cp, top)]})
    assert result.ok, result.message
    p = pose(document, cd)
    assert p[2, 3] == pytest.approx(10.0, abs=1e-5)  # the circle lies in the plate's top plane (z = 10)
    assert abs(p[2, 2]) == pytest.approx(1.0, abs=1e-6)  # its axis is the plane's normal
    # it can still slide in the plane and turn: 3 degrees of freedom (2 translations + 1 rotation)
    assert get_status(document).components[cd].dof == 3


def test_smart_mate_picks_coincident_for_a_circle_edge_and_a_plane(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 30), thickness=10, name="plate")
    disc = make_part_file(tmp_path / "disc.shcad", cylinders=[(0, 0, 5, 4)], name="disc")
    document, session = new_session()
    cp, cd = insert(session, plate), insert(session, disc, position=[60, 5, 30])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    bottom_edge = find_circle_edge(shape_of(disc), near=(0, 0, 0), radius=5)
    result = session.execute("smart_mate", {"refs": [edge(cd, bottom_edge), face(cp, top)]})
    assert result.ok, result.message
    assert result.data["type"] == "coincident"
    assert pose(document, cd)[2, 3] == pytest.approx(10.0, abs=1e-5)


# -- MateXpert ------------------------------------------------------------------------------------------------


@pytest.fixture()
def two_plates(tmp_path):
    a = make_part_file(tmp_path / "a.shcad", box=(0, 0, 40, 30), thickness=10, name="a")
    b = make_part_file(tmp_path / "b.shcad", box=(0, 0, 20, 20), thickness=5, name="b")
    c = make_part_file(tmp_path / "c.shcad", box=(0, 0, 10, 10), thickness=5, name="c")
    document, session = new_session()
    ca, cb, cc = insert(session, a), insert(session, b, position=[100, 0, 0]), insert(session, c, position=[200, 0, 0])
    top_a = find_face(shape_of(a), "plane", normal=(0, 0, 1))
    under_b = find_face(shape_of(b), "plane", normal=(0, 0, -1))
    return document, session, (ca, cb, cc), (top_a, under_b)


def distance_mate(session, ca, cb, top_a, under_b, value):
    result = session.execute("mate_add", {"type": "distance", "value": value, "refs": [face(ca, top_a), face(cb, under_b)]})
    assert result.ok, result.message
    return result.data["mate_id"]


def test_redundant_mates_are_over_defined_and_one_can_be_suppressed(two_plates):
    document, session, (ca, cb, cc), (top_a, under_b) = two_plates
    m1 = distance_mate(session, ca, cb, top_a, under_b, 5)
    m2 = distance_mate(session, ca, cb, top_a, under_b, 5)  # says the same thing again
    status = get_status(document)
    assert status.solved and set(status.redundant_mates) == {m1, m2} and status.over_defined == [cb]
    found = session.execute("mate_diagnose", {})
    assert found.ok, found.message
    issue = found.data["issues"][0]
    assert issue["kind"] == "redundant" and {m["id"] for m in issue["mates"]} == {m1, m2}
    assert issue["suggestions"][0]["mate_id"] == m2  # the later one goes
    assert session.execute("mate_suppress", {"mate_id": m2, "suppressed": True}).ok
    assert get_status(document).redundant_mates == [] and get_status(document).over_defined == []
    assert session.execute("mate_diagnose", {}).data["count"] == 0


def make_conflict(document, m2, value):
    assembly = get_assembly(document)
    assembly.mate(m2).value = value
    set_assembly(document, assembly)
    document.rebuild_all()


def test_conflicting_mates_are_found_explained_and_the_unrelated_one_is_left_out(two_plates):
    document, session, (ca, cb, cc), (top_a, under_b) = two_plates
    m1 = distance_mate(session, ca, cb, top_a, under_b, 5)
    other = session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "plane", "name": "front", "component": cc}, {"kind": "plane", "name": "front"}]}).data["mate_id"]
    m2 = distance_mate(session, ca, cb, top_a, under_b, 5)
    make_conflict(document, m2, 9)
    status = get_status(document)
    assert not status.solved and set(status.conflict_mates) == {m1, m2}
    assert other not in status.conflict_mates and status.mates[m1][0] == "error" and status.over_defined == [cb] or set(status.over_defined) == {ca, cb}
    report = session.execute("mate_diagnose", {}).data
    assert not report["solved"] and report["count"] == 1
    issue = report["issues"][0]
    assert issue["kind"] == "conflict" and [m["id"] for m in issue["mates"]] == [m1, m2]
    assert "距離不同" in issue["explanation"] or "數值不同" in issue["explanation"]
    assert "5 mm" in issue["explanation"] and "9 mm" in issue["explanation"]
    # either mate can be suppressed to resolve it; the later one is suggested first
    assert [s["mate_id"] for s in issue["suggestions"]] == [m2, m1]
    assert session.execute("mate_suppress", {"mate_id": m2, "suppressed": True}).ok
    assert get_status(document).solved and get_status(document).conflict_mates == []


def test_minimal_conflict_core_ignores_mates_that_do_not_matter(two_plates):
    document, session, (ca, cb, cc), (top_a, under_b) = two_plates
    m1 = distance_mate(session, ca, cb, top_a, under_b, 5)
    side = session.execute("mate_add", {"type": "parallel", "refs": [
        {"kind": "plane", "name": "top", "component": cb}, {"kind": "plane", "name": "top"}]})  # the distance already implies it
    assert side.ok, side.message
    m3 = distance_mate(session, ca, cb, top_a, under_b, 5)
    make_conflict(document, m3, 11)
    assembly = get_assembly(document)
    report = matexpert.diagnose_assembly(assembly)
    ids = report.issues[0].mates
    assert ids == [m1, m3]  # the parallel mate is not needed to see that the two distances disagree


# -- clearance ----------------------------------------------------------------------------------------------


def test_clearance_reports_the_closest_pair_and_the_state(tmp_path):
    a = make_part_file(tmp_path / "a.shcad", box=(0, 0, 10, 10), thickness=10, name="a")
    b = make_part_file(tmp_path / "b.shcad", box=(0, 0, 10, 10), thickness=10, name="b")
    c = make_part_file(tmp_path / "c.shcad", box=(0, 0, 10, 10), thickness=10, name="c")
    document, session = new_session()
    ca = insert(session, a)
    cb = insert(session, b, position=[13, 0, 0])  # 3 mm gap
    cc = insert(session, c, position=[10, 0, 0])  # touching a, 3 mm from b? no: overlaps b (10..20 vs 13..23)
    result = session.execute("clearance_check", {"minimum": 5, "components": [ca, cb]})
    assert result.ok, result.message
    pair = result.data["pairs"][0]
    assert pair["state"] == "too_close" and pair["distance"] == pytest.approx(3.0)
    assert result.data["violations"] == 1 and not result.data["passed"]
    assert pair["point_first"][0] == pytest.approx(10.0) and pair["point_second"][0] == pytest.approx(13.0)
    assert session.execute("clearance_check", {"minimum": 2, "components": [ca, cb]}).data["passed"]
    touching = session.execute("clearance_check", {"minimum": 2, "components": [ca, cc]}).data["pairs"][0]
    assert touching["state"] == "contact" and touching["distance"] == pytest.approx(0.0)
    overlap = session.execute("clearance_check", {"minimum": 2, "components": [cb, cc]}).data["pairs"][0]
    assert overlap["state"] == "interference" and overlap["volume"] > 0
    # against: the selected component against a second set
    versus = session.execute("clearance_check", {"minimum": 5, "components": [ca], "against": [cb]})
    assert versus.data["pairs"][0]["names"] == ["a-1", "b-1"]
    assert not session.execute("clearance_check", {"minimum": 1, "components": [ca]}).ok  # one component and nothing to compare with


# -- hole alignment -------------------------------------------------------------------------------------------


def test_hole_alignment_finds_holes_that_nearly_line_up(tmp_path):
    base = make_part_file(tmp_path / "base.shcad", box=(0, 0, 40, 30), thickness=10, holes=[(10, 10, 3), (30, 10, 3), (20, 25, 3)], name="base")
    cover = make_part_file(tmp_path / "cover.shcad", box=(0, 0, 40, 30), thickness=5, holes=[(10.4, 10, 3), (30, 10, 3), (24, 25, 3)], name="cover")
    document, session = new_session()
    insert(session, base)
    cc = insert(session, cover, position=[0, 0, 10])  # sits on the base
    result = session.execute("hole_alignment_check", {"tolerance": 1.0})
    assert result.ok, result.message
    pairs = result.data["pairs"]
    assert [p["state"] for p in pairs] == ["misaligned"]
    assert pairs[0]["offset"] == pytest.approx(0.4, abs=1e-6) and pairs[0]["radius_difference"] == pytest.approx(0.0)
    everything = session.execute("hole_alignment_check", {"tolerance": 1.0, "include_aligned": True}).data["pairs"]
    assert sorted(p["state"] for p in everything) == ["aligned", "misaligned"]  # the 4 mm offset hole is too far to be a pair
    wide = session.execute("hole_alignment_check", {"tolerance": 5.0}).data["pairs"]
    assert sorted(round(p["offset"], 3) for p in wide) == [0.4, 4.0]
    assert cc in {pairs[0]["first"]["component"], pairs[0]["second"]["component"]}


def test_holes_that_do_not_meet_in_depth_are_not_a_pair(tmp_path):
    base = make_part_file(tmp_path / "base.shcad", box=(0, 0, 40, 30), thickness=10, holes=[(10, 10, 3)], name="base")
    cover = make_part_file(tmp_path / "cover.shcad", box=(0, 0, 40, 30), thickness=5, holes=[(10.5, 10, 3)], name="cover")
    document, session = new_session()
    insert(session, base)
    insert(session, cover, position=[0, 0, 40])
    assert session.execute("hole_alignment_check", {}).data["count"] == 0


# -- face references to other components + undo ---------------------------------------------------------------


@pytest.fixture()
def face_rig(tmp_path):
    a = make_part_file(tmp_path / "a.shcad", box=(0, 0, 40, 30), thickness=10, name="a")
    b = make_part_file(tmp_path / "b.shcad", box=(0, 0, 20, 20), thickness=5, name="b")
    document, session = new_session()
    ca = insert(session, a)
    cb = insert(session, b, position=[100, 0, 0])
    top_b = find_face(shape_of(b), "plane", normal=(0, 0, 1))
    return document, session, ca, cb, a, b, top_b


def part_of(path: Path):
    return load_document(path).parts[0]


def test_sketch_on_the_face_of_another_component(face_rig):
    document, session, ca, cb, a, b, top_b = face_rig
    before = len(part_of(a).features)
    result = session.execute("ext_ref_add_face", {"owner": ca, "source_component": cb, "face": top_b, "as": "sketch"})
    assert result.ok, result.message
    part = part_of(a)
    assert len(part.features) == before + 1
    feature = next(f for f in part.features if f.id == result.data["feature_id"])
    ref = feature.params["face_ref"]
    assert ref["kind"] == "asm_face" and ref["component"] == cb
    # B's top face centre (10, 10, 5) seen from A (B sits 100 mm along X): the sketch plane is there, normal up
    plane = part.resolved[feature.id]["plane"]
    assert plane["origin"] == pytest.approx([110.0, 10.0, 5.0], abs=1e-6)
    assert all(s.state == "ok" for s in part.statuses.values())
    listed = session.execute("ext_ref_list", {}).data["references"]
    assert [(r["local"], r["state"], r["entity_id"]) for r in listed] == [("face", "ok", "face_ref")]


def test_the_face_reference_follows_the_component_and_undo_brings_the_file_back(face_rig):
    document, session, ca, cb, a, b, top_b = face_rig
    added = session.execute("ext_ref_add_face", {"owner": ca, "source_component": cb, "face": top_b, "as": "sketch"})
    assert added.ok
    fid = added.data["feature_id"]
    original = a.read_bytes()
    assert session.execute("component_move", {"component_id": cb, "position": [130, 20, 0]}).ok
    assert session.execute("ext_ref_list", {}).data["references"][0]["state"] == "out_of_date"
    updated = session.execute("ext_ref_update", {})
    assert updated.ok and updated.data["updated"] == 1
    moved = a.read_bytes()
    assert moved != original
    plane = part_of(a).resolved[fid]["plane"]
    assert plane["origin"] == pytest.approx([140.0, 30.0, 5.0], abs=1e-6)
    # undo the update: the part file is what it was, and so is the reference
    assert session.undo()
    assert a.read_bytes() == original
    assert part_of(a).resolved[fid]["plane"]["origin"] == pytest.approx([110.0, 10.0, 5.0], abs=1e-6)
    assert session.execute("ext_ref_list", {}).data["references"][0]["state"] == "out_of_date"
    assert session.redo()
    assert a.read_bytes() == moved
    # undo all the way: the sketch on the face is gone from the file again
    while session.can_undo:
        session.undo()
    assert fid not in [f.id for f in part_of(a).features]


def test_edge_reference_commands_are_undoable_too(face_rig):
    document, session, ca, cb, a, b, top_b = face_rig
    shape_b = shape_of(b)
    from shincad.kernel.topology import list_edges

    top_edge = next(e.index for e in list_edges(shape_b) if e.curve_type == "line" and abs(e.center[2] - 5) < 1e-6 and abs(e.center[1]) < 1e-6)
    sketch_id = next(f.id for f in part_of(a).features if f.type == "sketch")
    original = a.read_bytes()
    result = session.execute("ext_ref_add", {"owner": ca, "sketch": sketch_id, "source_component": cb, "local": "edge", "index": top_edge})
    assert result.ok, result.message
    assert a.read_bytes() != original
    assert session.undo()
    assert a.read_bytes() == original
    assert session.redo()
    assert a.read_bytes() != original
    assert "externals" in part_of(a).features[0].params["sketch"]


def test_plane_offset_from_the_face_and_lock_and_break(face_rig):
    document, session, ca, cb, a, b, top_b = face_rig
    result = session.execute("ext_ref_add_face", {"owner": ca, "source_component": cb, "face": top_b, "as": "offset_plane", "offset": 3})
    assert result.ok, result.message
    fid = result.data["feature_id"]
    plane = part_of(a).resolved[fid]
    assert plane["origin"][2] == pytest.approx(8.0, abs=1e-6)  # 5 (B's top) + 3 along the outward normal
    # lock: the plane stays put when B moves
    assert session.execute("ext_ref_lock", {"owner": ca, "feature_id": fid, "entity_id": "base", "locked": True}).ok
    assert session.execute("component_move", {"component_id": cb, "position": [100, 0, 20]}).ok
    assert session.execute("ext_ref_list", {}).data["references"][0]["state"] == "locked"
    assert session.execute("ext_ref_update", {}).data["updated"] == 0
    assert session.execute("ext_ref_lock", {"owner": ca, "feature_id": fid, "entity_id": "base", "locked": False}).ok
    assert session.execute("ext_ref_update", {}).data["updated"] == 1
    assert part_of(a).resolved[fid]["origin"][2] == pytest.approx(28.0, abs=1e-6)
    # break: nothing drives it any more
    assert session.execute("ext_ref_break", {"owner": ca, "feature_id": fid, "entity_id": "base"}).ok
    assert session.execute("component_move", {"component_id": cb, "position": [100, 0, 0]}).ok
    assert session.execute("ext_ref_update", {}).data["updated"] == 0
    assert part_of(a).resolved[fid]["origin"][2] == pytest.approx(28.0, abs=1e-6)


def test_a_curved_face_is_refused(face_rig, tmp_path):
    document, session, ca, cb, a, b, top_b = face_rig
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 3, 20)], name="pin")
    cp = insert(session, pin, position=[200, 0, 0])
    cyl = find_face(shape_of(pin), "cylinder")
    result = session.execute("ext_ref_add_face", {"owner": ca, "source_component": cp, "face": cyl})
    assert not result.ok and "平面" in result.message


# -- SpeedPak ---------------------------------------------------------------------------------------------------


@pytest.fixture()
def stack(tmp_path):
    """A subassembly of two stacked plates (the touching faces are hidden) used in a parent with a block."""
    low = make_part_file(tmp_path / "low.shcad", box=(0, 0, 40, 30), thickness=10, name="low")
    high = make_part_file(tmp_path / "high.shcad", box=(0, 0, 40, 30), thickness=10, name="high")
    document, session = new_session()
    insert(session, low)
    insert(session, high, position=[0, 0, 10])
    sub_path = tmp_path / "stack.shasm"
    save_assembly(document, sub_path)
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 20, 20), thickness=5, name="block")
    parent_document, parent = new_session()
    cs = insert(parent, sub_path)
    cb = insert(parent, block, position=[100, 0, 0])
    return parent_document, parent, cs, cb, sub_path, block, tmp_path


def test_speedpak_keeps_the_outer_faces_only(stack):
    document, session, cs, cb, sub_path, block, folder = stack
    info = session.execute("speedpak_info", {"component_id": cs}).data
    assert not info["built"] and not info["using"]
    result = session.execute("speedpak_build", {"component_id": cs})
    assert result.ok, result.message
    assert result.data["total"] == 12 and result.data["kept"] == 10  # the two touching faces are hidden
    assert get_assembly(document).component(cs).config == SPEEDPAK
    shell, error = library.load(sub_path, SPEEDPAK)
    assert shell is not None, error
    assert len(shell.Faces()) == 10 and not shell.Solids()
    full, _ = library.load(sub_path)
    assert len(full.Faces()) == 12 and full.Volume() == pytest.approx(2 * 40 * 30 * 10)
    assert nested.load_sub(str(sub_path)).speedpak["mode"] == "outer"
    assert session.execute("speedpak_info", {"component_id": cs}).data["kept"] == 10


def test_speedpak_mates_use_the_kept_faces_and_refuse_the_hidden_ones(stack):
    document, session, cs, cb, sub_path, block, folder = stack
    assert session.execute("speedpak_build", {"component_id": cs}).ok
    assembly = get_assembly(document)
    shell, _ = library.load(sub_path, SPEEDPAK)
    # the face a user clicks on the shell with the highest centre: the top of the upper plate
    from shincad.kernel.topology import list_faces

    shell_top = max((f for f in list_faces(shell) if f.surface_type == "plane" and f.normal and f.normal[2] > 0.9), key=lambda f: f.center[2])
    owner, index = nested.locate(assembly, cs, "face", shell_top.index)
    assert owner == f"{cs}/comp2"
    full_top = find_face(shape_of(stack[4]) if False else library.load(nested.component_record(assembly, owner).part_path)[0], "plane", normal=(0, 0, 1))
    assert index == full_top
    under_block = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    ok = session.execute("mate_add", {"type": "coincident", "refs": [face(cb, under_block), face(owner, index)]})
    assert ok.ok, ok.message
    assert position_of(document, cb)[2] == pytest.approx(20.0, abs=1e-5)  # on top of the stack (2 x 10)
    # the lower plate's top face is inside the stack: not kept, so a mate to it is refused
    low_part = nested.component_record(assembly, f"{cs}/comp1")
    hidden = find_face(library.load(low_part.part_path)[0], "plane", normal=(0, 0, 1))
    refused = session.execute("mate_add", {"type": "coincident", "refs": [face(cb, under_block), face(f"{cs}/comp1", hidden)]})
    assert not refused.ok and "SpeedPak" in refused.message


def test_switching_to_the_speedpak_checks_the_existing_mates(stack):
    document, session, cs, cb, sub_path, block, folder = stack
    assembly = get_assembly(document)
    low_part = nested.component_record(assembly, f"{cs}/comp1")
    hidden = find_face(library.load(low_part.part_path)[0], "plane", normal=(0, 0, 1))
    under_block = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    assert session.execute("mate_add", {"type": "coincident", "refs": [face(cb, under_block), face(f"{cs}/comp1", hidden)]}).ok
    session.execute("speedpak_build", {"component_id": cs, "use": False})
    used = session.execute("speedpak_use", {"component_id": cs, "enabled": True})
    assert not used.ok and "沒有保留" in used.message
    assert get_assembly(document).component(cs).config == ""


def test_speedpak_build_is_undoable_and_mass_uses_the_real_parts(stack):
    document, session, cs, cb, sub_path, block, folder = stack
    original = sub_path.read_bytes()
    assert session.execute("speedpak_build", {"component_id": cs}).ok
    assert sub_path.read_bytes() != original
    mass = session.execute("assembly_mass_properties", {}) if "assembly_mass_properties" in session.registry.names() else None
    from shincad.assembly.massprops import assembly_mass_properties

    with_pak = assembly_mass_properties(get_assembly(document)).mass
    assert session.undo()
    assert sub_path.read_bytes() == original
    assert get_assembly(document).component(cs).config == ""
    assert assembly_mass_properties(get_assembly(document)).mass == pytest.approx(with_pak)
    assert session.redo()
    assert nested.load_sub(str(sub_path)).speedpak.get("faces")


def test_speedpak_by_picked_faces(stack):
    document, session, cs, cb, sub_path, block, folder = stack
    result = session.execute("speedpak_build", {
        "component_id": cs, "mode": "faces", "parts": [{"part": "comp2", "faces": [0, 1]}],
    })
    assert result.ok, result.message
    assert result.data["kept"] == 2
    shell, _ = library.load(sub_path, SPEEDPAK)
    assert len(shell.Faces()) == 2
    assert not session.execute("speedpak_build", {"component_id": cs, "mode": "faces", "parts": []}).ok
