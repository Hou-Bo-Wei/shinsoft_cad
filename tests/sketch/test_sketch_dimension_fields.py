"""hdistance/vdistance dimensions and the optional placement / reference fields."""

from __future__ import annotations

import pytest

from shincad.sketch.errors import SketchError
from shincad.sketch.model import CONSTRAINT_SPECS, Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.solver import solve_sketch


def _sketch():
    sketch = Sketch(SketchPlane.named("top"))
    a = sketch.add_point(0, 0)
    b = sketch.add_point(7, 3)
    sketch.add_line(a, b)
    sketch.add_constraint("fixed", [a])
    return sketch, a, b


def test_horizontal_and_vertical_distance_fix_one_axis_each():
    sketch, a, b = _sketch()
    sketch.add_constraint("hdistance", [a, b], 12.0)
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok" and result.dof == 1
    assert (sketch.get(b).x, sketch.get(b).y) == pytest.approx((12.0, 3.0))
    sketch.add_constraint("vdistance", [a, b], 5.0)
    result = solve_sketch(sketch, apply=True)
    assert result.fully_defined
    assert (sketch.get(b).x, sketch.get(b).y) == pytest.approx((12.0, 5.0))


def test_hdistance_needs_two_points_and_a_value():
    sketch, a, b = _sketch()
    line = sketch.lines[0].id
    with pytest.raises(SketchError):
        sketch.add_constraint("hdistance", [a, line], 5.0)
    with pytest.raises(SketchError):
        sketch.add_constraint("vdistance", [a, b])
    assert CONSTRAINT_SPECS["hdistance"].label == "水平距離"


def test_a_reference_dimension_is_ignored_by_the_solver():
    sketch, a, b = _sketch()
    sketch.add_constraint("hdistance", [a, b], 12.0)
    sketch.add_constraint("vdistance", [a, b], 5.0)
    conflicting = sketch.add_constraint("distance", [a, b], 99.0)
    assert solve_sketch(sketch).status == "inconsistent"
    sketch.set_constraint_reference(conflicting, True)
    result = solve_sketch(sketch, apply=True)
    assert result.fully_defined
    sketch.set_constraint_reference(conflicting, False)
    assert solve_sketch(sketch).status == "inconsistent"


def test_only_dimensions_can_be_references():
    sketch, a, b = _sketch()
    cid = sketch.add_constraint("horizontal", [a, b])
    with pytest.raises(SketchError):
        sketch.set_constraint_reference(cid, True)
    with pytest.raises(SketchError):
        sketch.add_constraint("vertical", [a, b], reference=True)


def test_placement_and_reference_round_trip_and_old_data_still_loads():
    sketch, a, b = _sketch()
    cid = sketch.add_constraint("hdistance", [a, b], 12.0, placement=(3, 9))
    ref = sketch.add_constraint("vdistance", [a, b], 3.0, reference=True)
    data = sketch.to_dict()
    by_id = {c["id"]: c for c in data["constraints"]}
    assert by_id[cid]["placement"] == [3.0, 9.0] and "reference" not in by_id[cid]
    assert by_id[ref]["reference"] is True and "placement" not in by_id[ref]
    again = Sketch.from_dict(data)
    assert again.to_dict() == data
    plain = [c for c in data["constraints"] if c["type"] == "fixed"][0]
    assert set(plain) == {"id", "type", "refs", "value"}  # unchanged for everything else


@pytest.mark.parametrize("placement", [(1,), "ab", (float("nan"), 0), (1, 2, 3)])
def test_bad_placements_are_rejected(placement):
    sketch, a, b = _sketch()
    with pytest.raises(SketchError):
        sketch.add_constraint("hdistance", [a, b], 12.0, placement=placement)


def test_set_constraint_placement_and_none_reset():
    sketch, a, b = _sketch()
    cid = sketch.add_constraint("hdistance", [a, b], 12.0)
    sketch.set_constraint_placement(cid, (4, 5))
    assert sketch.constraints[-1].placement == (4.0, 5.0)
    sketch.set_constraint_placement(cid, None)
    assert sketch.constraints[-1].placement is None
    with pytest.raises(SketchError):
        sketch.set_constraint_placement("nope", (1, 1))
