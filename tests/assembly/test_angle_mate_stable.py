"""The angle mate converges and stays stable through 0 / 180 degrees (and 90 for plane-line)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from shincad.assembly import poses as P
from shincad.assembly.solver import Body, Constraint, Entity, analyze, drag_point, solve

Z = np.array([0.0, 0.0, 1.0])


def plane(normal) -> Entity:
    return Entity("plane", np.zeros(3), np.array(normal, float))


def line(direction) -> Entity:
    return Entity("line", np.zeros(3), np.array(direction, float))


def angle_between(body: Body, local=(0.0, 0.0, 1.0)) -> float:
    n = body.pose[:3, :3] @ np.array(local)
    return math.degrees(math.atan2(np.linalg.norm(np.cross(Z, n)), float(Z @ n)))


def setup(start_rotation: np.ndarray, value: float, aligned: bool = True):
    base = Body("base", np.eye(4), fixed=True)
    flap = Body("flap", start_rotation)
    mates = [
        Constraint("pt", "coincident", 0, 1, Entity("point", np.zeros(3)), Entity("point", np.zeros(3))),
        Constraint("a", "angle", 0, 1, plane(Z), plane(Z), value=value, aligned=aligned),
    ]
    return [base, flap], mates


def settle(bodies, mates):
    result = solve(bodies, mates)
    for body, pose in zip(bodies, result.poses):
        body.pose = pose
    return result


@pytest.mark.parametrize("value", [0.0, 0.001, 30.0, 90.0, 179.999, 180.0])
@pytest.mark.parametrize("start", ["near", "exact_parallel", "exact_antiparallel"])
def test_converges_from_any_start_including_the_degenerate_poses(value, start):
    rotation = {
        "near": P.rotation_about([1, 0, 0], math.radians(10)),
        "exact_parallel": np.eye(4),
        "exact_antiparallel": P.rotation_about([1, 0, 0], math.pi),
    }[start]
    bodies, mates = setup(rotation, value, aligned=True)
    result = settle(bodies, mates)
    assert result.converged, (value, start, result.residuals)
    # the aligned angle mate is between the normals themselves
    assert angle_between(bodies[1]) == pytest.approx(value, abs=1e-4)


def test_antialigned_angle_is_measured_against_the_flipped_normal():
    bodies, mates = setup(P.rotation_about([0, 1, 0], math.radians(170)), 0.0, aligned=False)
    result = settle(bodies, mates)
    assert result.converged
    assert angle_between(bodies[1]) == pytest.approx(180.0, abs=1e-4)


def test_sweep_through_zero_and_180_stays_converged():
    bodies, mates = setup(P.rotation_about([1, 0, 0], math.radians(40)), 40.0)
    for value in [*np.linspace(40, 0, 41), *np.linspace(0, -40, 41), *np.linspace(0, 10, 11)]:
        mates[1].value = float(value)
        result = settle(bodies, mates)
        assert result.converged, (value, result.residuals)
        assert angle_between(bodies[1]) == pytest.approx(abs(value), abs=1e-4)
    for value in [*np.linspace(170, 180, 21), *np.linspace(180, 190, 21)]:
        mates[1].value = float(value)
        result = settle(bodies, mates)
        assert result.converged, (value, result.residuals)
        assert angle_between(bodies[1]) == pytest.approx(180.0 - abs(180.0 - value), abs=1e-4)


def test_values_outside_0_180_are_equivalent_to_their_cone():
    bodies, mates = setup(P.rotation_about([1, 0, 0], math.radians(10)), 250.0)
    assert settle(bodies, mates).converged
    assert angle_between(bodies[1]) == pytest.approx(110.0, abs=1e-4)


def test_degrees_of_freedom_at_zero_and_180_match_parallel():
    for value in (0.0, 180.0):
        bodies, mates = setup(np.eye(4), value)
        settle(bodies, mates)
        # a point mate pins the position; the angle at a degenerate target removes two rotations
        assert analyze(bodies, mates).total == 1
    bodies, mates = setup(np.eye(4), 30.0)
    settle(bodies, mates)
    assert analyze(bodies, mates).total == 2


def test_dragging_through_the_degenerate_pose_is_stable():
    for value in (0.0, 180.0, 0.001, 179.999):
        bodies, mates = setup(P.rotation_about([1, 0, 0], math.radians(value) + 0.2), value)
        assert settle(bodies, mates).converged
        grab = [20.0, 0.0, 5.0]
        for target in ([25.0, 3.0, 8.0], [-10.0, 12.0, 2.0], [0.0, -15.0, 9.0]):
            result = drag_point(bodies, mates, 1, grab, target)
            assert result.converged, (value, target, result.residuals)
            for body, pose in zip(bodies, result.poses):
                body.pose = pose
            assert angle_between(bodies[1]) == pytest.approx(value, abs=1e-3)


def test_plane_line_angle_passes_through_perpendicular():
    base = Body("base", np.eye(4), fixed=True)
    rod = Body("rod", P.rotation_about([1, 0, 0], math.radians(80)))
    mates = [
        Constraint("pt", "coincident", 0, 1, Entity("point", np.zeros(3)), Entity("point", np.zeros(3))),
        Constraint("a", "angle", 0, 1, plane(Z), line(Z), value=0.0),
    ]
    bodies = [base, rod]
    for value in (30.0, 60.0, 89.999, 90.0, 89.999, 60.0, 0.0, -30.0):
        mates[1].value = value
        result = settle(bodies, mates)
        assert result.converged, (value, result.residuals)
        direction = rod.pose[:3, :3] @ Z
        assert math.degrees(math.asin(max(-1.0, min(1.0, direction[2])))) == pytest.approx(value, abs=1e-3)
