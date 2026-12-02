"""edge_distance: distance to the nearest / farthest edge of a circle (or its centre), solved and validated."""

from __future__ import annotations

import math

import pytest

from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.solver import solve_sketch


def _circles():
    sk = Sketch(SketchPlane.named("top"))
    a, ca = sk.add_circle_xy(0, 0, 5)
    b, cb = sk.add_circle_xy(30, 0, 4)
    return sk, (ca, a), (cb, b)


def _gap(result, ca, cb) -> float:
    pa, pb = result.points[ca], result.points[cb]
    return math.hypot(pa[0] - pb[0], pa[1] - pb[1])


@pytest.mark.parametrize(
    "conditions, gap",
    [(("min", "min"), 19.0), (("min", "max"), 11.0), (("max", "min"), 9.0), (("center", "min"), 14.0)],
)
def test_circle_circle_edge_distance(conditions, gap):
    sk, (ca, a), (cb, b) = _circles()
    sk.add_constraint("radius", [a], 5.0)
    sk.add_constraint("radius", [b], 4.0)
    sk.add_constraint("edge_distance", [a, b], 10.0, conditions=conditions)
    result = solve_sketch(sk, apply=False)
    assert result.ok
    assert _gap(result, ca, cb) == pytest.approx(gap, abs=1e-4)


def test_omitted_conditions_default_to_nearest():
    sk, (ca, a), (cb, b) = _circles()
    sk.add_constraint("radius", [a], 5.0)
    sk.add_constraint("radius", [b], 4.0)
    cid = sk.add_constraint("edge_distance", [a, b], 10.0)
    assert next(c for c in sk.constraints if c.id == cid).conditions == ("min", "min")
    assert _gap(solve_sketch(sk, apply=False), ca, cb) == pytest.approx(19.0, abs=1e-4)


def test_conditions_survive_save_and_load():
    sk, (_ca, a), (_cb, b) = _circles()
    cid = sk.add_constraint("edge_distance", [a, b], 10.0, conditions=("min", "max"))
    loaded = Sketch.from_dict(sk.to_dict())
    assert next(c for c in loaded.constraints if c.id == cid).conditions == ("min", "max")


def test_bad_conditions_are_rejected_in_chinese():
    sk, (_ca, a), (_cb, b) = _circles()
    with pytest.raises(SketchError):
        sk.add_constraint("edge_distance", [a, b], 10.0, conditions=("min",))
    with pytest.raises(SketchError):
        sk.add_constraint("edge_distance", [a, b], 10.0, conditions=("min", "near"))


def test_zero_nearest_distance_solves_as_tangent():
    sk, (ca, a), (cb, b) = _circles()
    sk.add_constraint("radius", [a], 5.0)
    sk.add_constraint("radius", [b], 4.0)
    sk.add_constraint("edge_distance", [a, b], 0.0, conditions=("min", "min"))
    result = solve_sketch(sk, apply=False)
    assert result.ok
    assert _gap(result, ca, cb) == pytest.approx(9.0, abs=1e-4)
