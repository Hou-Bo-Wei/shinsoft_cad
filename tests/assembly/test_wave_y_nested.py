"""Wave Y: nested component ids, mates to parts inside subassemblies, flexible subassemblies, 3D curves, angle reference."""

from __future__ import annotations

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.model import Assembly, Curve, MateRef, get_assembly
from shincad.assembly.problem import build_problem, component_shapes, get_status
from shincad.kernel.topology import list_edges
from test_wave_v_sub_bom import make_pair_assembly
from wave_v_helpers import add_mate, face, insert, new_session, pose_of, position_of


@pytest.fixture
def rig(tmp_path):
    """A fixed plate and a pair subassembly (left block fixed inside it, right block 10 mm to its right)."""
    pair, block = make_pair_assembly(tmp_path)
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 200, 100), thickness=5, name="底板")
    document, session = new_session()
    plate_id = insert(session, plate, fixed=True)
    sub_id = insert(session, pair, [0, 0, 50])
    left, right = (n.id for n in nested.walk(sub_id, str(pair)))
    return {
        "document": document, "session": session, "plate": plate_id, "sub": sub_id, "left": left, "right": right,
        "block": block, "plate_path": plate, "pair": pair, "tmp": tmp_path,
        "bottom": find_face(shape_of(block), "plane", normal=(0, 0, -1)),
        "top": find_face(shape_of(plate), "plane", normal=(0, 0, 1)),
    }


def test_nested_ids_resolve_and_synthetic_records_have_the_part(rig):
    assembly = get_assembly(rig["document"])
    assert rig["left"] == f"{rig['sub']}/comp1"
    record = nested.component_record(assembly, rig["right"])
    assert record.name == "右塊" and record.part_path.endswith("block.shcad")
    with pytest.raises(KeyError):
        nested.component_record(assembly, f"{rig['sub']}/comp99")
    with pytest.raises(KeyError):
        nested.component_record(assembly, "comp77/comp1")
    assert nested.top_id(rig["right"]) == rig["sub"] and nested.is_nested(rig["right"])


def test_mate_to_a_part_inside_a_rigid_subassembly(rig):
    """Right block's underside onto the plate: the whole rigid subassembly follows (its left block is 30 mm away)."""
    result = rig["session"].execute(
        "mate_add",
        {"type": "coincident", "refs": [face(rig["right"], rig["bottom"]), face(rig["plate"], rig["top"])]},
    )
    assert result.ok, result.message
    document = rig["document"]
    assert get_status(document).solved
    assert position_of(document, rig["sub"])[2] == pytest.approx(5.0, abs=1e-6)  # blocks are 10 thick, z from 0
    mate = get_assembly(document).mates[0]
    assert mate.refs[0].component == rig["right"]  # the persistent reference names the nested part


def test_nested_mate_geometry_uses_the_part_pose_inside_the_subassembly(rig):
    """A distance mate from the LEFT block's right face to the plate's side: the left block is at x 0..20 inside."""
    shape = shape_of(rig["block"])
    plate_shape = shape_of(rig["plate_path"])
    left_plus_x = find_face(shape, "plane", normal=(1, 0, 0))
    plate_minus_x = find_face(plate_shape, "plane", normal=(-1, 0, 0))
    r = rig["session"].execute(
        "mate_add",
        {"type": "distance", "value": 5, "refs": [face(rig["left"], left_plus_x), face(rig["plate"], plate_minus_x)]},
    )
    assert r.ok, r.message
    # the left block's +X face (x = 20 inside the subassembly) faces the plate's x=0 face from 5 mm away
    # -> the subassembly origin is at x = -5 - 20 = -25
    assert position_of(rig["document"], rig["sub"])[0] == pytest.approx(-25.0, abs=1e-6)


def test_nested_refs_of_two_parts_in_one_rigid_subassembly_are_refused(rig):
    shape = shape_of(rig["block"])
    plus = find_face(shape, "plane", normal=(1, 0, 0))
    minus = find_face(shape, "plane", normal=(-1, 0, 0))
    r = rig["session"].execute(
        "mate_add", {"type": "coincident", "refs": [face(rig["left"], plus), face(rig["right"], minus)]}
    )
    assert not r.ok and "同一個零組件" in r.message


def test_deleting_the_subassembly_removes_mates_to_its_parts(rig):
    rig["session"].execute(
        "mate_add", {"type": "coincident", "refs": [face(rig["right"], rig["bottom"]), face(rig["plate"], rig["top"])]}
    )
    result = rig["session"].execute("component_delete", {"component_id": rig["sub"]})
    assert result.ok and len(result.data["removed_mates"]) == 1
    assert get_assembly(rig["document"]).mates == []


def test_flexible_subassembly_expands_into_parts(rig):
    r = rig["session"].execute("component_flexible", {"component_id": rig["sub"], "flexible": True})
    assert r.ok, r.message
    assert r.data["parts"] == [rig["left"], rig["right"]]
    assembly = get_assembly(rig["document"])
    assert assembly.component(rig["sub"]).flexible
    shapes, _ = component_shapes(assembly)
    assert shapes[rig["sub"]] is None  # the frame has no geometry of its own
    assert shapes[rig["left"]] is not None and shapes[rig["right"]] is not None
    problem = build_problem(assembly)
    assert {rig["sub"], rig["left"], rig["right"]} <= set(problem.index)
    # the subassembly's own distance mate is part of the parent's problem
    assert any(c.id == f"{rig['sub']}/mate1" for c in problem.constraints)
    # the left block is held to the frame (it is fixed in the subassembly file)
    assert any("#lock:" in c.id for c in problem.constraints)


def test_flexible_part_can_move_while_the_subassembly_mate_holds(rig):
    session, document = rig["session"], rig["document"]
    session.execute("component_flexible", {"component_id": rig["sub"], "flexible": True})
    r = session.execute("component_move", {"component_id": rig["right"], "position": [30, 40, 50]})
    assert r.ok, r.message
    assert r.data["reached_target"]
    assembly = get_assembly(document)
    poses = nested.stored_poses(assembly)
    # the distance mate keeps the 10 mm gap in x; y is free so the right block went 40 mm in y
    assert poses[rig["right"]][1, 3] == pytest.approx(40.0, abs=1e-5)
    assert poses[rig["right"]][0, 3] == pytest.approx(30.0, abs=1e-5)
    assert poses[rig["left"]][1, 3] == pytest.approx(0.0, abs=1e-5)  # the grounded part stayed
    # pushing it along x drags the (free) subassembly along: the subassembly's own distance mate still holds
    r = session.execute("component_move", {"component_id": rig["right"], "position": [80, 40, 50]})
    assert r.ok
    poses = nested.stored_poses(get_assembly(document))
    along_x = poses[rig["left"]][:3, :3].T @ (poses[rig["right"]][:3, 3] - poses[rig["left"]][:3, 3])
    assert along_x[0] == pytest.approx(30.0, abs=1e-5)


def test_rigid_subassembly_part_cannot_be_moved_alone(rig):
    r = rig["session"].execute("component_move", {"component_id": rig["right"], "position": [30, 40, 50]})
    assert not r.ok and "彈性" in r.message


def test_flexible_flag_is_per_instance_and_survives_save_and_load(rig):
    session, document = rig["session"], rig["document"]
    second = insert(session, rig["pair"], [0, 150, 0])
    session.execute("component_flexible", {"component_id": rig["sub"], "flexible": True})
    session.execute("component_move", {"component_id": rig["right"], "position": [30, 40, 50]})
    assembly = get_assembly(document)
    assert assembly.component(rig["sub"]).flexible and not assembly.component(second).flexible
    target = rig["tmp"] / "flex.shasm"
    save_assembly(document, target)
    loaded = get_assembly(load_assembly(target))
    assert loaded.component(rig["sub"]).flexible and not loaded.component(second).flexible
    assert loaded.component(rig["sub"]).sub_poses[nested.SEP.join(rig["right"].split(nested.SEP)[1:])][1][3] == pytest.approx(40.0)
    poses = nested.stored_poses(loaded)
    assert poses[rig["right"]][1, 3] == pytest.approx(40.0, abs=1e-5)
    # back to rigid: the stored part poses are dropped
    session.execute("component_flexible", {"component_id": rig["sub"], "flexible": False})
    assert get_assembly(document).component(rig["sub"]).sub_poses == {}


def test_flexible_subassembly_moves_with_a_mate_to_the_plate(rig):
    """A mate of the flexible subassembly's left block to the plate pulls the frame; the right block follows by its mate."""
    session, document = rig["session"], rig["document"]
    session.execute("component_flexible", {"component_id": rig["sub"], "flexible": True})
    left_bottom = rig["bottom"]
    r = session.execute(
        "mate_add",
        {"type": "coincident", "refs": [face(rig["left"], left_bottom), face(rig["plate"], rig["top"])]},
    )
    assert r.ok, r.message
    poses = nested.stored_poses(get_assembly(document))
    assert poses[rig["left"]][2, 3] == pytest.approx(5.0, abs=1e-6)
    # the right block follows through the subassembly's own mate (gap 10 along the left block's x axis)
    along_x = poses[rig["left"]][:3, :3].T @ (poses[rig["right"]][:3, 3] - poses[rig["left"]][:3, 3])
    assert along_x[0] == pytest.approx(30.0, abs=1e-5)


def test_flexible_face_of_the_frame_is_refused(rig):
    rig["session"].execute("component_flexible", {"component_id": rig["sub"], "flexible": True})
    r = rig["session"].execute(
        "mate_add", {"type": "coincident", "refs": [face(rig["sub"], 0), face(rig["plate"], rig["top"])]}
    )
    assert not r.ok and "彈性" in r.message


def test_component_flexible_rejects_a_part(rig):
    r = rig["session"].execute("component_flexible", {"component_id": rig["plate"], "flexible": True})
    assert not r.ok and "不是子組合件" in r.message


def test_component_flexible_is_one_undo_step(rig):
    session, document = rig["session"], rig["document"]
    session.execute("component_flexible", {"component_id": rig["sub"], "flexible": True})
    assert session.undo()
    assert not get_assembly(document).component(rig["sub"]).flexible


# -- assembly 3D curves + path mate ------------------------------------------------------------------------------


def _edge_point(tmp_path):
    from assembly_helpers import make_part_file

    return make_part_file(tmp_path / "pin.shcad", box=(0, 0, 4, 4), thickness=4, name="銷")


def test_curve_commands_and_model_round_trip(rig):
    session, document = rig["session"], rig["document"]
    r = session.execute("assembly_curve_add", {"points": [[0, 0, 0], [100, 0, 0], [100, 50, 0]], "name": "路徑A"})
    assert r.ok, r.message
    curve_id = r.data["curve_id"]
    assembly = Assembly.from_dict(get_assembly(document).to_dict())
    assert assembly.curve(curve_id).name == "路徑A" and len(assembly.curve(curve_id).points) == 3
    assert not session.execute("assembly_curve_add", {"points": [[0, 0, 0]]}).ok
    assert MateRef.from_dict({"kind": "curve", "component": None, "name": curve_id}).kind == "curve"
    with pytest.raises(ValueError):
        MateRef.from_dict({"kind": "curve", "component": "comp1", "name": curve_id})
    assert session.execute("assembly_curve_delete", {"curve_id": curve_id}).ok
    assert get_assembly(document).curves == []


def test_path_mate_follows_an_assembly_curve(rig):
    session, document = rig["session"], rig["document"]
    curve = session.execute("assembly_curve_add", {"points": [[100, 20, 60], [100, 80, 60]]}).data["curve_id"]
    pin = insert(session, _edge_point(rig["tmp"]), [0, 0, 100], name="銷")
    vertices = shape_of(_edge_point(rig["tmp"])).Vertices()
    assert vertices
    r = session.execute(
        "mate_add",
        {"type": "path", "refs": [{"kind": "origin", "component": pin}, {"kind": "curve", "name": curve}]},
    )
    assert r.ok, r.message
    where = position_of(document, pin)
    # the pin's origin now lies on the segment x = 100, z = 60, 20 <= y <= 80
    assert where[0] == pytest.approx(100.0, abs=1e-4) and where[2] == pytest.approx(60.0, abs=1e-4)
    assert 20.0 - 1e-4 <= where[1] <= 80.0 + 1e-4
    # deleting the curve deletes the mate with it
    assert session.execute("assembly_curve_delete", {"curve_id": curve}).ok
    assert get_assembly(document).mates == []


def test_curve_from_edges_uses_the_current_position_of_the_edges(rig):
    session, document = rig["session"], rig["document"]
    plate = shape_of(rig["plate_path"])
    edge = next(
        e.index for e in list_edges(plate)
        if e.curve_type == "line" and abs(e.direction[0]) > 0.99 and abs(e.center[1]) < 1e-6 and abs(e.center[2]) < 1e-6
    )
    r = session.execute("assembly_curve_from_edges", {"edges": [{"component": rig["plate"], "index": edge}], "name": "邊曲線"})
    assert r.ok, r.message
    curve = get_assembly(document).curve(r.data["curve_id"])
    xs = sorted(p[0] for p in curve.points)
    assert xs[0] == pytest.approx(0.0, abs=1e-6) and xs[-1] == pytest.approx(200.0, abs=1e-6)


def test_path_mate_with_an_edge_of_a_part_inside_a_rigid_subassembly(rig):
    """A point rides on an edge of a part inside the rigid subassembly (the edge moved by the part's pose)."""
    session, document = rig["session"], rig["document"]
    shape = shape_of(rig["block"])
    # an X-direction edge of the block along the bottom front (y = 0, z = 0)
    edge = next(
        e.index for e in list_edges(shape)
        if e.curve_type == "line" and abs(e.direction[0]) > 0.99 and abs(e.center[1]) < 1e-6 and abs(e.center[2]) < 1e-6
    )
    assert session.execute("component_fix", {"component_id": rig["sub"]}).ok  # only the pin moves
    pin = insert(session, _edge_point(rig["tmp"]), [10, 0, 100], name="銷")
    r = session.execute(
        "mate_add",
        {"type": "path", "refs": [{"kind": "origin", "component": pin}, {"kind": "edge", "component": rig["right"], "index": edge}]},
    )
    assert r.ok, r.message
    where = position_of(document, pin)
    # the right block sits at x 30..50 inside the subassembly (sub origin x = 0): the pin is on y=0, z=sub z (0 -> 50 + 0)
    assert 30.0 - 1e-4 <= where[0] <= 50.0 + 1e-4
    assert where[1] == pytest.approx(0.0, abs=1e-4)


# -- the angle mate's reference direction ----------------------------------------------------------------------


def test_reverse_ref_turns_the_angle_to_the_other_side(rig):
    session, document = rig["session"], rig["document"]
    plate_shape = shape_of(rig["plate_path"])
    block_shape = shape_of(rig["block"])
    block = insert(session, rig["block"], [0, 0, 100], name="方塊")
    top = find_face(plate_shape, "plane", normal=(0, 0, 1))
    plus_x = find_face(block_shape, "plane", normal=(1, 0, 0))
    r = session.execute("mate_add", {"type": "angle", "value": 30, "refs": [face(rig["plate"], top), face(block, plus_x)]})
    assert r.ok, r.message
    mate = get_assembly(document).mates[0]
    before = np.array(mate.ref_dir)
    pose_before = pose_of(document, block)
    r = session.execute("mate_edit", {"mate_id": mate.id, "reverse_ref": True})
    assert r.ok, r.message
    after = np.array(get_assembly(document).mates[0].ref_dir)
    assert np.allclose(after, -before, atol=1e-9)
    pose_after = pose_of(document, block)
    assert not np.allclose(pose_before, pose_after, atol=1e-6)  # the block went to the other side of the plate normal
    r = session.execute("mate_edit", {"mate_id": mate.id, "ref_dir": [1, 0, 0]})
    assert r.ok
    assert np.allclose(get_assembly(document).mates[0].ref_dir, [1, 0, 0])
    assert not session.execute("mate_edit", {"mate_id": mate.id, "ref_dir": [0, 0, 0]}).ok


def test_reverse_ref_is_only_for_angle_mates(rig):
    shape = shape_of(rig["block"])
    plate_shape = shape_of(rig["plate_path"])
    block = insert(rig["session"], rig["block"], [0, 0, 100], name="方塊")
    r = rig["session"].execute(
        "mate_add",
        {"type": "parallel", "refs": [face(block, find_face(shape, "plane", normal=(0, 0, 1))),
                                      face(rig["plate"], find_face(plate_shape, "plane", normal=(0, 0, 1)))]},
    )
    assert r.ok, r.message
    mate_id = get_assembly(rig["document"]).mates[0].id
    r = rig["session"].execute("mate_edit", {"mate_id": mate_id, "reverse_ref": True})
    assert not r.ok and "角度" in r.message
