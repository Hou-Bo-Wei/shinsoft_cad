"""Wave Q: signed angle mate and the wider tangent mate (solver level and through the commands)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file
from shincad.assembly import poses as P
from shincad.assembly.fileio import new_assembly_document
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, Mate, get_assembly
from shincad.assembly.motion import MotionStudy
from shincad.assembly.problem import build_problem, get_status
from shincad.assembly.solver import Body, Constraint, Entity, analyze, measure_angle, solve, tangent_error
from shincad.core.session import Session

Z = np.array([0.0, 0.0, 1.0])
X = np.array([1.0, 0.0, 0.0])


def plane(normal) -> Entity:
    return Entity("plane", np.zeros(3), np.array(normal, float))


def settle(bodies, mates):
    result = solve(bodies, mates)
    for body, pose in zip(bodies, result.poses):
        body.pose = pose
    return result


def hinge(value, *, ref=(1.0, 0.0, 0.0), flip=False, start_deg=20.0):
    """A flap hinged at the origin about X; the angle mate is signed about ``ref`` (world)."""
    base = Body("base", np.eye(4), fixed=True)
    flap = Body("flap", P.rotation_about([1, 0, 0], math.radians(start_deg)))
    mates = [
        Constraint("pt", "coincident", 0, 1, Entity("point", np.zeros(3)), Entity("point", np.zeros(3))),
        Constraint("ax", "parallel", 0, 1, Entity("line", np.zeros(3), X), Entity("line", np.zeros(3), X)),
        Constraint("a", "angle", 0, 1, plane(Z), plane(Z), value=value, flip=flip, ref_dir=np.array(ref)),
    ]
    return [base, flap], mates


def signed_about_x(body: Body) -> float:
    n = body.pose[:3, :3] @ Z
    return math.degrees(math.atan2(float(X @ np.cross(Z, n)), float(Z @ n)))


@pytest.mark.parametrize("value", [30.0, -30.0, 90.0, -90.0, 170.0, -170.0, 0.0, 180.0])
def test_signed_angle_gives_different_poses_for_plus_and_minus(value):
    bodies, mates = hinge(value)
    assert settle(bodies, mates).converged
    got = signed_about_x(bodies[1])
    if abs(value) == 180.0:
        assert abs(got) == pytest.approx(180.0, abs=1e-4)
    else:
        assert got == pytest.approx(value, abs=1e-4)


def test_plus_and_minus_are_mirror_images_not_the_same_pose():
    plus, mp = hinge(30.0)
    minus, mm = hinge(-30.0, start_deg=-20.0)
    settle(plus, mp)
    settle(minus, mm)
    assert plus[1].pose[2, 1] * minus[1].pose[2, 1] < 0  # normal tilts to opposite sides of the base


def test_sweeping_the_value_from_minus_90_to_plus_90_is_continuous():
    bodies, mates = hinge(-90.0, start_deg=-80.0)
    previous = None
    for value in np.linspace(-90.0, 90.0, 61):
        mates[2].value = float(value)
        result = settle(bodies, mates)
        assert result.converged, (value, result.residuals)
        angle = signed_about_x(bodies[1])
        assert angle == pytest.approx(value, abs=1e-4)
        if previous is not None:
            assert abs(angle - previous) < 6.0  # no jump through 0 (the unsigned mate mirrors back there)
        previous = angle


def test_flip_is_the_reverse_dimension():
    bodies, mates = hinge(30.0, flip=True, start_deg=-20.0)
    assert settle(bodies, mates).converged
    assert signed_about_x(bodies[1]) == pytest.approx(-30.0, abs=1e-4)
    assert measure_angle(mates[2], [b.pose for b in bodies]) == pytest.approx(30.0, abs=1e-4)


def test_angle_mate_without_reference_axis_is_the_old_unsigned_one():
    bodies, mates = hinge(-30.0, ref=(1, 0, 0))
    mates[2].ref_dir = None
    assert settle(bodies, mates).converged
    assert abs(signed_about_x(bodies[1])) == pytest.approx(30.0, abs=1e-4)


def test_signed_angle_keeps_one_degree_of_freedom_per_removed_dof():
    bodies, mates = hinge(25.0)
    settle(bodies, mates)
    assert analyze(bodies, mates).total == 0


# ---------------------------------------------------------------------------
# tangent


def cyl(point, direction, radius) -> Entity:
    return Entity("line", np.array(point, float), np.array(direction, float), radius)


def sphere(center, radius) -> Entity:
    return Entity("point", np.array(center, float), None, radius)


def test_cylinder_cylinder_external_tangent():
    base = Body("a", np.eye(4), fixed=True)
    other = Body("b", P.rotation_about([1, 0, 0], 0.1))
    other.pose[:3, 3] = [3.0, 1.0, 5.0]
    c = Constraint("t", "tangent", 0, 1, cyl([0, 0, 0], Z, 5.0), cyl([0, 0, 0], Z, 3.0))
    result = solve([base, other], [c])
    assert result.converged
    pose = result.poses[1]
    assert np.hypot(pose[0, 3], pose[1, 3]) == pytest.approx(8.0, abs=1e-6)
    assert np.linalg.norm(np.cross(Z, pose[:3, :3] @ Z)) < 1e-6  # axes parallel


def test_cylinder_cylinder_internal_tangent_with_flip():
    base = Body("a", np.eye(4), fixed=True)
    other = Body("b", np.eye(4))
    other.pose[:3, 3] = [1.0, 0.0, 0.0]
    c = Constraint("t", "tangent", 0, 1, cyl([0, 0, 0], Z, 8.0), cyl([0, 0, 0], Z, 3.0), flip=True)
    result = solve([base, other], [c])
    assert result.converged
    assert np.linalg.norm(result.poses[1][:2, 3]) == pytest.approx(5.0, abs=1e-6)


def test_sphere_plane_tangent_keeps_the_side_it_started_on():
    base = Body("a", np.eye(4), fixed=True)
    ball = Body("b", np.eye(4))
    ball.pose[:3, 3] = [4.0, 2.0, -9.0]
    c = Constraint("t", "tangent", 0, 1, plane(Z), sphere([0, 0, 0], 6.0), aligned=False)
    result = solve([base, ball], [c])
    assert result.converged
    assert result.poses[1][2, 3] == pytest.approx(-6.0, abs=1e-6)
    c.aligned = True
    result = solve([base, ball], [c])
    assert result.poses[1][2, 3] == pytest.approx(6.0, abs=1e-6)


def test_sphere_cylinder_and_sphere_sphere_tangent():
    base = Body("a", np.eye(4), fixed=True)
    ball = Body("b", np.eye(4))
    ball.pose[:3, 3] = [9.0, 0.0, 3.0]
    result = solve([base, ball], [Constraint("t", "tangent", 0, 1, cyl([0, 0, 0], Z, 5.0), sphere([0, 0, 0], 4.0))])
    assert result.converged and np.linalg.norm(result.poses[1][:2, 3]) == pytest.approx(9.0, abs=1e-6)
    result = solve([base, ball], [Constraint("t", "tangent", 0, 1, sphere([0, 0, 0], 5.0), sphere([0, 0, 0], 4.0))])
    assert result.converged and np.linalg.norm(result.poses[1][:3, 3]) == pytest.approx(9.0, abs=1e-6)


def test_tangent_errors_are_chinese_and_list_the_supported_pairs():
    assert "平面與平面" in tangent_error(plane(Z), plane(Z))
    assert "球面" in tangent_error(plane(Z), Entity("point", np.zeros(3)))
    assert "圓柱面或球面" in tangent_error(Entity("line", np.zeros(3), Z), cyl([0, 0, 0], Z, 1.0))
    assert tangent_error(plane(Z), cyl([0, 0, 0], Z, 1.0)) is None
    assert tangent_error(cyl([0, 0, 0], Z, 1.0), cyl([0, 0, 0], Z, 2.0)) is None


# ---------------------------------------------------------------------------
# through the commands and the file format


@pytest.fixture
def session():
    return Session(new_assembly_document())


def ok(result):
    assert result.ok, result.message
    return result.data


def shape_of(path):
    shape, error = library.load(path)
    assert shape is not None, error
    return shape


def test_cylinder_cylinder_tangent_command(session, tmp_path):
    pin_path = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    a = ok(session.execute("component_insert", {"path": str(pin_path)}))["component_id"]
    b = ok(session.execute("component_insert", {"path": str(pin_path), "position": [4, 3, 2]}))["component_id"]
    ok(session.execute("component_fix", {"component_id": a}))
    face = find_face(shape_of(pin_path), "cylinder")
    ok(session.execute("mate_add", {"type": "tangent", "refs": [
        {"kind": "face", "component": a, "index": face}, {"kind": "face", "component": b, "index": face}]}))
    assembly = get_assembly(session.document)
    pose = P.from_list(assembly.component(b).transform)
    assert np.hypot(pose[0, 3], pose[1, 3]) == pytest.approx(10.0, abs=1e-5)


def test_tangent_on_two_planes_fails_with_a_chinese_message(session, tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 40), name="板")
    a = ok(session.execute("component_insert", {"path": str(plate)}))["component_id"]
    b = ok(session.execute("component_insert", {"path": str(plate), "position": [0, 0, 30]}))["component_id"]
    face = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    result = session.execute("mate_add", {"type": "tangent", "refs": [
        {"kind": "face", "component": a, "index": face}, {"kind": "face", "component": b, "index": face}]})
    assert not result.ok
    assert "相切" in result.message and "平面" in result.message


def _two_plates(session, tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 40), name="板")
    a = ok(session.execute("component_insert", {"path": str(plate)}))["component_id"]
    b = ok(session.execute("component_insert", {"path": str(plate), "position": [0, 0, 30]}))["component_id"]
    ok(session.execute("component_fix", {"component_id": a}))
    return a, b, find_face(shape_of(plate), "plane", normal=(0, 0, 1)), find_face(shape_of(plate), "plane", normal=(1, 0, 0))


def test_angle_mate_command_is_signed_and_round_trips_through_the_file(session, tmp_path):
    a, b, top, side = _two_plates(session, tmp_path)
    # a hinge on the +X edge side: coincident edge axis is not needed, the angle between the top faces suffices
    ok(session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "origin", "component": a}, {"kind": "origin", "component": b}]}))
    data = ok(session.execute("mate_add", {"type": "angle", "value": 30, "refs": [
        {"kind": "face", "component": a, "index": top}, {"kind": "face", "component": b, "index": top}]}))
    mate_id = data["mate_id"]
    assembly = get_assembly(session.document)
    mate = assembly.mate(mate_id)
    assert mate.ref_dir is not None
    restored = Mate.from_dict(mate.to_dict())
    assert restored.ref_dir == pytest.approx(mate.ref_dir)
    poses = {c.id: P.from_list(c.transform) for c in assembly.components}
    tilt_plus = (poses[b][:3, :3] @ Z)
    ok(session.execute("mate_edit", {"mate_id": mate_id, "value": -30}))
    assembly = get_assembly(session.document)
    tilt_minus = P.from_list(assembly.component(b).transform)[:3, :3] @ Z
    assert math.degrees(math.acos(float(tilt_plus @ Z))) == pytest.approx(30.0, abs=1e-3)
    assert math.degrees(math.acos(float(tilt_minus @ Z))) == pytest.approx(30.0, abs=1e-3)
    assert float(tilt_plus @ tilt_minus) < math.cos(math.radians(59.0))  # different sides: 60 degrees apart


def test_legacy_angle_mate_without_ref_dir_still_loads_and_solves(session, tmp_path):
    a, b, top, side = _two_plates(session, tmp_path)
    ok(session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "origin", "component": a}, {"kind": "origin", "component": b}]}))
    mate_id = ok(session.execute("mate_add", {"type": "angle", "value": 40, "refs": [
        {"kind": "face", "component": a, "index": top}, {"kind": "face", "component": b, "index": top}]}))["mate_id"]
    data = session.document.assembly_data
    for m in data["mates"]:
        m.pop("ref_dir", None)
    assembly = Assembly.from_dict(data)
    assert assembly.mate(mate_id).ref_dir is None
    problem = build_problem(assembly)
    assert problem.constraint_of(mate_id).ref_dir is None
    assert solve(problem.bodies, problem.constraints).converged


def test_motion_study_can_sweep_a_signed_angle_mate_through_zero(session, tmp_path):
    a, b, top, side = _two_plates(session, tmp_path)
    ok(session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "origin", "component": a}, {"kind": "origin", "component": b}]}))
    mate_id = ok(session.execute("mate_add", {"type": "angle", "value": 30, "refs": [
        {"kind": "face", "component": a, "index": top}, {"kind": "face", "component": b, "index": top}]}))["mate_id"]
    study = MotionStudy(get_assembly(session.document))
    study.drive_mate(mate_id)
    tilts = []
    for value in np.linspace(30.0, -30.0, 13):
        frame = study.step_to(float(value))
        tilts.append(frame.poses[b][:3, :3] @ Z)
    # the normal moves steadily to the other side instead of mirroring back at 0
    assert float(tilts[0] @ tilts[-1]) < math.cos(math.radians(59.0))
    for left, right in zip(tilts, tilts[1:]):
        assert math.degrees(math.acos(min(1.0, float(left @ right)))) < 6.0 + 1e-6


def test_status_ok_after_signed_mate(session, tmp_path):
    a, b, top, side = _two_plates(session, tmp_path)
    ok(session.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "origin", "component": a}, {"kind": "origin", "component": b}]}))
    ok(session.execute("mate_add", {"type": "angle", "value": 15, "refs": [
        {"kind": "face", "component": a, "index": top}, {"kind": "face", "component": b, "index": top}]}))
    assert get_status(session.document).solved
