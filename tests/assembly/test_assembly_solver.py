"""Analytic tests of the mate solver (no CAD kernel)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from shincad.assembly import poses as P
from shincad.assembly.solver import (
    Body,
    Constraint,
    Entity,
    analyze,
    diagnose,
    drag_point,
    solve,
)


def plane(point, normal) -> Entity:
    return Entity("plane", np.array(point, float), np.array(normal, float))


def line(point, direction, radius=None) -> Entity:
    return Entity("line", np.array(point, float), np.array(direction, float), radius)


def point(p) -> Entity:
    return Entity("point", np.array(p, float))


def world_point(body: Body, local) -> np.ndarray:
    return P.apply_to_point(body.pose, np.array(local, float))


def apply(bodies, result):
    for body, pose in zip(bodies, result.poses):
        body.pose = pose


def pin_in_hole(pin_pose=None):
    """Plate fixed at the origin (hole axis = Z, top face z=10); a pin with its own axis and shoulder."""
    plate = Body("plate", np.eye(4), fixed=True)
    pin = Body("pin", pin_pose if pin_pose is not None else P.translation(30.0, 20.0, 40.0))
    concentric = Constraint(
        "m1", "concentric", 0, 1, line([0, 0, 0], [0, 0, 1], 5.0), line([0, 0, 0], [0, 0, 1], 5.0)
    )
    # the pin's shoulder face (local z=0, normal -Z) rests on the plate's top face
    coincident = Constraint("m2", "coincident", 0, 1, plane([0, 0, 10], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1]), aligned=False)
    return [plate, pin], [concentric, coincident]


def test_pin_in_hole_solves_and_keeps_one_rotational_dof():
    bodies, mates = pin_in_hole()
    result = solve(bodies, mates)
    assert result.converged, result.residuals
    apply(bodies, result)
    pin = bodies[1]
    assert np.allclose(world_point(pin, [0, 0, 0]), [0, 0, 10], atol=1e-6)
    report = analyze(bodies, mates)
    assert report.bodies["pin"].dof == 1
    assert report.bodies["pin"].rotational == 1
    assert report.bodies["pin"].translational == 0
    assert report.bodies["plate"].status == "fixed"
    assert report.total == 1


def test_pin_can_be_dragged_only_around_its_axis():
    bodies, mates = pin_in_hole()
    apply(bodies, solve(bodies, mates))
    grab = [4.0, 0.0, 5.0]  # a point on the pin's side
    start = world_point(bodies[1], grab)
    target = np.array([0.0, 4.0, 5.0]) + np.array([0.0, 6.0, 8.0])  # pulled sideways and up
    result = drag_point(bodies, mates, 1, grab, target)
    assert result.converged
    apply(bodies, result)
    moved = world_point(bodies[1], grab)
    assert abs(moved[2] - start[2]) < 1e-5  # no motion along the axis
    assert abs(math.hypot(moved[0], moved[1]) - 4.0) < 1e-5  # stays on the circle
    assert np.linalg.norm(moved - start) > 1.0  # it did turn
    assert np.allclose(world_point(bodies[1], [0, 0, 0]), [0, 0, 10], atol=1e-5)


def test_slider_two_coincident_mates_leave_one_translation():
    rail = Body("rail", np.eye(4), fixed=True)
    block = Body("block", P.translation(20.0, 5.0, 30.0))
    mates = [
        Constraint("top", "coincident", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1]), aligned=False),
        Constraint("side", "coincident", 0, 1, plane([0, 0, 0], [0, 1, 0]), plane([0, 0, 0], [0, -1, 0]), aligned=False),
    ]
    bodies = [rail, block]
    result = solve(bodies, mates)
    assert result.converged
    apply(bodies, result)
    assert np.allclose(block.pose[:3, :3], np.eye(3), atol=1e-6)
    assert abs(block.pose[1, 3]) < 1e-6 and abs(block.pose[2, 3]) < 1e-6
    dof = analyze(bodies, mates).bodies["block"]
    assert (dof.dof, dof.translational, dof.rotational) == (1, 1, 0)


def test_single_coincident_plane_mate_leaves_three_dof():
    base = Body("base", np.eye(4), fixed=True)
    part = Body("part", P.translation(0, 0, 7))
    mates = [Constraint("c", "coincident", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1]), aligned=False)]
    bodies = [base, part]
    apply(bodies, solve(bodies, mates))
    assert analyze(bodies, mates).bodies["part"].dof == 3


def test_hinge_between_two_floating_bodies():
    ground = Body("ground", np.eye(4), fixed=True)
    door = Body("door", P.translation(5, 5, 5))
    mates = [
        Constraint("pin", "concentric", 0, 1, line([10, 0, 0], [0, 0, 1], 2.0), line([0, 0, 0], [0, 0, 1], 2.0)),
        Constraint("face", "coincident", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1]), aligned=False),
    ]
    bodies = [ground, door]
    result = solve(bodies, mates)
    assert result.converged
    apply(bodies, result)
    report = analyze(bodies, mates)
    assert report.bodies["door"].dof == 1 and report.bodies["door"].rotational == 1
    assert np.allclose(world_point(door, [0, 0, 0]), [10, 0, 0], atol=1e-6)


def test_distance_mate_values_and_flip():
    base = Body("base", np.eye(4), fixed=True)
    block = Body("block", P.translation(3, 4, 1))
    top = Constraint("d", "distance", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1]), value=12.5, aligned=False)
    bodies = [base, block]
    apply(bodies, solve(bodies, [top]))
    assert block.pose[2, 3] == pytest.approx(12.5, abs=1e-6)
    top.flip = True
    apply(bodies, solve(bodies, [top]))
    assert block.pose[2, 3] == pytest.approx(-12.5, abs=1e-6)
    top.flip, top.value = False, -3.0
    apply(bodies, solve(bodies, [top]))
    assert block.pose[2, 3] == pytest.approx(-3.0, abs=1e-6)


def test_point_distance_mate():
    a = Body("a", np.eye(4), fixed=True)
    b = Body("b", P.translation(1, 1, 1))
    mate = Constraint("d", "distance", 0, 1, point([0, 0, 0]), point([0, 0, 0]), value=20.0)
    apply([a, b], solve([a, b], [mate]))
    assert np.linalg.norm(b.pose[:3, 3]) == pytest.approx(20.0, abs=1e-6)


@pytest.mark.parametrize("angle", [30.0, 45.0, 90.0, 120.0])
def test_angle_mate_between_planes(angle):
    base = Body("base", np.eye(4), fixed=True)
    flap = Body("flap", P.rotation_about([1, 0, 0], math.radians(10)))
    # both planes pass through the origin; normals start almost parallel (aligned)
    mates = [
        Constraint("pt", "coincident", 0, 1, point([0, 0, 0]), point([0, 0, 0])),
        Constraint("a", "angle", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, 1]), value=angle),
    ]
    bodies = [base, flap]
    result = solve(bodies, mates)
    assert result.converged, result.residuals
    apply(bodies, result)
    normal = flap.pose[:3, :3] @ np.array([0.0, 0.0, 1.0])
    assert math.degrees(math.acos(max(-1, min(1, normal[2])))) == pytest.approx(angle, abs=1e-4)


def test_perpendicular_and_parallel():
    base = Body("base", np.eye(4), fixed=True)
    part = Body("part", P.rotation_about([1, 1, 0], 0.4))
    perp = Constraint("p", "perpendicular", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [1, 0, 0]))
    apply([base, part], solve([base, part], [perp]))
    normal = part.pose[:3, :3] @ np.array([1.0, 0, 0])
    assert abs(normal[2]) < 1e-7
    par = Constraint("q", "parallel", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, 1]))
    apply([base, part], solve([base, part], [par]))
    normal = part.pose[:3, :3] @ np.array([0.0, 0, 1])
    assert normal[2] == pytest.approx(1.0, abs=1e-7)


def test_tangent_plane_cylinder():
    table = Body("table", np.eye(4), fixed=True)
    roller = Body("roller", P.translation(0, 0, 30) @ P.rotation_about([1, 0, 0], 0.3))
    mate = Constraint(
        "t", "tangent", 0, 1, plane([0, 0, 0], [0, 0, 1]), line([0, 0, 0], [0, 1, 0], 4.0), aligned=True
    )
    apply([table, roller], solve([table, roller], [mate]))
    axis = roller.pose[:3, :3] @ np.array([0.0, 1, 0])
    assert abs(axis[2]) < 1e-7
    assert roller.pose[2, 3] == pytest.approx(4.0, abs=1e-6)


def test_lock_mate_freezes_relative_pose():
    a = Body("a", P.translation(1, 2, 3), fixed=True)
    b = Body("b", P.translation(10, 0, 0) @ P.rotation_about([0, 0, 1], 0.5))
    relative = np.linalg.inv(a.pose) @ b.pose
    mate = Constraint("l", "lock", 0, 1, relative=relative)
    b.pose = P.translation(0, 0, 50)
    apply([a, b], solve([a, b], [mate]))
    assert np.allclose(a.pose @ relative, b.pose, atol=1e-6)
    assert analyze([a, b], [mate]).bodies["b"].dof == 0


def test_conflict_detection_names_the_offending_mate():
    base = Body("base", np.eye(4), fixed=True)
    part = Body("part", P.translation(0, 0, 5))
    mates = [
        Constraint("a", "distance", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1]), value=5.0, aligned=False),
        Constraint("b", "distance", 0, 1, plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1]), value=9.0, aligned=False),
    ]
    assert not solve([base, part], mates).converged
    diagnosis = diagnose([base, part], mates)
    assert not diagnosis.ok
    assert diagnosis.conflict == "b" and diagnosis.related == ["a"]


def test_redundant_but_consistent_mates_are_not_a_conflict():
    base = Body("base", np.eye(4), fixed=True)
    part = Body("part", P.translation(0, 0, 5))
    top = plane([0, 0, 0], [0, 0, 1]), plane([0, 0, 0], [0, 0, -1])
    mates = [
        Constraint("a", "coincident", 0, 1, *top, aligned=False),
        Constraint("b", "coincident", 0, 1, *top, aligned=False),
    ]
    bodies = [base, part]
    result = solve(bodies, mates)
    assert result.converged
    apply(bodies, result)
    report = analyze(bodies, mates, find_redundant=True)
    assert set(report.redundant) == {"a", "b"}  # either one could go, but not both
    assert diagnose(bodies, mates).ok


def test_crank_slider_follows_a_motor_through_a_full_turn():
    """Crank R=30 about the origin, rod L=90, slider on the X axis: pure 2D mechanism."""
    r_len, l_len = 30.0, 90.0
    ground = Body("ground", np.eye(4), fixed=True)
    crank = Body("crank", np.eye(4))
    rod = Body("rod", P.translation(r_len, 0, 0))
    slider = Body("slider", P.translation(r_len + l_len, 0, 0))
    z = [0, 0, 1]
    mates = [
        Constraint("hinge0", "concentric", 0, 1, line([0, 0, 0], z, 3), line([0, 0, 0], z, 3)),
        Constraint("hinge1", "concentric", 1, 2, line([r_len, 0, 0], z, 3), line([0, 0, 0], z, 3)),
        Constraint("hinge2", "concentric", 2, 3, line([l_len, 0, 0], z, 3), line([0, 0, 0], z, 3)),
        # planarity: every body stays in z=0 and keeps its axes parallel to Z
        Constraint("z1", "coincident", 0, 1, plane([0, 0, 0], z), plane([0, 0, 0], [0, 0, -1]), aligned=False),
        Constraint("z2", "coincident", 0, 2, plane([0, 0, 0], z), plane([0, 0, 0], [0, 0, -1]), aligned=False),
        Constraint("z3", "coincident", 0, 3, plane([0, 0, 0], z), plane([0, 0, 0], [0, 0, -1]), aligned=False),
        # slider stays on the X axis
        Constraint("rail", "coincident", 0, 3, plane([0, 0, 0], [0, 1, 0]), plane([0, 0, 0], [0, -1, 0]), aligned=False),
    ]
    bodies = [ground, crank, rod, slider]
    u_local = np.array([1.0, 0.0, 0.0])

    def motor(theta: float):
        target = np.array([math.cos(theta), math.sin(theta), 0.0])
        return lambda poses: poses[1][:3, :3] @ u_local - target

    previous = None
    for degrees in range(0, 361, 10):
        theta = math.radians(degrees)
        result = solve(bodies, mates, [motor(theta)])
        assert result.converged, (degrees, result.max_residual)
        apply(bodies, result)
        x_expected = r_len * math.cos(theta) + math.sqrt(l_len**2 - (r_len * math.sin(theta)) ** 2)
        assert slider.pose[0, 3] == pytest.approx(x_expected, abs=1e-5)
        assert abs(slider.pose[1, 3]) < 1e-6
        previous = x_expected
    assert previous is not None
    report = analyze(bodies, mates, [motor(math.radians(360))])
    assert all(b.dof == 0 for b in report.bodies.values())
    free = analyze(bodies, mates)
    assert free.total == 1  # a one-DOF mechanism without the motor
