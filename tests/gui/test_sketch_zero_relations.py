"""Angle 0 / 180 and distance 0 become relations (SolidWorks habit), workspace level (no window)."""

from __future__ import annotations

import math

import pytest

from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.geometry2d import dist, point_line_distance, xy
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.solver import solve_sketch


def _ws() -> SketchWorkspace:
    return SketchWorkspace(Sketch(SketchPlane.named("front")))


def _two_lines(ws: SketchWorkspace, a=((0, 0), (30, 0)), b=((2, 10), (22, 10 + 20 * math.tan(math.radians(70))))):
    first = ws.sketch.add_line_xy(*a[0], *a[1])[0]
    second = ws.sketch.add_line_xy(*b[0], *b[1])[0]
    ws.solve(apply=False)
    return first, second


def _direction(ws: SketchWorkspace, line_id: str) -> tuple[float, float]:
    line = ws.sketch.get(line_id)
    a, b = xy(ws.sketch, line.p1), xy(ws.sketch, line.p2)
    length = dist(a, b)
    return ((b[0] - a[0]) / length, (b[1] - a[1]) / length)


def _parallel(ws: SketchWorkspace, first: str, second: str) -> bool:
    d1, d2 = _direction(ws, first), _direction(ws, second)
    return abs(d1[0] * d2[1] - d1[1] * d2[0]) < 1e-6


def _on_line(ws: SketchWorkspace, point: str, line_id: str) -> bool:
    line = ws.sketch.get(line_id)
    return point_line_distance(xy(ws.sketch, point), xy(ws.sketch, line.p1), xy(ws.sketch, line.p2)) < 1e-6


# -- angle 0 / 180 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0.0, 180.0])
def test_angle_zero_or_180_between_two_lines_far_from_parallel_becomes_parallel(value):
    ws = _ws()
    first, second = _two_lines(ws)  # 70 degrees apart
    spec = dimensioning.make_spec(ws.sketch, [first, second])
    assert spec.type == "angle" and spec.value == pytest.approx(70.0, abs=0.1)
    undo_depth = len(ws._undo)
    result = ws.place_dimension("angle", spec.refs, value, None)
    assert result is not None
    assert [c.type for c in ws.sketch.constraints] == ["parallel"]
    assert ws.message == f"角度 {value:g}° 已改為平行限制條件"
    assert _parallel(ws, first, second)
    assert ws.solve_ok
    assert len(ws._undo) == undo_depth + 1  # one undo step
    assert ws.undo()
    assert not ws.sketch.constraints and not _parallel(ws, first, second)


def test_angle_zero_from_a_slightly_off_parallel_start_and_from_reversed_lines():
    ws = _ws()
    first, second = _two_lines(ws, b=((2, 10), (22, 10.5)))
    ws.place_dimension("angle", (first, second), 0.0, None)
    assert _parallel(ws, first, second)
    ws = _ws()
    first = ws.sketch.add_line_xy(0, 0, 30, 0)[0]
    second = ws.sketch.add_line_xy(25, 10, 5, 12)[0]  # nearly anti-parallel
    ws.solve(apply=False)
    ws.place_dimension("angle", (first, second), 0.0, None)
    assert _parallel(ws, first, second)


def test_editing_an_existing_angle_dimension_to_zero_replaces_it_by_parallel_in_one_step():
    ws = _ws()
    first, second = _two_lines(ws)
    ws.set_dimension("angle", (first, second), 70.0)
    assert [c.type for c in ws.sketch.constraints] == ["angle"]
    depth = len(ws._undo)
    ws.set_dimension("angle", (first, second), 0.0)
    assert [c.type for c in ws.sketch.constraints] == ["parallel"]
    assert len(ws._undo) == depth + 1
    ws.undo()
    assert [c.type for c in ws.sketch.constraints] == ["angle"]
    assert ws.sketch.constraints[0].value == pytest.approx(70.0, abs=1e-6)


def test_angle_zero_when_the_lines_are_already_parallel_says_so():
    ws = _ws()
    first, second = _two_lines(ws, b=((0, 5), (30, 5)))
    ws.add_constraint("parallel", (first, second))
    ws.place_dimension("angle", (first, second), 0.0, None)
    assert len([c for c in ws.sketch.constraints if c.type == "parallel"]) == 1
    assert "已經是平行" in ws.message


@pytest.mark.parametrize("value", [-5.0, 181.0, 360.0])
def test_angle_outside_0_to_180_is_rejected_in_chinese(value):
    ws = _ws()
    first, second = _two_lines(ws)
    with pytest.raises(SketchError, match="角度必須介於"):
        ws.place_dimension("angle", (first, second), value, None)
    assert not ws.sketch.constraints


def test_ordinary_angles_still_work():
    ws = _ws()
    first, second = _two_lines(ws)
    ws.place_dimension("angle", (first, second), 45.0, None)
    assert [c.type for c in ws.sketch.constraints] == ["angle"]


def test_line_angle_zero_in_the_property_manager_is_a_horizontal_relation():
    ws = _ws()
    line = ws.sketch.add_line_xy(0, 0, 20, 5)[0]
    ws.solve(apply=False)
    ws.set_line_angle(line, 30.0)
    assert any(c.type == "angle" for c in ws.sketch.constraints)
    ws.set_line_angle(line, 0.0)
    types = [c.type for c in ws.sketch.constraints]
    assert "horizontal" in types and "angle" not in types
    a, b = xy(ws.sketch, ws.sketch.get(line).p1), xy(ws.sketch, ws.sketch.get(line).p2)
    assert a[1] == pytest.approx(b[1], abs=1e-9) and b[0] > a[0]
    ws.set_line_angle(line, 180.0)
    a, b = xy(ws.sketch, ws.sketch.get(line).p1), xy(ws.sketch, ws.sketch.get(line).p2)
    assert a[1] == pytest.approx(b[1], abs=1e-9) and b[0] < a[0]
    assert "水平" in ws.message


# -- distance 0 --------------------------------------------------------------------------------------


def test_distance_zero_between_two_points_makes_them_coincident():
    ws = _ws()
    a = ws.sketch.add_point(0, 0)
    b = ws.sketch.add_point(10, 5)
    ws.sketch.add_constraint("fixed", [a])
    ws.solve(apply=False)
    spec = dimensioning.make_spec(ws.sketch, [a, b])
    ws.place_dimension(spec.type, spec.refs, 0.0, None)
    assert [c.type for c in ws.sketch.constraints] == ["fixed", "coincident"]
    assert xy(ws.sketch, b) == pytest.approx((0.0, 0.0), abs=1e-9)
    assert "距離 0 已改為重合限制條件" in ws.message
    assert ws.solve_ok


def test_distance_zero_from_a_point_to_a_line_puts_it_on_the_line():
    ws = _ws()
    line = ws.sketch.add_line_xy(0, 0, 30, 0)[0]
    point = ws.sketch.add_point(12, 7)
    ws.solve(apply=False)
    spec = dimensioning.make_spec(ws.sketch, [point, line])
    ws.place_dimension(spec.type, spec.refs, 0.0, None)
    assert [c.type for c in ws.sketch.constraints] == ["point_on"]
    assert _on_line(ws, point, line)
    assert "點在線上" in ws.message


def test_distance_zero_between_circle_centres_is_concentric():
    ws = _ws()
    c1 = ws.sketch.add_circle_xy(0, 0, 5)[0]
    c2 = ws.sketch.add_circle_xy(20, 3, 8)[0]
    ws.sketch.add_constraint("fixed", [ws.sketch.get(c1).center])
    ws.solve(apply=False)
    spec = dimensioning.make_spec(ws.sketch, [c1, c2])
    assert spec.type == "distance"
    ws.place_dimension(spec.type, spec.refs, 0.0, None)
    assert xy(ws.sketch, ws.sketch.get(c2).center) == pytest.approx((0.0, 0.0), abs=1e-9)
    assert "同心" in ws.message


def test_negative_distances_are_rejected_in_chinese_and_leave_the_sketch_alone():
    ws = _ws()
    a = ws.sketch.add_point(0, 0)
    b = ws.sketch.add_point(10, 5)
    ws.solve(apply=False)
    for dim_type in ("distance", "hdistance", "vdistance"):
        with pytest.raises(SketchError, match="不可為負值"):
            ws.place_dimension(dim_type, (a, b), -3.0, None)
    assert not ws.sketch.constraints and not ws.can_undo


def test_a_zero_length_line_is_refused():
    ws = _ws()
    line = ws.sketch.add_line_xy(0, 0, 30, 0)[0]
    ws.solve(apply=False)
    with pytest.raises(SketchError, match="大於 0"):
        ws.set_line_length(line, 0.0)
    spec = dimensioning.make_spec(ws.sketch, [line])
    with pytest.raises(SketchError, match="大於 0"):
        ws.place_dimension(spec.type, spec.refs, 0.0, None)
    assert not ws.sketch.constraints


def _rectangle(ws: SketchWorkspace, x0, y0, x1, y1):
    return ws.sketch.add_rectangle(x0, y0, x1, y1)


def test_distance_zero_between_facing_edges_of_two_rectangles_makes_them_collinear():
    ws = _ws()
    r1 = _rectangle(ws, 0, 0, 10, 10)
    r2 = _rectangle(ws, 20, 15, 30, 25)
    ws.solve(apply=False)
    spec = dimensioning.make_spec(ws.sketch, [r1.top, r2.bottom])
    assert spec.type == "distance" and spec.value == pytest.approx(5.0)
    depth = len(ws._undo)
    ws.place_dimension(spec.type, spec.refs, 0.0, None)
    assert ws.solve_ok, ws.status_text()
    assert "共線" in ws.message
    for line_id in (r1.top, r2.bottom):
        for end in (ws.sketch.get(line_id).p1, ws.sketch.get(line_id).p2):
            assert _on_line(ws, end, r1.top) and _on_line(ws, end, r2.bottom)
    assert len(ws._undo) == depth + 1
    ws.undo()
    assert not _on_line(ws, ws.sketch.get(r2.bottom).p1, r1.top)


def test_distance_zero_between_unconstrained_parallel_lines_adds_parallel_and_a_point():
    ws = _ws()
    first = ws.sketch.add_line_xy(0, 0, 30, 0)[0]
    second = ws.sketch.add_line_xy(5, 8, 25, 8)[0]
    ws.solve(apply=False)
    spec = dimensioning.make_spec(ws.sketch, [first, second])
    ws.place_dimension(spec.type, spec.refs, 0.0, None)
    types = sorted(c.type for c in ws.sketch.constraints)
    assert types == ["parallel", "point_on"]
    assert _parallel(ws, first, second)
    assert _on_line(ws, ws.sketch.get(second).p1, first) and _on_line(ws, ws.sketch.get(second).p2, first)
    assert solve_sketch(ws.sketch, apply=False).status == "ok"


def test_editing_an_existing_distance_to_zero_swaps_the_dimension_for_the_relation():
    ws = _ws()
    first = ws.sketch.add_line_xy(0, 0, 30, 0)[0]
    second = ws.sketch.add_line_xy(5, 8, 25, 8)[0]
    ws.add_constraint("parallel", (first, second))
    spec = dimensioning.make_spec(ws.sketch, [first, second])
    ws.set_dimension(spec.type, spec.refs, 8.0)
    assert any(c.type == "distance" for c in ws.sketch.constraints)
    depth = len(ws._undo)
    ws.set_dimension(spec.type, spec.refs, 0.0)
    types = [c.type for c in ws.sketch.constraints]
    assert "distance" not in types and "point_on" in types
    assert len(ws._undo) == depth + 1
    ws.undo()
    assert any(c.type == "distance" for c in ws.sketch.constraints)


def test_a_relation_that_would_conflict_is_refused_without_changing_anything():
    ws = _ws()
    a = ws.sketch.add_point(0, 0)
    b = ws.sketch.add_point(10, 0)
    ws.sketch.add_constraint("fixed", [a])
    ws.sketch.add_constraint("fixed", [b])
    ws.solve(apply=False)
    with pytest.raises(SketchError, match="衝突"):
        ws.place_dimension("distance", (a, b), 0.0, None)
    assert [c.type for c in ws.sketch.constraints] == ["fixed", "fixed"]


def test_ordinary_distances_are_unchanged():
    ws = _ws()
    a = ws.sketch.add_point(0, 0)
    b = ws.sketch.add_point(10, 0)
    ws.sketch.add_constraint("fixed", [a])
    ws.solve(apply=False)
    ws.place_dimension("distance", (a, b), 4.0, None)
    assert xy(ws.sketch, b) == pytest.approx((4.0, 0.0), abs=1e-6)
    assert ws.message == ""


def test_composite_relations_from_the_property_manager_are_one_undo_step_each():
    ws = _ws()
    first = ws.sketch.add_line_xy(0, 0, 30, 0)[0]
    second = ws.sketch.add_line_xy(5, 8, 25, 12)[0]
    ws.solve(apply=False)
    names = [name for name, _ in ws.applicable_constraints([first, second])]
    assert "collinear" in names
    depth = len(ws._undo)
    ws.add_constraint("collinear", (first, second))
    assert len(ws._undo) == depth + 1 and _parallel(ws, first, second)
    with pytest.raises(SketchError, match="已經共線"):
        ws.add_constraint("collinear", (first, second))
