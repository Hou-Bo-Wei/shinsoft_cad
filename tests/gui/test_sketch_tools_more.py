"""Wave E sketch tools fed with synthetic 2D pointers (no Qt window, no mouse)."""

from __future__ import annotations

import math

import pytest

from shincad.gui.sketch.geometry2d import Snap, snap_point
from shincad.gui.sketch.tools import LineTool, Pointer, SelectTool, make_tool
from shincad.gui.sketch.tools_edit import ConvertContext, ConvertItem
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.sketch import ops
from shincad.sketch.model import Arc, Circle, Line, Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import find_profiles
from shincad.sketch.solver import solve_sketch

MM = 0.1  # mm per pixel; the snap/hit tolerance is 8 px = 0.8 mm


def P(x: float, y: float, **kw) -> Pointer:
    return Pointer((x, y), 8 * MM, MM, **kw)


def click(tool, x, y, **kw):
    pointer = P(x, y, **kw)
    tool.move(pointer)
    tool.press(pointer)
    tool.release(pointer)


def drag(tool, *points):
    first = P(*points[0])
    tool.move(first)
    tool.press(first)
    for pt in points[1:]:
        tool.drag(P(*pt))
    tool.release(P(*points[-1]))


def _ws() -> SketchWorkspace:
    return SketchWorkspace(Sketch(SketchPlane.named("front")))


def _tool(name, ws, **kw):
    tool = make_tool(name, ws, lambda spec, existing: None, None, **kw)
    tool.begin()
    return tool


def _xy(ws, pid):
    return ops.xy(ws.sketch, pid)


def _types(ws):
    return [c.type for c in ws.sketch.constraints]


# -- snapping ---------------------------------------------------------------------------------------


def test_snap_point_offers_midpoints_and_edges_only_when_asked():
    sk = Sketch(SketchPlane.named("front"))
    sk.add_line_xy(0, 0, 20, 0)
    assert snap_point(sk, (10.2, 0.3), 1.0) is None
    mid = snap_point(sk, (10.2, 0.3), 1.0, midpoints=True, edges=True)
    assert mid.kind == "midpoint" and mid.xy == (10.0, 0.0)
    edge = snap_point(sk, (14.0, 0.4), 1.0, midpoints=True, edges=True)
    assert edge.kind == "edge" and edge.xy == pytest.approx((14.0, 0.0))
    assert snap_point(sk, (0.2, 0.2), 1.0, midpoints=True, edges=True).kind == "point"
    assert snap_point(sk, (14.0, 5.0), 1.0, midpoints=True, edges=True) is None


def test_drawing_from_a_midpoint_and_from_an_edge_adds_the_relations():
    ws = _ws()
    base = ws.add_line((0, 0), (20, 0))
    tool = make_tool("line", ws, lambda s, e: None)
    click(tool, 10.2, 0.3)  # the midpoint of the base line
    click(tool, 10.0, 15.0)
    tool.cancel()
    assert "midpoint" in _types(ws)
    line = ws.sketch.lines[-1]
    assert _xy(ws, line.p1) == pytest.approx((10, 0))
    click(tool, 14.0, 0.3)  # a spot on the edge
    click(tool, 14.0, 9.0)
    assert "point_on" in _types(ws)
    assert solve_sketch(ws.sketch, apply=False).status == "ok"


def test_a_rectangle_corner_on_an_edge_is_bound_to_it():
    ws = _ws()
    ws.add_line((0, 0), (40, 0))
    tool = make_tool("rectangle", ws, lambda s, e: None)
    click(tool, 25.0, 0.2)
    click(tool, 35.0, 10.0)
    assert any(c.type == "point_on" for c in ws.sketch.constraints)
    assert len(ws.sketch.lines) == 5


def test_grid_snap_rounds_free_positions():
    ws = _ws()
    ws.grid_snap = True
    ws.grid_spacing = 5.0
    tool = make_tool("line", ws, lambda s, e: None)
    click(tool, 11.9, 7.4)
    click(tool, 27.6, 22.6)
    line = ws.sketch.lines[0]
    assert _xy(ws, line.p1) == (10.0, 5.0) and _xy(ws, line.p2) == (30.0, 25.0)


# -- drawing tools ----------------------------------------------------------------------------------


def test_centerline_draws_construction_lines():
    ws = _ws()
    tool = make_tool("centerline", ws, lambda s, e: None)
    click(tool, 0, -10)
    click(tool, 0, 30)
    assert ws.sketch.lines[0].construction and "vertical" in _types(ws)


def test_point_tool_adds_a_point_and_reports_a_repeat():
    ws = _ws()
    tool = make_tool("point", ws, lambda s, e: None)
    click(tool, 12, 7)
    assert len(ws.sketch.points) == 1
    click(tool, 12.2, 7.1)
    assert len(ws.sketch.points) == 1 and tool.message


def test_three_point_arc_passes_through_the_third_click():
    ws = _ws()
    tool = make_tool("arc_3pt", ws, lambda s, e: None)
    click(tool, 10, 0)
    assert tool.preview()  # a rubber band
    click(tool, -10, 0)
    click(tool, 0, 10)
    (arc,) = ws.sketch.arcs
    assert _xy(ws, arc.center) == pytest.approx((0, 0), abs=1e-9)
    assert math.dist(_xy(ws, arc.start), (0, 0)) == pytest.approx(10.0)
    # counterclockwise from (10, 0) over the top to (-10, 0)
    assert _xy(ws, arc.start) == pytest.approx((10, 0)) and _xy(ws, arc.end) == pytest.approx((-10, 0))
    click(tool, 0, 0)
    click(tool, 5, 0)
    click(tool, 10, 0)
    assert tool.message  # collinear -> reported, nothing added
    assert len(ws.sketch.arcs) == 1


def test_three_point_arc_clockwise_choice():
    ws = _ws()
    tool = make_tool("arc_3pt", ws, lambda s, e: None)
    click(tool, 10, 0)
    click(tool, -10, 0)
    click(tool, 0, -10)  # below: stored from the end to the start
    (arc,) = ws.sketch.arcs
    assert _xy(ws, arc.start) == pytest.approx((-10, 0)) and _xy(ws, arc.end) == pytest.approx((10, 0))


def test_tangent_arc_starts_at_a_line_end_with_a_tangent_constraint():
    ws = _ws()
    line = ws.add_line((0, 0), (10, 0))
    tool = make_tool("arc_tangent", ws, lambda s, e: None)
    click(tool, 3, 3)  # not an end point
    assert tool.message and not ws.sketch.arcs
    click(tool, 10.1, 0.1)
    assert tool.busy
    tool.move(P(20, 10))
    assert tool.preview()
    click(tool, 20, 10)
    (arc,) = ws.sketch.arcs
    assert _xy(ws, arc.center) == pytest.approx((10, 10))
    assert "tangent" in _types(ws)
    assert solve_sketch(ws.sketch, apply=False).status == "ok"
    assert line in ws.sketch.entities


def test_perimeter_circle_through_three_points():
    ws = _ws()
    tool = make_tool("circle_3pt", ws, lambda s, e: None)
    click(tool, 10, 0)
    click(tool, 0, 10)
    click(tool, -10, 0)
    (circle,) = ws.sketch.circles
    assert circle.radius == pytest.approx(10.0) and _xy(ws, circle.center) == pytest.approx((0, 0), abs=1e-9)


def test_slot_tool_makes_a_closed_five_dof_profile():
    ws = _ws()
    tool = make_tool("slot", ws, lambda s, e: None)
    click(tool, 5, 0)
    click(tool, 35, 0)
    tool.move(P(20, 6))
    assert tool.preview() and tool.info()[0] == "寬 12.00"  # width = 2 * 6
    click(tool, 20, 6)
    assert len(ws.sketch.arcs) == 2
    assert len(list(find_profiles(ws.sketch).profiles)) == 1
    result = solve_sketch(ws.sketch, apply=False)
    assert result.status == "ok" and result.dof == 5
    radii = {round(math.dist(_xy(ws, a.center), _xy(ws, a.start)), 6) for a in ws.sketch.arcs}
    assert radii == {6.0}


def test_polygon_tool_options_and_shape():
    ws = _ws()
    tool = make_tool("polygon", ws, lambda s, e: None)
    tool.set_option("sides", 5)
    with pytest.raises(ValueError):
        tool.set_option("circle", "nonsense")
    click(tool, 0, 0)
    click(tool, 10, 0)
    assert len(ws.sketch.lines) == 5
    assert len(list(find_profiles(ws.sketch).profiles)) == 1
    tool.set_option("circle", "inner")
    tool.set_option("sides", 6)
    click(tool, 50, 0)
    tool.move(P(60, 0))
    assert tool.preview()
    click(tool, 60, 0)
    assert len([l for l in ws.sketch.lines if not l.construction]) == 11


def test_three_point_rectangle_and_parallelogram_tools():
    ws = _ws()
    tool = make_tool("rect_3pt", ws, lambda s, e: None)
    click(tool, 0, 0)
    click(tool, 10, 10)
    tool.move(P(-4, 14))
    assert tool.preview()
    click(tool, -4, 14)
    assert len(ws.sketch.lines) == 4 and _types(ws).count("perpendicular") == 3
    ws2 = _ws()
    para = make_tool("parallelogram", ws2, lambda s, e: None)
    click(para, 0, 0)
    click(para, 10, 0)
    click(para, 14, 6)
    assert len(ws2.sketch.lines) == 4 and _types(ws2).count("parallel") == 2


# -- trim and extend --------------------------------------------------------------------------------


def _frame_ws():
    ws = _ws()
    ids = ws.sketch.add_rectangle(0, 0, 40, 20)
    ws.sketch.add_circle_xy(40, 10, 12)
    return ws, ids


def test_trim_tool_click_removes_the_segment_under_the_pointer():
    ws = _ws()
    h = ws.add_line((-10, 0), (10, 0))
    ws.add_line((0, -10), (0, 10))
    tool = make_tool("trim", ws, lambda s, e: None)
    tool.move(P(6, 0))
    assert tool.preview()  # the part that would go
    click(tool, 6, 0)
    assert len(ws.sketch.lines) == 2
    assert all(_xy(ws, p)[0] <= 1e-9 for p in (ws.sketch.get(h).p1, ws.sketch.get(h).p2))


def test_power_trim_drag_cuts_every_crossed_segment_in_one_undo_step():
    ws = _ws()
    ws.add_line((-20, 0), (20, 0))
    ws.add_line((-5, -10), (-5, 10))
    ws.add_line((5, -10), (5, 10))
    undo_before = len(ws._undo)
    tool = make_tool("trim", ws, lambda s, e: None)
    # up across the long line, over both verticals, down across the long line again
    drag(tool, (-8, -3), (-8, 3), (8, 3), (8, -3))
    assert len(ws._undo) == undo_before + 1
    horizontals = [l for l in ws.sketch.lines if abs(_xy(ws, l.p1)[1]) < 1e-9 and abs(_xy(ws, l.p2)[1]) < 1e-9]
    assert [sorted(_xy(ws, p)[0] for p in (l.p1, l.p2)) for l in horizontals] == [[pytest.approx(-5), pytest.approx(5)]]
    verticals = [l for l in ws.sketch.lines if l not in horizontals]
    assert all(max(_xy(ws, p)[1] for p in (l.p1, l.p2)) == pytest.approx(0) for l in verticals)
    assert ws.undo() and len(ws.sketch.lines) == 3


def test_power_trim_reports_a_path_that_touches_nothing():
    ws = _ws()
    ws.add_line((0, 0), (10, 0))
    tool = make_tool("trim", ws, lambda s, e: None)
    drag(tool, (0, 5), (10, 5))
    assert tool.message


def test_trim_corner_mode_meets_two_lines():
    ws = _ws()
    a = ws.add_line((0, 0), (8, 0))
    b = ws.add_line((12, 4), (12, 20))
    tool = make_tool("trim", ws, lambda s, e: None)
    tool.set_option("mode", "corner")
    click(tool, 2, 0)
    assert tool.highlight() == [a]
    click(tool, 12, 15)
    assert _xy(ws, ws.sketch.get(a).p2) == pytest.approx((12, 0))
    assert ws.sketch.get(a).p2 == ws.sketch.get(b).p1


def test_extend_tool_stretches_a_line_to_the_wall():
    ws = _ws()
    ws.add_line((20, -10), (20, 10))
    line = ws.add_line((0, 0), (10, 0))
    tool = make_tool("extend", ws, lambda s, e: None)
    tool.move(P(9, 0))
    assert tool.preview()
    click(tool, 9, 0)
    assert _xy(ws, ws.sketch.get(line).p2) == pytest.approx((20, 0))
    click(tool, 1, 0)  # the other end has nothing to meet
    assert tool.message


# -- fillet and chamfer -----------------------------------------------------------------------------


def test_fillet_tool_on_a_corner_and_on_two_lines():
    ws = _ws()
    ids = ws.sketch.add_rectangle(0, 0, 30, 20)
    tool = make_tool("fillet_sketch", ws, lambda s, e: None)
    tool.set_option("radius", 4.0)
    tool.move(P(0.2, 0.1))
    assert tool.preview()
    click(tool, 0.2, 0.1)
    assert len(ws.sketch.arcs) == 1
    # two lines meeting at the top-right corner
    click(tool, 30, 12)
    click(tool, 22, 20)
    assert len(ws.sketch.arcs) == 2
    assert len(list(find_profiles(ws.sketch).profiles)) == 1
    click(tool, 15, 0)
    click(tool, 15, 20)  # two parallel lines have no common corner
    assert tool.message and len(ws.sketch.arcs) == 2
    assert ids.p1 not in ws.sketch.entities


def test_fillet_too_big_reports_an_error_and_changes_nothing():
    ws = _ws()
    ws.sketch.add_rectangle(0, 0, 10, 10)
    tool = make_tool("fillet_sketch", ws, lambda s, e: None)
    tool.set_option("radius", 50.0)
    click(tool, 0, 0)
    assert "最大" in tool.message and not ws.sketch.arcs


def test_chamfer_tool_modes():
    ws = _ws()
    ws.sketch.add_rectangle(0, 0, 30, 20)
    tool = make_tool("chamfer_sketch", ws, lambda s, e: None)
    tool.set_option("distance", 4.0)
    click(tool, 0, 0)
    assert len([l for l in ws.sketch.lines if not l.construction]) == 5
    tool.set_option("equal", False)
    tool.set_option("distance2", 6.0)
    click(tool, 30, 0)
    tool.set_option("mode", "angle")
    tool.set_option("angle", 30.0)
    click(tool, 30, 20)
    assert len(ws.sketch.lines) == 7
    assert len(list(find_profiles(ws.sketch).profiles)) == 1


# -- offset -----------------------------------------------------------------------------------------


def test_offset_tool_whole_chain_three_millimetres_inside():
    ws = _ws()
    ws.sketch.add_rectangle(0, 0, 40, 20)
    tool = make_tool("offset", ws, lambda s, e: None)
    assert tool.set_option("distance", 3.0) is None
    click(tool, 20, 0)  # one edge: the chain option takes all four
    assert len(tool.highlight()) == 4
    tool.move(P(20, 10))
    assert len(tool.preview()) == 4
    click(tool, 20, 10)
    assert len(ws.sketch.lines) == 8 and not tool.highlight()
    xs = sorted({round(_xy(ws, p.id)[0], 6) for p in ws.sketch.points})
    assert xs == [0.0, 3.0, 37.0, 40.0]
    tool.set_option("chain", False)
    click(tool, 20, 0)
    assert len(tool.highlight()) == 1
    tool.cancel()
    assert not tool.highlight()


def test_offset_tool_takes_the_current_selection_and_reverses():
    ws = _ws()
    ids = ws.sketch.add_rectangle(0, 0, 10, 10)
    ws.selection = [ids.bottom, ids.right, ids.top, ids.left]
    tool = _tool("offset", ws)
    assert len(tool.highlight()) == 4 and not ws.selection
    tool.set_option("distance", 2.0)
    tool.set_option("reverse", True)
    click(tool, 5, 5)  # inside, reversed -> outward
    assert {-2.0, 12.0} <= {round(c, 6) for p in ws.sketch.points for c in _xy(ws, p.id)}


def test_offset_error_is_reported():
    ws = _ws()
    ci = ws.sketch.add_circle_xy(0, 0, 5)[0]
    tool = make_tool("offset", ws, lambda s, e: None)
    tool.set_option("distance", 8.0)
    click(tool, 5, 0)
    click(tool, 0, 0)  # inside: too big
    assert tool.message and len(ws.sketch.circles) == 1
    assert ci in ws.sketch.entities


# -- mirror, patterns, transforms ------------------------------------------------------------------


def test_mirror_tool_pick_entities_then_axis():
    ws = _ws()
    axis = ws.add_line((0, -30), (0, 30))
    ws.set_construction  # noqa: B018  (the API exists)
    ws.sketch.set_construction(axis, True)
    tri = [ws.add_line((5, 0), (15, 0)), ws.add_line((15, 0), (5, 10))]
    tool = make_tool("mirror_sketch", ws, lambda s, e: None)
    assert not tool.actions()
    click(tool, 10, 0)
    click(tool, 11, 5)
    assert set(tool.highlight()) == set(tri) and ("next", "下一步：選擇鏡射軸") in tool.actions()
    tool.invoke("next")
    click(tool, 10, 0)  # not an axis: it is in the set
    assert tool.message
    tool.move(P(0, 20))
    assert tool.preview()
    click(tool, 0, 20)
    assert len(ws.sketch.lines) == 5 and "symmetric" in _types(ws)
    assert tool.phase == "pick" and not tool.working


def test_mirror_with_a_preselected_centerline_applies_immediately():
    ws = _ws()
    axis = ws.add_line((0, -30), (0, 30))
    ws.sketch.set_construction(axis, True)
    line = ws.add_line((5, 0), (15, 5))
    ws.selection = [line, axis]
    tool = _tool("mirror_sketch", ws)
    assert tool.finished and len(ws.sketch.lines) == 3


def test_linear_pattern_tool_applies_with_its_options():
    ws = _ws()
    ci = ws.sketch.add_circle_xy(0, 0, 2)[0]
    tool = make_tool("pattern_linear_sketch", ws, lambda s, e: None)
    assert not tool.actions()
    click(tool, 2, 0)
    assert tool.working == [ci] and tool.actions() == [("apply", "套用")]
    tool.set_option("count", 4)
    tool.set_option("spacing", 8.0)
    assert tool.preview()
    tool.invoke("apply")
    assert sorted(_xy(ws, c.center)[0] for c in ws.sketch.circles) == [0, 8, 16, 24]
    tool.invoke("apply")
    assert tool.message  # nothing selected any more


def test_circular_pattern_five_circles_about_the_origin():
    ws = _ws()
    ws.sketch.add_circle_xy(10, 0, 1.5)
    tool = make_tool("pattern_circular_sketch", ws, lambda s, e: None)
    click(tool, 11.5, 0)  # on the circle edge
    tool.set_option("count", 5)
    tool.invoke("apply")
    assert len(ws.sketch.circles) == 5
    angles = sorted(round(math.degrees(math.atan2(*reversed(_xy(ws, c.center)))) % 360, 6) for c in ws.sketch.circles)
    assert angles == [0, 72, 144, 216, 288]


def test_circular_pattern_centre_can_be_a_clicked_point():
    ws = _ws()
    ws.sketch.add_circle_xy(10, 0, 1)
    centre_pt = ws.sketch.add_point(0, 10)
    tool = make_tool("pattern_circular_sketch", ws, lambda s, e: None)
    click(tool, 11, 0)
    click(tool, 0, 10)  # a point: becomes the centre
    assert tool.center == (0, 10)
    tool.set_option("count", 2)
    tool.invoke("apply")
    assert any(_xy(ws, c.center) == pytest.approx((-10, 20)) for c in ws.sketch.circles)
    assert centre_pt in ws.sketch.entities


def test_move_tool_with_clicks_and_with_typed_values():
    ws = _ws()
    ci = ws.sketch.add_circle_xy(0, 0, 2)[0]
    tool = make_tool("move_entities", ws, lambda s, e: None)
    click(tool, 2, 0)
    tool.invoke("next")
    click(tool, 0, 0)  # base point: the origin (a virtual snap)
    tool.move(P(10, 5))
    assert tool.preview()
    click(tool, 10, 5)
    assert _xy(ws, ws.sketch.get(ci).center) == pytest.approx((10, 5))
    click(tool, 12, 5)
    tool.set_option("dx", 1.0)
    tool.set_option("dy", -1.0)
    tool.invoke("apply")
    assert _xy(ws, ws.sketch.get(ci).center) == pytest.approx((11, 4))


def test_copy_rotate_and_scale_tools():
    ws = _ws()
    ci = ws.sketch.add_circle_xy(10, 0, 1)[0]
    copy = make_tool("copy_entities", ws, lambda s, e: None)
    click(copy, 11, 0)
    copy.invoke("next")
    click(copy, 10, 0)
    click(copy, 10, 10)
    assert len(ws.sketch.circles) == 2
    ws2 = _ws()
    ws2.sketch.add_circle_xy(10, 0, 1)
    rot = make_tool("rotate_entities", ws2, lambda s, e: None)
    click(rot, 11, 0)
    rot.invoke("next")
    click(rot, 0, 0)  # centre
    rot.set_option("angle", 90.0)
    assert rot.preview()
    rot.invoke("apply")
    assert _xy(ws2, ws2.sketch.circles[0].center) == pytest.approx((0, 10), abs=1e-9)
    ws3 = _ws()
    ws3.sketch.add_circle_xy(10, 0, 1)
    sc = make_tool("scale_entities", ws3, lambda s, e: None)
    click(sc, 11, 0)
    sc.invoke("next")
    click(sc, 0, 0)
    sc.set_option("factor", 2.0)
    sc.set_option("copy", True)
    sc.invoke("apply")
    assert sorted(c.radius for c in ws3.sketch.circles) == [1.0, 2.0]
    assert ci in ws.sketch.entities


# -- convert entities --------------------------------------------------------------------------------


def test_convert_tool_picks_projected_model_edges():
    items = [
        ConvertItem("e1", "邊 1", (("line", (0, 0), (10, 0)),), ((0, 0), (10, 0))),
        ConvertItem("e2", "邊 2", (("line", (10, 0), (10, 8)),), ((10, 0), (10, 8))),
        ConvertItem("e3", "圓", (("circle", (4, 4), 1.0),), ((5, 4), (4, 5), (3, 4), (4, 3), (5, 4))),
    ]
    selected: list[str] = ["e3"]
    context = ConvertContext(items=lambda: items, selected_keys=lambda: list(selected), face_keys=lambda: ["e1", "e2"])
    ws = _ws()
    tool = _tool("convert_entities", ws, context=context)
    assert tool.chosen == ["e3"]  # the 3D selection is taken on activation
    tool.move(P(5, 0.2))
    assert len(tool.preview()) == 2
    click(tool, 5, 0.2)
    assert tool.chosen == ["e3", "e1"]
    click(tool, 5, 0.2)
    assert tool.chosen == ["e3"]
    tool.invoke("face")
    assert tool.chosen == ["e3", "e1", "e2"]
    assert any(k == "apply" for k, _ in tool.actions())
    tool.invoke("apply")
    assert len(ws.sketch.lines) == 2 and len(ws.sketch.circles) == 1
    assert _types(ws).count("fixed") >= 3
    assert not tool.chosen
    assert not tool.apply() and tool.message


def test_convert_tool_without_a_model_says_so():
    ws = _ws()
    tool = _tool("convert_entities", ws)
    assert [k for k, _ in tool.actions()] == []
    click(tool, 3, 3)
    assert not tool.apply()


# -- selection box ---------------------------------------------------------------------------------------


def test_box_select_window_and_crossing():
    ws = _ws()
    inside = ws.add_line((2, 2), (8, 2))
    crossing = ws.add_line((5, 5), (20, 5))
    outside = ws.add_line((30, 30), (40, 30))
    tool = SelectTool(ws)
    drag(tool, (0, 0), (10, 10))  # left to right, nothing under the press
    assert tool.box is None  # finished
    assert ws.selection == [inside]
    drag(tool, (10, 10), (0, 0))  # right to left: crossing
    assert set(ws.selection) >= {inside, crossing} and outside not in ws.selection
    drag(tool, (50, 50), (45, 45))
    assert ws.selection == []


def test_box_select_preview_and_ctrl_adds():
    ws = _ws()
    a = ws.add_line((2, 2), (8, 2))
    b = ws.add_line((22, 2), (28, 2))
    tool = SelectTool(ws)
    p0 = P(0, 0)
    tool.press(p0)
    tool.drag(P(10, 10))
    assert tool.preview()
    tool.release(P(10, 10))
    ws.selection = [a]
    tool.press(P(20, 0))
    tool.drag(P(30, 10))
    tool.release(P(30, 10, ctrl=True))
    assert set(ws.selection) == {a, b}
    tool.press(P(100, 100))
    tool.drag(P(110, 110))
    assert tool.cancel() and tool.box is None
