"""Pure interpolation math of animated view changes (no Qt needed)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from shincad.gui.view_interp import ViewState, ease_in_out, interpolate, same_state

FRONT = ViewState((0, -100, 0), (0, 0, 0), (0, 0, 1))
BACK = ViewState((0, 100, 0), (0, 0, 0), (0, 0, 1))
TOP = ViewState((0, 0, 100), (0, 0, 0), (0, 1, 0))
ISO = ViewState((60, -60, 70), (5, 5, 5), (0, 0, 1))


def _unit(v) -> bool:
    return abs(np.linalg.norm(v) - 1.0) < 1e-9


@pytest.mark.parametrize("a,b", [(FRONT, TOP), (FRONT, BACK), (TOP, ISO), (ISO, FRONT)])
def test_endpoints_are_exact(a, b):
    assert interpolate(a, b, 0.0) == a
    assert interpolate(a, b, 1.0) == b
    assert interpolate(a, b, -3) == a and interpolate(a, b, 7) == b


@pytest.mark.parametrize("a,b", [(FRONT, TOP), (FRONT, BACK), (TOP, ISO), (BACK, FRONT), (TOP, TOP)])
def test_intermediate_states_are_finite_and_orthonormal(a, b):
    for t in np.linspace(0.02, 0.98, 25):
        s = interpolate(a, b, float(t))
        assert np.all(np.isfinite([*s.position, *s.focal, *s.up, s.scale]))
        d = np.asarray(s.direction)
        assert _unit(d) and _unit(s.up)
        assert abs(np.dot(d, s.up)) < 1e-9  # view-up stays perpendicular to the view direction


def test_opposite_orientation_turns_without_a_flip():
    # front -> back is a 180 degree turn about the vertical axis: Z stays up all the way
    for t in np.linspace(0.05, 0.95, 19):
        s = interpolate(FRONT, BACK, float(t))
        assert s.up[2] > 0.99
        assert math.isclose(s.distance, 100.0, rel_tol=1e-9)
    mid = interpolate(FRONT, BACK, 0.5)
    assert abs(mid.direction[1]) < 1e-9 and abs(abs(mid.direction[0]) - 1.0) < 1e-9


def test_focal_and_distance_are_linear_and_scale_geometric():
    a = ViewState((0, -100, 0), (0, 0, 0), (0, 0, 1), True, 10.0)
    b = ViewState((0, -300, 0), (20, 0, 40), (0, 0, 1), True, 40.0)
    s = interpolate(a, b, 0.5)
    assert s.focal == pytest.approx((10, 0, 20))
    assert s.distance == pytest.approx(math.dist(a.position, a.focal) * 0.5 + math.dist(b.position, b.focal) * 0.5)
    assert s.scale == pytest.approx(20.0)  # geometric mean
    assert s.parallel


def test_slerp_takes_the_short_way_and_is_monotonic():
    a, b = FRONT, ViewState((100, 0, 0), (0, 0, 0), (0, 0, 1))  # a quarter turn about Z
    angles = [
        math.degrees(math.acos(np.clip(np.dot(interpolate(a, b, t).direction, a.direction), -1, 1)))
        for t in np.linspace(0, 1, 11)
    ]
    assert angles == sorted(angles) and angles[-1] == pytest.approx(90.0)


def test_projection_change_runs_as_a_dolly():
    perspective = ViewState((0, -200, 0), (0, 0, 0), (0, 0, 1), False, 1.0, 30.0)
    parallel = ViewState((0, 0, 500), (0, 0, 0), (0, 1, 0), True, 50.0, 30.0)
    mid = interpolate(perspective, parallel, 0.5)
    assert not mid.parallel  # parallel only at the very end
    assert interpolate(perspective, parallel, 1.0).parallel
    # parallel -> perspective starts from the equivalent perspective distance (same visible height)
    start = interpolate(parallel, perspective, 1e-6)
    assert not start.parallel
    assert start.distance == pytest.approx(50.0 / math.tan(math.radians(15)), rel=1e-3)


def test_ease_in_out_shape():
    assert ease_in_out(0) == 0 and ease_in_out(1) == 1 and ease_in_out(0.5) == pytest.approx(0.5)
    values = [ease_in_out(t) for t in np.linspace(0, 1, 21)]
    assert values == sorted(values)
    assert values[1] < 0.05 and values[-2] > 0.95  # slow at both ends
    assert ease_in_out(-1) == 0 and ease_in_out(2) == 1


def test_same_state():
    assert same_state(FRONT, FRONT)
    assert not same_state(FRONT, BACK)
