"""Wave V: advanced and mechanical mates (寬度, 對稱, 路徑, 距離／角度範圍, 齒輪, 齒條與小齒輪, 螺旋)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import find_circle_edge, find_face, make_part_file, shape_of
from shincad.assembly import poses as P
from shincad.assembly.couplings import chain_curve, default_ratio
from shincad.assembly.drag import DragSession
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.model import MATE_LABELS, MATE_TYPES, Assembly, Mate, ref_count_range
from shincad.assembly.model import get_assembly
from shincad.assembly.motion import MotionStudy
from shincad.assembly.problem import build_problem, get_status
from shincad.assembly.solver import Body, Constraint, Entity, solve
from shincad.kernel.topology import list_edges
from wave_v_helpers import (
    add_mate,
    angle_z,
    edge,
    face,
    gear_rig,
    insert,
    line_edge,
    new_session,
    pose_of,
    position_of,
    rack_rig,
    wrap,
)


def run_motor(gears_or_rig, component, face_index, values):
    """Frames of a motor on ``component`` at the given driver values (degrees)."""
    session, document = gears_or_rig.session, gears_or_rig.document
    result = session.execute("motor_add", {"component_id": component, "axis": {"kind": "face", "index": face_index}})
    assert result.ok, result.message
    assembly = get_assembly(document)
    study = MotionStudy(assembly)
    study.drive_motor(assembly.motors[0])
    return [study.step_to(v) for v in values]


# ---------------------------------------------------------------------------
# model


def test_new_mate_types_are_listed_with_chinese_labels():
    for name in ("width", "symmetric", "path", "gear", "rack_pinion", "screw"):
        assert name in MATE_TYPES
        assert MATE_LABELS[name]
    assert MATE_LABELS["rack_pinion"] == "齒條與小齒輪"


def test_reference_counts_per_type():
    assert ref_count_range("width") == (4, 4)
    assert ref_count_range("symmetric") == (3, 3)
    assert ref_count_range("path")[0] == 2 and ref_count_range("path")[1] > 2
    assert ref_count_range("coincident") == (2, 2)


def test_mate_roundtrips_limits_and_coupling_data():
    mate = Mate.from_dict({
        "id": "m1", "type": "distance", "name": "d", "value": 10.0, "limit_min": 5, "limit_max": 25,
        "refs": [{"kind": "plane", "component": None, "name": "top"}, {"kind": "plane", "component": None, "name": "front"}],
    })
    assert mate.limited and (mate.limit_min, mate.limit_max) == (5.0, 25.0)
    again = Mate.from_dict(mate.to_dict())
    assert (again.limit_min, again.limit_max) == (5.0, 25.0)
    plain = Mate.from_dict({**mate.to_dict(), "limit_min": None, "limit_max": None})
    assert "limit_min" not in plain.to_dict()


def test_wrong_reference_count_is_a_chinese_error(tmp_path):
    rig = gear_rig(tmp_path)
    result = rig.session.execute("mate_add", {"type": "width", "refs": [face(rig.a, rig.face_a), face(rig.b, rig.face_b)]})
    assert not result.ok and "寬度" in result.message and "4" in result.message


# ---------------------------------------------------------------------------
# gear


def test_gear_default_ratio_comes_from_the_radii(tmp_path):
    rig = gear_rig(tmp_path, 20.0, 10.0)
    result = rig.mate()
    mate = get_assembly(rig.document).mate(result.data["mate_id"])
    assert mate.value == pytest.approx(2.0)
    assert mate.data is not None and {"axes", "sign", "phase"} <= set(mate.data)
    info = rig.session.execute("assembly_info", {}).data
    assert info["total_degrees_of_freedom"] == 1  # two gears, one rotation each, one coupling


def test_motor_on_one_gear_turns_the_other_through_several_turns(tmp_path):
    rig = gear_rig(tmp_path, 20.0, 10.0)
    rig.mate()
    frames = run_motor(rig, rig.a, rig.face_a, [0, 30, 90, 170, 200, 360, 400, 720, -45])
    for frame in frames:
        a, b = angle_z(frame.poses[rig.a]), angle_z(frame.poses[rig.b])
        assert wrap(b + 2.0 * a) == pytest.approx(0.0, abs=1e-4)  # opposite sense, twice as fast
    assert frames[1].value == 30


def test_gear_with_a_fractional_ratio_stays_continuous(tmp_path):
    rig = gear_rig(tmp_path, 20.0, 14.0)  # ratio 10 : 7
    result = rig.mate()
    assert get_assembly(rig.document).mate(result.data["mate_id"]).value == pytest.approx(10.0 / 7.0)
    values = list(range(0, 1081, 15))
    frames = run_motor(rig, rig.a, rig.face_a, values)
    previous = None
    for frame in frames:
        b = angle_z(frame.poses[rig.b])
        # the motor axis points down, so the first gear turns by -value about +Z and the second by +10/7 of that
        assert wrap(b - (10.0 / 7.0) * frame.value) == pytest.approx(0.0, abs=1e-3)
        if previous is not None:
            assert abs(wrap(b - previous)) < 30.0  # no half-turn jumps to the other branch
        previous = b


def test_flip_makes_the_gears_turn_the_same_way(tmp_path):
    rig = gear_rig(tmp_path)
    rig.mate(flip=True)
    frames = run_motor(rig, rig.a, rig.face_a, [0, 40, 80])
    for frame in frames:
        assert wrap(angle_z(frame.poses[rig.b]) - 2.0 * angle_z(frame.poses[rig.a])) == pytest.approx(0.0, abs=1e-4)


def test_explicit_ratio_overrides_the_radii(tmp_path):
    rig = gear_rig(tmp_path)
    rig.mate(value=3.0)
    frame = run_motor(rig, rig.a, rig.face_a, [0, 20])[1]
    assert wrap(angle_z(frame.poses[rig.b]) + 3.0 * angle_z(frame.poses[rig.a])) == pytest.approx(0.0, abs=1e-4)


def test_moving_a_gear_with_the_move_command_turns_the_other(tmp_path):
    rig = gear_rig(tmp_path)
    rig.mate()
    result = rig.session.execute("component_move", {"component_id": rig.a, "rotation": [0, 0, 40]})
    assert result.ok, result.message
    a, b = angle_z(pose_of(rig.document, rig.a)), angle_z(pose_of(rig.document, rig.b))
    assert a == pytest.approx(40.0, abs=1e-3)
    assert b == pytest.approx(-80.0, abs=1e-3)
    assert get_status(rig.document).solved


def test_dragging_a_gear_turns_the_other(tmp_path):
    rig = gear_rig(tmp_path)
    rig.mate()
    drag = DragSession(get_assembly(rig.document), rig.a)
    poses = drag.rotate_by(np.array([0.0, 0.0, 0.5]))
    a, b = angle_z(poses[rig.a]), angle_z(poses[rig.b])
    assert a == pytest.approx(math.degrees(0.5), abs=1e-2)
    assert b == pytest.approx(-2.0 * a, abs=1e-2)


def test_editing_the_ratio_keeps_the_pose_and_uses_the_new_ratio(tmp_path):
    rig = gear_rig(tmp_path)
    result = rig.mate()
    mate_id = result.data["mate_id"]
    rig.session.execute("component_move", {"component_id": rig.a, "rotation": [0, 0, 30]})
    before = angle_z(pose_of(rig.document, rig.b))
    edit = rig.session.execute("mate_edit", {"mate_id": mate_id, "value": 3.0})
    assert edit.ok, edit.message
    assert angle_z(pose_of(rig.document, rig.b)) == pytest.approx(before, abs=1e-3)
    rig.session.execute("component_move", {"component_id": rig.a, "rotation": [0, 0, 40]})
    a, b = angle_z(pose_of(rig.document, rig.a)), angle_z(pose_of(rig.document, rig.b))
    assert wrap(b - (before - 3.0 * (a - 30.0))) == pytest.approx(0.0, abs=1e-3)


def test_gear_mate_survives_saving_and_reopening(tmp_path):
    rig = gear_rig(tmp_path)
    rig.mate()
    rig.session.execute("component_move", {"component_id": rig.a, "rotation": [0, 0, 55]})
    path = tmp_path / "gears.shasm"
    save_assembly(rig.document, path)
    reopened = load_assembly(path)
    assert get_status(reopened).solved
    a, b = angle_z(pose_of(reopened, rig.a)), angle_z(pose_of(reopened, rig.b))
    assert wrap(b + 2.0 * a) == pytest.approx(0.0, abs=1e-3)


def test_gear_needs_two_cylinders_and_two_components(tmp_path):
    rig = gear_rig(tmp_path)
    flat = rig.session.execute("mate_add", {"type": "gear", "refs": [
        face(rig.a, rig.face_a), {"kind": "plane", "name": "top", "component": rig.b}]})
    assert not flat.ok and "齒輪" in flat.message
    same = rig.session.execute("mate_add", {"type": "gear", "refs": [face(rig.a, rig.face_a), face(rig.a, rig.face_a)]})
    assert not same.ok


def test_default_ratio_helper():
    a = Entity("line", np.zeros(3), [0, 0, 1], 20.0)
    b = Entity("line", np.zeros(3), [0, 0, 1], 15.0)
    assert default_ratio(a, b) == pytest.approx(4.0 / 3.0)
    assert default_ratio(a, Entity("line", np.zeros(3), [0, 0, 1])) is None


# ---------------------------------------------------------------------------
# rack and pinion


def test_rack_and_pinion_travel_per_turn_defaults_to_the_pinion_circumference(tmp_path):
    rig = rack_rig(tmp_path, 10.0)
    result = rig.mate()
    mate = get_assembly(rig.document).mate(result.data["mate_id"])
    assert mate.value == pytest.approx(2.0 * math.pi * 10.0)
    assert rig.session.execute("assembly_info", {}).data["total_degrees_of_freedom"] == 1


def test_motor_on_the_pinion_slides_the_rack_in_the_rolling_direction(tmp_path):
    rig = rack_rig(tmp_path, 10.0)
    rig.mate()
    frames = run_motor(rig, rig.pinion, rig.face_pinion, [0, 30, 90, 180, 360, 720, -90])
    for frame in frames:
        turned = angle_z(frame.poses[rig.pinion])  # about +Z, the motor axis points down
        travel = frame.poses[rig.rack][0, 3]
        value = frame.value
        # the pinion sits above the rack: turning clockwise seen from above (negative about +Z) pushes it to -X
        assert travel == pytest.approx(-2.0 * math.pi * 10.0 * value / 360.0, abs=1e-3)
        assert wrap(turned + value) == pytest.approx(0.0, abs=1e-4)


def test_rack_flip_reverses_the_direction_and_explicit_pitch_is_used(tmp_path):
    rig = rack_rig(tmp_path, 10.0)
    rig.mate(value=40.0, flip=True)
    frame = run_motor(rig, rig.pinion, rig.face_pinion, [0, 90])[1]
    assert frame.poses[rig.rack][0, 3] == pytest.approx(40.0 * 90.0 / 360.0, abs=1e-3)


def test_dragging_the_rack_turns_the_pinion(tmp_path):
    rig = rack_rig(tmp_path, 10.0)
    rig.mate()
    result = rig.session.execute("component_move", {"component_id": rig.rack, "position": [-20, 0, 0]})
    assert result.ok, result.message
    travel = position_of(rig.document, rig.rack)[0]
    assert travel == pytest.approx(-20.0, abs=1e-3)
    turn = angle_z(pose_of(rig.document, rig.pinion))
    assert turn == pytest.approx(-math.degrees(20.0 / 10.0), abs=1e-2)  # 2 rad clockwise for 20 mm of rolling left


# ---------------------------------------------------------------------------
# screw


def test_screw_moves_the_nut_one_pitch_per_turn(tmp_path):
    post = make_part_file(tmp_path / "post.shcad", cylinders=[(0, 0, 5, 40)], name="立柱")
    rod = make_part_file(tmp_path / "rod.shcad", cylinders=[(0, 0, 5, 30)], name="螺桿")
    nut = make_part_file(tmp_path / "nut.shcad", cylinders=[(0, 0, 8, 6)], name="螺帽")
    document, session = new_session()
    cp = insert(session, post)
    cr = insert(session, rod, [0, 0, 0])
    cn = insert(session, nut, [0, 0, 10])
    fp, fr, fn = (find_face(shape_of(p), "cylinder", **({} if p is not post else {"radius": 5.0})) for p in (post, rod, nut))
    add_mate(session, {"type": "concentric", "refs": [face(cp, fp), face(cr, fr)]})
    add_mate(session, {"type": "concentric", "refs": [face(cp, fp), face(cn, fn)]})
    add_mate(session, {"type": "coincident", "alignment": "aligned", "refs": [
        {"kind": "plane", "name": "top"}, {"kind": "plane", "name": "top", "component": cr}]})
    missing = session.execute("mate_add", {"type": "screw", "refs": [face(cr, fr), face(cn, fn)]})
    assert not missing.ok and "螺距" in missing.message
    add_mate(session, {"type": "screw", "value": 2.0, "refs": [face(cr, fr), face(cn, fn)]})
    session.execute("motor_add", {"component_id": cr, "axis": {"kind": "face", "index": fr}})
    assembly = get_assembly(document)
    study = MotionStudy(assembly)
    study.drive_motor(assembly.motors[0])
    start = study.step_to(0).poses[cn][2, 3]
    for value, turns in ((90, 0.25), (360, 1.0), (720, 2.0), (-180, -0.5)):
        frame = study.step_to(value)
        # the motor turns about the rod's axis (pointing down), so a right-hand thread moves the nut down
        assert frame.poses[cn][2, 3] - start == pytest.approx(-2.0 * turns, abs=1e-3)


# ---------------------------------------------------------------------------
# width, symmetric, path


def test_width_mate_centres_the_tab_between_the_slot_faces(tmp_path):
    wall = make_part_file(tmp_path / "wall.shcad", box=(0, 0, 10, 30), thickness=10, name="擋板")
    tab = make_part_file(tmp_path / "tab.shcad", box=(0, 0, 12, 10), thickness=10, name="凸耳")
    document, session = new_session()
    w1 = insert(session, wall, fixed=True)
    w2 = insert(session, wall, [40, 0, 0], fixed=True)
    t = insert(session, tab, [18, 5, 0])
    sw, st = shape_of(wall), shape_of(tab)
    refs = [
        face(w1, find_face(sw, "plane", normal=(1, 0, 0))), face(w2, find_face(sw, "plane", normal=(-1, 0, 0))),
        face(t, find_face(st, "plane", normal=(-1, 0, 0))), face(t, find_face(st, "plane", normal=(1, 0, 0))),
    ]
    add_mate(session, {"type": "width", "refs": refs})
    assert position_of(document, t)[0] == pytest.approx(19.0, abs=1e-6)  # slot 10..40 -> centre 25, tab 12 wide
    moved = session.execute("component_move", {"component_id": t, "position": [0, 15, 0]})
    assert moved.ok, moved.message
    pos = position_of(document, t)
    assert pos[0] == pytest.approx(19.0, abs=1e-5) and pos[1] == pytest.approx(15.0, abs=1e-4)


def test_width_mate_rejects_faces_that_are_not_planes_or_all_on_one_part(tmp_path):
    rig = gear_rig(tmp_path)
    cylinders = [face(rig.a, rig.face_a), face(rig.b, rig.face_b), face(rig.a, rig.face_a), face(rig.b, rig.face_b)]
    result = rig.session.execute("mate_add", {"type": "width", "refs": cylinders})
    assert not result.ok and "平面" in result.message


def test_symmetric_mate_mirrors_a_part_about_the_assembly_plane(tmp_path):
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    a = insert(session, block, [10, 0, 0], fixed=True)
    b = insert(session, block, [-40, 0, 0])
    shape = shape_of(block)
    refs = [
        face(a, find_face(shape, "plane", normal=(-1, 0, 0))),
        face(b, find_face(shape, "plane", normal=(1, 0, 0))),
        {"kind": "plane", "name": "right"},
    ]
    add_mate(session, {"type": "symmetric", "refs": refs})
    assert position_of(document, b)[0] == pytest.approx(-30.0, abs=1e-5)
    session.execute("component_move", {"component_id": b, "position": [-5, 0, 0]})
    assert position_of(document, b)[0] == pytest.approx(-30.0, abs=1e-5)  # the mirror position is the only one


def test_symmetric_mate_on_points(tmp_path):
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    a = insert(session, block, [10, 0, 0], fixed=True)
    b = insert(session, block, [-50, 4, 3])
    refs = [
        {"kind": "vertex", "component": a, "index": 0}, {"kind": "vertex", "component": b, "index": 0},
        {"kind": "plane", "name": "right"},
    ]
    add_mate(session, {"type": "symmetric", "refs": refs})
    shape = shape_of(block)
    vertex = shape.Vertices()[0]
    local = np.array([vertex.X, vertex.Y, vertex.Z, 1.0])
    pa = (pose_of(document, a) @ local)[:3]
    pb = (pose_of(document, b) @ local)[:3]
    assert pb[0] == pytest.approx(-pa[0], abs=1e-6)


def test_symmetric_mate_needs_a_plane_as_the_third_reference(tmp_path):
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    a = insert(session, block, [10, 0, 0], fixed=True)
    b = insert(session, block, [-40, 0, 0])
    shape = shape_of(block)
    f = find_face(shape, "plane", normal=(1, 0, 0))
    result = session.execute("mate_add", {"type": "symmetric", "refs": [
        face(a, f), face(b, f), {"kind": "vertex", "component": a, "index": 0}]})
    assert not result.ok and "對稱" in result.message


def _path_parts(folder):
    disc = make_part_file(folder / "disc.shcad", cylinders=[(0, 0, 20, 5)], name="圓盤")
    pointer = make_part_file(folder / "ptr.shcad", box=(0, 0, 4, 4), thickness=4, name="指標")
    return disc, pointer


def vertex_world(document, component, shape, index=0):
    vertex = shape.Vertices()[index]
    return (pose_of(document, component) @ np.array([vertex.X, vertex.Y, vertex.Z, 1.0]))[:3]


def test_path_mate_keeps_a_vertex_on_a_circular_edge(tmp_path):
    disc, pointer = _path_parts(tmp_path)
    document, session = new_session()
    d = insert(session, disc, fixed=True)
    p = insert(session, pointer, [30, 3, 5])
    ring = find_circle_edge(shape_of(disc), near=(20, 0, 5), radius=20)
    add_mate(session, {"type": "path", "refs": [{"kind": "vertex", "component": p, "index": 0}, edge(d, ring)]})
    pointer_shape = shape_of(pointer)
    for target in ([0, 40, 5], [-30, -10, 5], [25, -25, 5]):
        moved = session.execute("component_move", {"component_id": p, "position": target})
        assert moved.ok, moved.message
        w = vertex_world(document, p, pointer_shape)
        assert math.hypot(w[0], w[1]) == pytest.approx(20.0, abs=0.01)
        assert w[2] == pytest.approx(5.0, abs=1e-4)


def test_path_mate_follows_a_chain_of_edges(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), thickness=5, name="板")
    pointer = make_part_file(tmp_path / "ptr.shcad", box=(0, 0, 4, 4), thickness=4, name="指標")
    document, session = new_session()
    d = insert(session, plate, fixed=True)
    p = insert(session, pointer, [20, 20, 5])
    shape = shape_of(plate)
    south = line_edge(shape, direction=(1, 0, 0), near=(30, 0, 5))
    east = line_edge(shape, direction=(0, 1, 0), near=(60, 20, 5))
    add_mate(session, {"type": "path", "refs": [
        {"kind": "vertex", "component": p, "index": 0}, edge(d, east), edge(d, south)]})  # given out of order
    pointer_shape = shape_of(pointer)
    for target in ([100, -30, 5], [90, 50, 5], [30, -20, 5]):
        assert session.execute("component_move", {"component_id": p, "position": target}).ok
        w = vertex_world(document, p, pointer_shape)
        on_south = abs(w[1]) < 1e-3 and -1e-3 <= w[0] <= 60 + 1e-3
        on_east = abs(w[0] - 60) < 1e-3 and -1e-3 <= w[1] <= 40 + 1e-3
        assert on_south or on_east


def test_chain_curve_joins_edges_end_to_end_in_any_order_and_direction():
    a = np.array([[0.0, 0, 0], [10, 0, 0]])
    b = np.array([[10.0, 10, 0], [10, 0, 0]])  # reversed
    c = np.array([[10.0, 10, 0], [0, 10, 0]])
    chain = chain_curve([b, c, a])
    ends = {tuple(chain[0]), tuple(chain[-1])}
    assert ends == {(0.0, 0.0, 0.0), (0.0, 10.0, 0.0)}
    assert len(chain) == 4


def test_path_mate_needs_a_point_and_edges_of_one_component(tmp_path):
    disc, pointer = _path_parts(tmp_path)
    document, session = new_session()
    d = insert(session, disc, fixed=True)
    p = insert(session, pointer, [30, 3, 5])
    bad = session.execute("mate_add", {"type": "path", "refs": [face(p, 0), edge(d, 0)]})
    assert not bad.ok and "路徑" in bad.message


# ---------------------------------------------------------------------------
# limit mates


def block_pair(tmp_path, distance=10.0, **limits):
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    wall = insert(session, block, fixed=True)
    slider = insert(session, block, [20 + distance, 0, 0])
    shape = shape_of(block)
    refs = [
        face(wall, find_face(shape, "plane", normal=(1, 0, 0))), face(slider, find_face(shape, "plane", normal=(-1, 0, 0))),
    ]
    add_mate(session, {"type": "distance", "value": distance, "refs": refs, **limits})
    return document, session, slider


def test_distance_range_lets_the_component_move_freely_inside_and_stops_it_outside(tmp_path):
    document, session, slider = block_pair(tmp_path, 10.0, min=5.0, max=25.0)
    mate = get_assembly(document).mates[0]
    assert (mate.limit_min, mate.limit_max) == (5.0, 25.0) and mate.value == 10.0
    inside = session.execute("component_move", {"component_id": slider, "position": [37, 0, 0]})
    assert inside.ok and inside.data["reached_target"]
    assert position_of(document, slider)[0] == pytest.approx(37.0, abs=1e-6)
    far = session.execute("component_move", {"component_id": slider, "position": [100, 0, 0]})
    assert far.ok and not far.data["reached_target"]
    assert position_of(document, slider)[0] == pytest.approx(45.0, abs=1e-4)  # wall face at 20 + max 25
    near = session.execute("component_move", {"component_id": slider, "position": [-100, 0, 0]})
    assert near.ok and position_of(document, slider)[0] == pytest.approx(25.0, abs=1e-4)  # 20 + min 5


def test_one_sided_range_and_editing_the_limits(tmp_path):
    document, session, slider = block_pair(tmp_path, 10.0, min=8.0)
    mate_id = get_assembly(document).mates[0].id
    session.execute("component_move", {"component_id": slider, "position": [200, 0, 0]})
    assert position_of(document, slider)[0] == pytest.approx(200.0, abs=1e-6)  # no maximum
    session.execute("component_move", {"component_id": slider, "position": [0, 0, 0]})
    assert position_of(document, slider)[0] == pytest.approx(28.0, abs=1e-4)
    session.execute("component_move", {"component_id": slider, "position": [200, 0, 0]})
    edit = session.execute("mate_edit", {"mate_id": mate_id, "min": 2.0, "max": 12.0})
    assert edit.ok, edit.message
    assert position_of(document, slider)[0] == pytest.approx(32.0, abs=1e-4)  # pushed in to the new maximum
    cleared = session.execute("mate_edit", {"mate_id": mate_id, "clear_limits": True, "value": 10.0})
    assert cleared.ok
    assert not get_assembly(document).mates[0].limited
    assert position_of(document, slider)[0] == pytest.approx(30.0, abs=1e-4)  # exact value again
    bad = session.execute("mate_edit", {"mate_id": mate_id, "min": 9.0, "max": 3.0})
    assert not bad.ok and "最小" in bad.message


def test_range_is_only_for_distance_and_angle(tmp_path):
    rig = gear_rig(tmp_path)
    result = rig.session.execute("mate_add", {"type": "gear", "min": 1.0, "refs": [
        face(rig.a, rig.face_a), face(rig.b, rig.face_b)]})
    assert not result.ok and "距離與角度" in result.message


def test_drag_session_respects_a_distance_range(tmp_path):
    document, session, slider = block_pair(tmp_path, 10.0, min=5.0, max=25.0)
    drag = DragSession(get_assembly(document), slider, np.array([40.0, 10.0, 5.0]))
    for x in (45.0, 60.0, 90.0, 140.0):
        poses = drag.drag_to(np.array([x, 10.0, 5.0]))
    assert poses[slider][0, 3] == pytest.approx(45.0, abs=1e-3)
    back = drag.drag_to(np.array([38.0, 10.0, 5.0]))  # the grabbed point is 10 mm into the block
    assert back[slider][0, 3] == pytest.approx(28.0, abs=0.05)  # follows the mouse again once inside the range


def test_angle_range_clamps_the_hinge(tmp_path):
    z = np.array([0.0, 0.0, 1.0])
    x = np.array([1.0, 0.0, 0.0])

    def plane(normal):
        return Entity("plane", np.zeros(3), np.array(normal, float))

    def hinge(start_deg):
        base = Body("base", np.eye(4), fixed=True)
        flap = Body("flap", P.rotation_about([1, 0, 0], math.radians(start_deg)))
        constraints = [
            Constraint("pt", "coincident", 0, 1, Entity("point", np.zeros(3)), Entity("point", np.zeros(3))),
            Constraint("ax", "parallel", 0, 1, Entity("line", np.zeros(3), x), Entity("line", np.zeros(3), x)),
            Constraint("a", "angle", 0, 1, plane(z), plane(z), value=30.0, ref_dir=x, limits=(10.0, 50.0)),
        ]
        return [base, flap], constraints

    def measured(body):
        n = body.pose[:3, :3] @ z
        return math.degrees(math.atan2(float(x @ np.cross(z, n)), float(z @ n)))

    for start, expected in ((30.0, 30.0), (80.0, 50.0), (-20.0, 10.0), (12.0, 12.0)):
        bodies, constraints = hinge(start)
        result = solve(bodies, constraints)
        assert result.converged
        bodies[1].pose = result.poses[1]
        assert measured(bodies[1]) == pytest.approx(expected, abs=1e-4)


# ---------------------------------------------------------------------------
# assistant schema


def test_mate_add_schema_mentions_the_new_types():
    from shincad.core.commands import default_registry

    spec = default_registry().get("mate_add")
    schema = spec.get_schema()
    assert set(MATE_TYPES) == set(schema["properties"]["type"]["enum"])
    for key in ("min", "max"):
        assert key in schema["properties"]
    for word in ("寬度", "對稱", "路徑", "齒輪", "齒條", "螺旋"):
        assert word in spec.description
