"""Seeded random drills into cone / sphere / spline bodies.

Regression for cuts that returned a larger volume than the input while the
result looked fine: whatever ``cut`` returns must be a valid solid that is
not larger than the body, and cut + overlap must add up to the body.
"""

import math
import random

import cadquery
import pytest

from shincad.kernel.booleans import cut
from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume

V = cadquery.Vector
_SAMPLES = 25


def _cone() -> cadquery.Shape:
    return cadquery.Solid.makeCone(100.0, 30.0, 150.0)


def _sphere() -> cadquery.Shape:
    return cadquery.Solid.makeSphere(40.0, angleDegrees1=-90, angleDegrees2=90, angleDegrees3=360)


def _spline_prism() -> cadquery.Shape:
    radii = [82.0, 61.0, 97.0, 54.0, 99.0, 73.0, 66.0]
    n = len(radii)
    points = [V(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), 0.0) for i, r in enumerate(radii)]
    edge = cadquery.Edge.makeSpline(points, periodic=True)
    face = cadquery.Face.makeFromWires(cadquery.Wire.assembleEdges([edge]))
    return cadquery.Solid.extrudeLinear(face, V(0.0, 0.0, 70.0))


def _random_drill(rng: random.Random, size: float) -> cadquery.Shape:
    direction = V(rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1))
    if direction.Length < 0.2:
        direction = V(0.0, 0.0, 1.0)
    direction = direction.normalized()
    centre = V(*(rng.uniform(-0.6, 0.6) * size for _ in range(3)))
    radius = rng.uniform(0.02, 0.15) * size
    length = 4.0 * size
    return cadquery.Solid.makeCylinder(radius, length, centre - direction * (length / 2), direction)


@pytest.mark.parametrize(
    "make_body, size, seed",
    [(_cone, 100.0, 1), (_sphere, 40.0, 2), (_spline_prism, 80.0, 3)],
    ids=["cone", "sphere", "spline"],
)
def test_random_cuts_never_grow_the_body(make_body, size, seed):
    rng = random.Random(seed)
    body = make_body()
    before = measure_volume(body)
    checked = 0
    for _ in range(_SAMPLES):
        drill = _random_drill(rng, size)
        try:
            result = cut(body, drill, keep_small_solids=True)
        except KernelError:
            continue  # an honest rejection is fine; a wrong solid is not
        after = measure_volume(result)
        assert result.isValid()
        assert after.value <= before.value + 10.0 * (before.error + after.error)
        overlap = measure_volume(body.intersect(drill))
        slack = 10.0 * (before.error + after.error + overlap.error) + 1e-9 * before.value
        assert after.value + overlap.value == pytest.approx(before.value, abs=slack)
        checked += 1
    assert checked >= _SAMPLES // 2


def test_cut_checked_rejects_a_result_larger_than_the_body(monkeypatch):
    import shincad.kernel.booleans as booleans
    from shincad.core.features import FeatureError
    from shincad.kernel.primitives import make_box
    from shincad.sketch.features import _cut_checked

    body = make_box(10.0, 10.0, 10.0)
    tool = make_box(2.0, 2.0, 2.0)
    monkeypatch.setattr(booleans, "cut", lambda *a, **k: make_box(20.0, 20.0, 20.0))
    with pytest.raises(FeatureError, match="體積反而變大"):
        _cut_checked("e2", body, tool)
