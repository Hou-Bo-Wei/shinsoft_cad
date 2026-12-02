"""Smart dimension 圓弧條件: centre / nearest / farthest edge of a circle (workspace + DimensionTool, no window)."""

from __future__ import annotations

import math

import pytest

from shincad.gui.sketch import dimensioning as dm
from shincad.gui.sketch.geometry2d import xy
from shincad.gui.sketch.tools import DimensionTool, Pointer
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

MM = 0.1


def _ws() -> SketchWorkspace:
    return SketchWorkspace(Sketch(SketchPlane.named("top")))


def P(x, y, **kw):
    return Pointer((x, y), 8 * MM, MM, **kw)


def click(tool, x, y, **kw):
    pointer = P(x, y, **kw)
    tool.move(pointer)
    tool.press(pointer)
    tool.release(pointer)


def _centre_gap(ws, a, b) -> float:
    ca, cb = ws.sketch.get(a).center, ws.sketch.get(b).center
    pa, pb = xy(ws.sketch, ca), xy(ws.sketch, cb)
    return math.hypot(pa[0] - pb[0], pa[1] - pb[1])


def _two_circles(ws):
    a = ws.add_circle((0, 0), 5.0)
    b = ws.add_circle((30, 0), 4.0)
    # the solver may change free radii to satisfy a distance, so the circles are sized first
    ws.set_dimension("radius", (a,), 5.0)
    ws.set_dimension("radius", (b,), 4.0)
    return a, b


@pytest.mark.parametrize(
    "ca, cb, value, gap",
    [
        ("min", "min", 10.0, 19.0),
        ("min", "max", 10.0, 11.0),
        ("max", "min", 10.0, 9.0),
        ("center", "min", 10.0, 14.0),
    ],
)
def test_edge_distance_between_two_circles_by_condition(ca, cb, value, gap):
    ws = _ws()
    a, b = _two_circles(ws)
    spec = dm.make_spec(ws.sketch, [a, b], (15, 10), None, {a: ca, b: cb})
    assert spec.type == "edge_distance" or (ca, cb) == ("center", "center")
    assert ws.place_dimension(spec.type, spec.refs, value, (15, 10), conditions=spec.conditions) is not None
    assert _centre_gap(ws, a, b) == pytest.approx(gap, abs=1e-4)


def test_zero_nearest_edge_distance_becomes_tangent():
    ws = _ws()
    a, b = _two_circles(ws)
    spec = dm.make_spec(ws.sketch, [a, b], (15, 10), None, {a: "min", b: "min"})
    ws.place_dimension(spec.type, spec.refs, 0.0, (15, 10), conditions=spec.conditions)
    assert any(c.type == "tangent" for c in ws.sketch.constraints)
    assert not any(c.type == "edge_distance" for c in ws.sketch.constraints)
    assert _centre_gap(ws, a, b) == pytest.approx(9.0, abs=1e-4)


def test_two_dimensions_on_the_same_circles_with_different_conditions_coexist():
    ws = _ws()
    a, b = _two_circles(ws)
    first = dm.make_spec(ws.sketch, [a, b], (15, 10), None, {a: "min", b: "min"})
    ws.place_dimension(first.type, first.refs, 10.0, (15, 10), conditions=first.conditions)
    other = dm.make_spec(ws.sketch, [a, b], (15, 10), None, {a: "center", b: "center"})
    assert ws.find_dimension(first.type, first.refs, conditions=first.conditions) is not None
    assert ws.find_dimension("edge_distance", first.refs, conditions=("center", "min")) is None
    assert other.type != "edge_distance"


# -- the tool ---------------------------------------------------------------------------------------


def _tool(answers):
    ws = _ws()
    tool = DimensionTool(ws, lambda spec, existing: answers.append(spec) or 10.0, lambda: False)
    return ws, tool


def test_panel_buttons_choose_the_condition_of_each_circle():
    specs: list = []
    ws, tool = _tool(specs)
    a, b = _two_circles(ws)
    click(tool, 5.0, 0.0)  # edge of circle a
    click(tool, 30.0, 4.0)  # edge of circle b
    assert tool.picked == [a, b]
    keys = [k for k, _ in tool.actions()]
    assert f"arc:{a}:min" in keys and f"arc:{b}:max" in keys
    assert all("中心" in label or "最小" in label or "最大" in label for _, label in tool.actions())
    tool.invoke(f"arc:{a}:min")
    tool.invoke(f"arc:{b}:min")
    click(tool, 15.0, 12.0)  # place
    assert specs and specs[0].type == "edge_distance" and specs[0].conditions == ("min", "min")
    assert _centre_gap(ws, a, b) == pytest.approx(19.0, abs=1e-4)
    assert tool.arc_choice == {} and tool.edge_clicks == {}


def test_shift_click_on_the_facing_side_picks_the_nearest_edge_and_the_far_side_the_farthest():
    specs: list = []
    ws, tool = _tool(specs)
    a, b = _two_circles(ws)
    click(tool, 5.0, 0.0, shift=True)  # a's edge on the side facing b -> nearest
    click(tool, 34.0, 0.0, shift=True)  # b's edge on the side away from a -> farthest
    assert tool.arc_conditions() == {a: "min", b: "max"}
    click(tool, 15.0, 12.0)
    assert specs[0].conditions == ("min", "max")
    assert _centre_gap(ws, a, b) == pytest.approx(11.0, abs=1e-4)


def test_plain_clicks_still_dimension_the_centres():
    specs: list = []
    ws, tool = _tool(specs)
    a, b = _two_circles(ws)
    click(tool, 5.0, 0.0)
    click(tool, 34.0, 0.0)
    assert tool.arc_conditions() == {a: "center", b: "center"}
    click(tool, 15.0, 12.0)
    assert specs[0].type != "edge_distance"
    assert _centre_gap(ws, a, b) == pytest.approx(10.0, abs=1e-4)


def test_cancel_clears_the_chosen_conditions():
    ws, tool = _tool([])
    a, b = _two_circles(ws)
    click(tool, 5.0, 0.0, shift=True)
    click(tool, 34.0, 0.0)
    tool.invoke(f"arc:{b}:max")
    assert tool.cancel()
    assert tool.arc_choice == {} and tool.edge_clicks == {} and tool.actions() == []
