"""Tool state machines fed with synthetic 2D pointers (no Qt, no mouse)."""

from __future__ import annotations

import pytest

from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.tools import (
    ArcTool,
    CenterRectangleTool,
    CircleTool,
    DimensionTool,
    LineTool,
    Pointer,
    RectangleTool,
    SelectTool,
    edit_dimension,
    make_tool,
)
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

MM = 0.1  # mm per pixel; the snap/hit tolerance is 8 px = 0.8 mm


def P(x: float, y: float, **kw) -> Pointer:
    return Pointer((x, y), 8 * MM, MM, **kw)


def click(tool, x, y, **kw):
    pointer = P(x, y, **kw)
    tool.move(pointer)
    tool.press(pointer)
    tool.release(pointer)


def _ws() -> SketchWorkspace:
    return SketchWorkspace(Sketch(SketchPlane.named("front")))


def _types(ws):
    return [c.type for c in ws.sketch.constraints]


# -- line --------------------------------------------------------------------------------------


def test_line_tool_chains_segments_and_shares_the_joint_points():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 10, 10)
    assert tool.busy and not ws.sketch.lines
    click(tool, 40, 25)
    click(tool, 60, 5)
    assert len(ws.sketch.lines) == 2
    assert len(ws.sketch.points) == 3  # the joint is one point
    first, second = ws.sketch.lines
    assert first.p2 == second.p1
    assert tool.busy  # the chain continues


def test_line_tool_preview_follows_the_cursor_and_shows_axis_hints():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 0, 0)
    tool.move(P(30, 0.5))
    assert tool.preview() == [[(0, 0), (30, 0)]]
    assert tool.hint().kind == "horizontal"
    tool.move(P(0.4, 30))
    assert tool.hint().kind == "vertical"
    tool.move(P(20, 20))
    assert tool.hint() is None


def test_line_tool_snaps_to_existing_points_and_closing_the_loop_ends_the_chain():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 10, 10)
    click(tool, 50, 10)
    click(tool, 50, 40)
    tool.move(P(10.3, 10.2))
    assert tool.hint().kind == "point"
    click(tool, 10.3, 10.2)  # lands on the first point
    assert len(ws.sketch.lines) == 3
    assert not tool.busy
    assert len(ws.sketch.points) == 3
    assert sorted(_types(ws)) == ["horizontal", "vertical"]  # the closing diagonal needs none


def test_line_tool_double_click_and_escape_end_the_chain():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 0, 0)
    click(tool, 30, 20)
    click(tool, 50, 0)
    assert tool.busy
    tool.double_click(P(50, 0))
    assert not tool.busy and len(ws.sketch.lines) == 2
    click(tool, 0, 40)
    assert tool.cancel() and not tool.busy
    assert not tool.cancel()
    assert len(ws.sketch.lines) == 2


def test_line_tool_ignores_a_second_click_on_the_same_spot():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 5, 5)
    click(tool, 5.05, 5.05)
    assert not ws.sketch.lines and tool.busy


def test_press_drag_release_does_not_count_as_a_click():
    ws = _ws()
    tool = LineTool(ws)
    tool.press(P(0, 0))
    tool.drag(P(5, 5))
    tool.release(P(5, 5))
    assert not tool.busy


# -- rectangles, circle, arc ------------------------------------------------------------------------


def test_rectangle_tool_two_clicks():
    ws = _ws()
    tool = RectangleTool(ws)
    click(tool, 0, 0)
    tool.move(P(40, 20))
    assert tool.preview()[0][2] == (40, 20)
    click(tool, 40, 20)
    assert len(ws.sketch.lines) == 4 and not tool.busy
    assert sorted(_types(ws)) == ["horizontal", "horizontal", "vertical", "vertical"] or "coincident" in _types(ws)


def test_rectangle_tool_corner_on_origin_adds_coincident_with_the_fixed_origin():
    ws = _ws()
    tool = RectangleTool(ws)
    click(tool, 0.2, -0.3)  # inside the snap radius of the origin
    assert tool.hint().kind == "origin"
    click(tool, 40, 20)
    assert "coincident" in _types(ws) and "fixed" in _types(ws)
    assert ws.status_text() == "尚有 2 個自由度"


def test_degenerate_rectangle_reports_a_message_and_adds_nothing():
    ws = _ws()
    tool = RectangleTool(ws)
    click(tool, 0, 0)
    click(tool, 30, 0)  # zero height
    assert tool.message and not ws.sketch.entities
    assert not tool.busy


def test_center_rectangle_tool():
    ws = _ws()
    tool = CenterRectangleTool(ws)
    click(tool, 10, 10)
    tool.move(P(30, 25))
    assert tool.preview()[0][0] == (-10, -5)
    click(tool, 30, 25)
    xs = sorted(p.x for p in ws.sketch.points)
    assert xs[0] == pytest.approx(-10) and xs[-1] == pytest.approx(30)


def test_circle_tool_center_then_radius_point():
    ws = _ws()
    tool = CircleTool(ws)
    click(tool, 20, 20)
    tool.move(P(35, 20))
    circle, radius_line = tool.preview()
    assert radius_line == [(20, 20), (35, 20)] and len(circle) > 20
    click(tool, 35, 20)
    assert ws.sketch.circles[0].radius == pytest.approx(15)
    assert not tool.busy


def test_circle_tool_zero_radius_is_rejected():
    ws = _ws()
    tool = CircleTool(ws)
    click(tool, 20, 20)
    click(tool, 20, 20)
    assert tool.message and not ws.sketch.circles


def test_arc_tool_center_start_end():
    ws = _ws()
    tool = ArcTool(ws)
    click(tool, 0, 0)
    click(tool, 10, 0)
    tool.move(P(0, 12))
    assert tool.preview()[0][-1] == pytest.approx((0, 10))
    click(tool, 0, 12)
    arc = ws.sketch.arcs[0]
    assert (ws.sketch.get(arc.start).x, ws.sketch.get(arc.start).y) == (10, 0)
    assert ws.sketch.get(arc.end).y == pytest.approx(10)
    assert not tool.busy


def test_escape_cancels_each_drawing_tool():
    ws = _ws()
    for name in ("rectangle", "center_rectangle", "circle", "arc", "line"):
        tool = make_tool(name, ws, lambda spec, existing: None)
        click(tool, 3, 3)
        assert tool.cancel(), name
        assert tool.preview() == []
        assert not ws.sketch.entities


# -- select tool ----------------------------------------------------------------------------------


def _rect_ws():
    ws = _ws()
    ids = ws.sketch.add_rectangle(0, 0, 40, 20)
    ws.solve()
    return ws, ids


def test_select_click_ctrl_click_and_empty_click():
    ws, ids = _rect_ws()
    tool = SelectTool(ws)
    click(tool, 20, 0.2)
    assert ws.selection == [ids.bottom]
    click(tool, 40.1, 10, ctrl=True)
    assert ws.selection == [ids.bottom, ids.right]
    click(tool, 20, 0.2, ctrl=True)
    assert ws.selection == [ids.right]
    click(tool, 100, 100)
    assert ws.selection == []


def test_select_prefers_points_over_the_lines_through_them():
    ws, ids = _rect_ws()
    tool = SelectTool(ws)
    click(tool, 40.2, 0.1)
    assert ws.selection == [ids.p2]


def test_hover_highlights_without_selecting():
    ws, ids = _rect_ws()
    tool = SelectTool(ws)
    tool.move(P(20, 20.2))
    assert ws.hover == ids.top and ws.selection == []
    tool.move(P(80, 80))
    assert ws.hover is None


def test_select_tool_cancel_clears_the_selection_first():
    ws, ids = _rect_ws()
    tool = SelectTool(ws)
    click(tool, 20, 0.2)
    assert tool.cancel() and ws.selection == []
    assert not tool.cancel()


def test_drag_a_corner_with_the_selection_tool():
    ws, ids = _rect_ws()
    tool = SelectTool(ws, min_drag_interval=0.0)
    tool.press(P(40, 20))
    tool.drag(P(45, 25))
    tool.drag(P(60, 35))
    tool.release(P(60, 35))
    corner = ws.sketch.get(ids.p3)
    assert (corner.x, corner.y) == pytest.approx((60, 35), abs=1e-6)
    assert ws.undo()
    assert (ws.sketch.get(ids.p3).x, ws.sketch.get(ids.p3).y) == pytest.approx((40, 20))


def test_drag_a_line_moves_both_ends():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 20))
    start, end = ws.sketch.get(line).p1, ws.sketch.get(line).p2
    tool = SelectTool(ws, min_drag_interval=0.0)
    tool.press(P(15, 10))
    tool.drag(P(25, 10))
    tool.release(P(25, 10))
    assert (ws.sketch.get(start).x, ws.sketch.get(start).y) == pytest.approx((10, 0), abs=1e-6)
    assert (ws.sketch.get(end).x, ws.sketch.get(end).y) == pytest.approx((40, 20), abs=1e-6)


def test_drag_a_circle_edge_resizes_it_and_the_center_moves_it():
    ws = _ws()
    ws.add_circle((0, 0), 5)
    tool = SelectTool(ws, min_drag_interval=0.0)
    tool.press(P(5.1, 0))
    tool.drag(P(9, 0))
    tool.release(P(9, 0))
    assert ws.sketch.circles[0].radius == pytest.approx(9)
    center = ws.sketch.circles[0].center
    tool.press(P(0.1, 0.1))
    tool.drag(P(20, 10))
    tool.release(P(20, 10))
    assert (ws.sketch.get(center).x, ws.sketch.get(center).y) == pytest.approx((19.9, 9.9), abs=1e-6)


def test_drag_is_throttled_but_the_release_applies_the_last_position():
    ws, ids = _rect_ws()
    now = [0.0]
    tool = SelectTool(ws, min_drag_interval=1.0, clock=lambda: now[0])
    solves = []
    original = ws.drag
    ws.drag = lambda *a, **k: (solves.append(a), original(*a, **k))[1]  # type: ignore[method-assign]
    tool.press(P(40, 20))
    tool.drag(P(41, 21))
    now[0] = 0.1
    tool.drag(P(45, 25))
    now[0] = 0.2
    tool.drag(P(50, 30))
    assert len(solves) == 1
    tool.release(P(55, 33))
    assert len(solves) == 2
    corner = ws.sketch.get(ids.p3)
    assert (corner.x, corner.y) == pytest.approx((55, 33), abs=1e-6)


def test_escape_during_a_drag_restores_the_geometry():
    ws, ids = _rect_ws()
    tool = SelectTool(ws, min_drag_interval=0.0)
    tool.press(P(40, 20))
    tool.drag(P(50, 30))
    assert tool.cancel()
    corner = ws.sketch.get(ids.p3)
    assert (corner.x, corner.y) == pytest.approx((40, 20))


def test_double_click_on_a_dimension_label_asks_for_a_new_value():
    ws, ids = _rect_ws()
    asked = []
    tool = SelectTool(ws, lambda spec, existing: asked.append((spec.type, spec.value, existing)) or 55.0)
    ws.set_dimension("distance", (ids.p1, ids.p2), 40)
    label = next(label for label in ws.labels(MM) if label.is_dimension)
    tool.double_click(P(*label.position))
    assert asked == [("distance", pytest.approx(40), True)]
    assert ws.sketch.get(ids.p2).x == pytest.approx(55)


# -- dimension tool ---------------------------------------------------------------------------------


def _dim_tool(ws, answers):
    asked = []

    def ask(spec, existing):
        asked.append((spec.type, round(spec.value, 3), existing))
        return answers.pop(0) if answers else None

    return DimensionTool(ws, ask), asked


def test_dimension_a_line_length_places_on_an_empty_click():
    ws, ids = _rect_ws()
    tool, asked = _dim_tool(ws, [50.0])
    click(tool, 20, 0.2)
    assert tool.picked == [ids.bottom] and ws.selection == [ids.bottom]
    assert not asked
    click(tool, 20, -8)  # empty space
    assert asked == [("distance", 40.0, False)]
    assert ws.sketch.get(ids.p2).x == pytest.approx(50)
    assert not tool.busy and ws.selection == []


def test_dimension_a_circle_is_a_diameter_and_an_arc_a_radius():
    ws = _ws()
    ws.add_circle((0, 0), 5)
    arc = ws.add_arc((50, 0), (58, 0), (50, 9))
    tool, asked = _dim_tool(ws, [24.0, 12.0])
    click(tool, 5.1, 0)
    click(tool, 20, 20)  # empty space places it
    click(tool, 50 + 4, 8 * 0.5 * 1.7320508)  # on the arc at 60 degrees
    click(tool, 70, 20)
    assert asked == [("diameter", 10.0, False), ("radius", 8.0, False)]
    assert ws.sketch.circles[0].radius == pytest.approx(12)
    arc_entity = ws.sketch.get(arc)
    center = ws.sketch.get(arc_entity.center)
    start = ws.sketch.get(arc_entity.start)
    assert ((start.x - center.x) ** 2 + (start.y - center.y) ** 2) ** 0.5 == pytest.approx(12)


def test_dimension_two_points_is_a_distance():
    ws = _ws()
    ws.add_line((0, 0), (40, 10))
    ws.add_line((100, 100), (110, 130))
    tool, asked = _dim_tool(ws, [100.0])
    click(tool, 40, 10)  # end of the first line: a point
    click(tool, 110, 130)  # end of the second line: a point
    assert not asked and tool.picked
    click(tool, 80, 60)  # placed between them: the aligned distance
    assert asked[0][0] == "distance"
    assert ws.sketch.constraints[-1].type == "distance"
    assert ws.sketch.constraints[-1].value == 100.0


def test_dimension_two_non_parallel_lines_is_an_angle():
    ws = _ws()
    ws.add_line((0, 0), (40, 10))
    ws.add_line((100, 100), (110, 130))
    tool, asked = _dim_tool(ws, [45.0])
    click(tool, 20, 5)  # first line
    click(tool, 105, 115)  # second line
    click(tool, 122.7, 58.2)  # in the sector spanned by both line directions
    assert asked[0][0] == "angle"
    assert ws.sketch.constraints[-1].type == "angle"
    assert ws.sketch.constraints[-1].value == 45.0


def test_dimension_cancelled_prompt_adds_nothing_and_resets():
    ws, ids = _rect_ws()
    tool, asked = _dim_tool(ws, [None])
    click(tool, 20, 0.2)
    click(tool, 20, -8)
    assert asked and not any(c.type == "distance" for c in ws.sketch.constraints)
    assert not tool.busy


def test_dimension_of_an_existing_dimension_edits_it():
    ws, ids = _rect_ws()
    tool, asked = _dim_tool(ws, [50.0, 60.0])
    for _ in range(2):
        click(tool, 20, 0.2)
        click(tool, 20, -8)
    assert asked == [("distance", 40.0, False), ("distance", 50.0, True)]
    assert sum(1 for c in ws.sketch.constraints if c.type == "distance") == 1
    assert ws.sketch.get(ids.p2).x == pytest.approx(60)


def test_dimension_error_messages_are_surfaced_not_raised():
    ws = _ws()
    line = ws.add_line((0, 0), (40, 10))
    tool, _ = _dim_tool(ws, [5.0])
    start = ws.sketch.get(line).p1
    click(tool, 0, 0)  # the line's own end point
    click(tool, 20, 5)  # and its line: not measurable
    assert tool.message


def test_edit_dimension_helper():
    ws, ids = _rect_ws()
    ws.set_dimension("distance", (ids.p1, ids.p2), 40)
    constraint = next(c for c in ws.sketch.constraints if c.type == "distance")
    assert edit_dimension(ws, constraint.id, lambda spec, existing: 33.0)
    assert ws.sketch.get(ids.p2).x == pytest.approx(33)
    assert not edit_dimension(ws, constraint.id, lambda spec, existing: None)
    assert not edit_dimension(ws, "nope", lambda spec, existing: 1.0)
    assert not edit_dimension(ws, ws.sketch.constraints[0].id, lambda spec, existing: 1.0)  # not a dimension


def test_make_tool_knows_every_tool_and_rejects_others():
    ws = _ws()
    for name in ("select", "line", "rectangle", "center_rectangle", "circle", "arc", "dimension"):
        assert make_tool(name, ws, lambda s, e: None).name == name
    with pytest.raises(KeyError):
        make_tool("hyperbola", ws, lambda s, e: None)


def test_infer_dimension_rules():
    ws = _ws()
    ids = ws.sketch.add_rectangle(0, 0, 40, 20)
    sketch = ws.sketch
    assert dimensioning.infer_dimension(sketch, [ids.bottom]).type == "distance"
    assert dimensioning.infer_dimension(sketch, [ids.p1, ids.p3]).value == pytest.approx(44.72, abs=0.01)
    assert dimensioning.infer_dimension(sketch, [ids.bottom, ids.top]).type == "distance"  # parallel
    assert dimensioning.infer_dimension(sketch, [ids.bottom, ids.right]).type == "angle"
    assert dimensioning.infer_dimension(sketch, [ids.bottom, ids.right]).value == pytest.approx(90)
    spec = dimensioning.infer_dimension(sketch, [ids.p3, ids.bottom])  # point to line
    assert spec.refs == (ids.p3, ids.bottom) and spec.value == pytest.approx(20)
    with pytest.raises(dimensioning.DimensionError):
        dimensioning.infer_dimension(sketch, [ids.p1, ids.bottom])  # end point of that line
    with pytest.raises(dimensioning.DimensionError):
        dimensioning.infer_dimension(sketch, [ids.p1])
    with pytest.raises(dimensioning.DimensionError):
        dimensioning.infer_dimension(sketch, [ids.p1, ids.p2, ids.p3])
