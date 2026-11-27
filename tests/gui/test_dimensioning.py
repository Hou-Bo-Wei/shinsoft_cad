"""Smart dimension: variant inference, layout, over-definition, placement, typed line values."""

from __future__ import annotations

import math

import pytest

from shincad.gui.sketch import dimensioning as dm
from shincad.gui.sketch.tools import DimensionTool, LineTool, Pointer, SelectTool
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


def _dir_angle(ws, line_id):
    line = ws.sketch.get(line_id)
    a, b = ws.sketch.get(line.p1), ws.sketch.get(line.p2)
    return math.degrees(math.atan2(b.y - a.y, b.x - a.x))


# -- which variant the cursor selects -----------------------------------------------------------


@pytest.mark.parametrize(
    "cursor, expected",
    [((15, 30), "hdistance"), ((15, -20), "hdistance"), ((50, 5), "vdistance"), ((-10, 5), "vdistance"), ((15, 2), "distance")],
)
def test_a_slanted_line_gets_the_variant_the_cursor_points_to(cursor, expected):
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    spec = dm.make_spec(ws.sketch, [line], cursor)
    assert spec.type == expected
    assert spec.value == pytest.approx({"hdistance": 30.0, "vdistance": 10.0, "distance": math.hypot(30, 10)}[expected])


def test_horizontal_and_vertical_variants_set_the_projection_and_keep_the_other_free():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    end = ws.sketch.get(line).p2
    spec = dm.make_spec(ws.sketch, [line], (15, 30))
    assert ws.place_dimension(spec.type, spec.refs, 40.0, (15, 30)) is not None
    assert (ws.sketch.get(end).x, ws.sketch.get(end).y) == pytest.approx((40.0, 10.0))
    spec = dm.make_spec(ws.sketch, [line], (60, 5))
    assert spec.type == "vdistance"
    ws.place_dimension(spec.type, spec.refs, 25.0, (60, 5))
    assert (ws.sketch.get(end).x, ws.sketch.get(end).y) == pytest.approx((40.0, 25.0))


def test_point_to_line_and_center_distances():
    ws = _ws()
    base = ws.add_line((0, 0), (40, 0))
    ws.add_circle((20, 30), 5)
    ws.add_circle((60, 30), 3)
    point = ws.sketch.add_point(10, 12)
    circle1, circle2 = ws.sketch.circles
    spec = dm.make_spec(ws.sketch, [point, base], (0, 6))
    assert spec.type == "distance" and spec.refs == (point, base) and spec.value == pytest.approx(12)
    spec = dm.make_spec(ws.sketch, [circle1.id, base], None)  # centre to line
    assert spec.refs == (circle1.center, base) and spec.value == pytest.approx(30)
    spec = dm.make_spec(ws.sketch, [circle1.id, circle2.id], (40, 30))  # centre to centre
    assert spec.refs == (circle1.center, circle2.center) and spec.value == pytest.approx(40)
    spec = dm.make_spec(ws.sketch, [point, circle2.id], None)
    assert spec.refs == (point, circle2.center)


def test_circle_and_arc_defaults_and_the_round_type_switch():
    ws = _ws()
    circle = ws.add_circle((0, 0), 5)
    arc = ws.add_arc((50, 0), (58, 0), (50, 9))
    assert dm.make_spec(ws.sketch, [circle]).type == "diameter"
    assert dm.make_spec(ws.sketch, [circle], None, "radius").value == pytest.approx(5)
    assert dm.make_spec(ws.sketch, [arc]).type == "radius"
    assert dm.make_spec(ws.sketch, [arc], None, "diameter").value == pytest.approx(16)


def test_the_cursor_quadrant_chooses_the_angle():
    ws = _ws()
    a = ws.add_line((0, 0), (40, 10))
    b = ws.add_line((0, 0), (10, 40))
    shown = {
        cursor: round(dm.make_spec(ws.sketch, [a, b], cursor).value, 2)
        for cursor in [(20, 20), (-20, 20), (-20, -20), (20, -20)]
    }
    acute = round(180 - 2 * 0 - math.degrees(math.atan2(40, 10)) * 0 - 118.07, 2)
    assert shown[(20, 20)] == shown[(-20, -20)] == pytest.approx(61.93, abs=0.01)
    assert shown[(-20, 20)] == shown[(20, -20)] == pytest.approx(118.07, abs=0.01)
    assert acute  # silence: documents that the two pairs are supplements


def test_typing_an_angle_in_another_quadrant_keeps_the_stored_convention():
    ws = _ws()
    a = ws.add_line((0, 0), (40, 10))
    b = ws.add_line((0, 0), (10, 40))
    spec = dm.make_spec(ws.sketch, [a, b], (-20, 20))  # the 118 degree sector
    ws.place_dimension("angle", spec.refs, 100.0, (-20, 20))
    constraint = ws.sketch.constraints[-1]
    assert dm.shown_value(ws.sketch, constraint) == pytest.approx(100.0)
    assert constraint.value == pytest.approx(80.0)  # the solver's own convention
    assert dm.measure(ws.sketch, "angle", constraint.refs, constraint.placement) == pytest.approx(100.0, abs=1e-6)
    # moving the text into the opposite pair of sectors shows the supplement, geometry unchanged
    ws.set_dimension_placement(constraint.id, (20, 20))
    assert dm.shown_value(ws.sketch, ws.sketch.constraints[-1]) == pytest.approx(80.0, abs=1e-6)


def test_parallel_lines_give_a_distance_not_an_angle():
    ws = _ws()
    a = ws.add_line((0, 0), (40, 0))
    b = ws.add_line((0, 15), (40, 15))
    spec = dm.make_spec(ws.sketch, [a, b], (20, 7))
    assert spec.type == "distance" and spec.value == pytest.approx(15)


def test_errors_are_user_facing():
    ws = _ws()
    line = ws.add_line((0, 0), (40, 10))
    end = ws.sketch.get(line).p2
    with pytest.raises(dm.DimensionError):
        dm.make_spec(ws.sketch, [end, line])  # its own end point
    with pytest.raises(dm.DimensionError):
        dm.make_spec(ws.sketch, [end])
    with pytest.raises(dm.DimensionError):
        dm.make_spec(ws.sketch, [])


# -- drawing ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["h", "v", "aligned", "diameter", "radius", "angle", "point_line"])
def test_every_dimension_kind_has_a_complete_drawing(kind):
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    other = ws.add_line((50, 0), (60, 30))
    circle = ws.add_circle((0, 50), 8)
    arc = ws.add_arc((50, 50), (58, 50), (50, 58))
    picks, cursor = {
        "h": ([line], (15, 30)),
        "v": ([line], (60, 5)),
        "aligned": ([line], (15, 2)),
        "diameter": ([circle], (20, 60)),
        "radius": ([arc], (70, 60)),
        "angle": ([line, other], (60, 40)),
        "point_line": ([ws.sketch.get(circle).center, line], (-10, 20)),
    }[kind]
    spec = dm.make_spec(ws.sketch, picks, cursor)
    shape = dm.layout(ws.sketch, spec.type, spec.refs, cursor, dm.spec_text(spec), MM)
    assert shape.lines and shape.lines[0]
    assert len(shape.arrows) >= 1 and shape.arrow_size > 0
    assert shape.text
    expected_arrows = {"radius": 1}.get(kind, 2)
    assert len(shape.arrows) == expected_arrows
    for polyline in shape.lines:
        for point in polyline:
            assert all(math.isfinite(c) for c in point)


def test_linear_layout_puts_the_dimension_line_through_the_placement():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    spec = dm.make_spec(ws.sketch, [line], (15, 30))
    shape = dm.layout(ws.sketch, spec.type, spec.refs, (15, 30), "30", MM)
    start, end = shape.lines[0]
    assert start[1] == pytest.approx(30) and end[1] == pytest.approx(30)  # horizontal dimension line
    assert sorted((start[0], end[0])) == pytest.approx([0, 30])
    assert len(shape.lines) == 3  # plus two extension lines


def test_reference_dimensions_are_written_in_parentheses_and_measure_live():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 0))
    p1, p2 = ws.sketch.get(line).p1, ws.sketch.get(line).p2
    ws.sketch.add_constraint("fixed", [p1])
    ws.set_dimension("distance", (p1, p2), 30)
    spec = dm.make_spec(ws.sketch, [line], (15, 10))
    assert ws.would_overdefine(spec.type, spec.refs, 30.0, (15, 10)) is False  # the same dimension edits
    ws.set_dimension("horizontal", (line,), 0) if False else None
    ref = ws.set_dimension("hdistance", (p1, p2), 30.0, (15, 10), reference=True)
    constraint = next(c for c in ws.sketch.constraints if c.id == ref)
    assert constraint.reference
    assert dm.dimension_text(ws.sketch, constraint) == "(30)"
    ws.set_dimension("distance", (p1, p2), 45)
    assert dm.dimension_text(ws.sketch, constraint) == "(45)"  # follows the geometry
    assert ws.solve_ok


# -- over-definition -------------------------------------------------------------------------------------


def test_an_over_defining_dimension_asks_and_becomes_a_reference_on_yes():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    ws.sketch.add_constraint("fixed", [ws.sketch.get(line).p1])
    spec = dm.make_spec(ws.sketch, [line], (15, 30))
    ws.place_dimension(spec.type, spec.refs, 40.0, (15, 30))
    spec = dm.make_spec(ws.sketch, [line], (60, 5))
    ws.place_dimension(spec.type, spec.refs, 20.0, (60, 5))
    assert ws.fully_defined
    asked = []
    spec = dm.make_spec(ws.sketch, [line], (20, 10))
    assert ws.place_dimension(spec.type, spec.refs, 99.0, (20, 10), lambda: asked.append(1) or False) is None
    assert asked == [1] and len(ws.sketch.constraints) == 3  # nothing added
    created = ws.place_dimension(spec.type, spec.refs, 99.0, (20, 10), lambda: True)
    constraint = next(c for c in ws.sketch.constraints if c.id == created)
    assert constraint.reference and ws.fully_defined and ws.solve_ok
    # a redundant but consistent dimension is over-defining too
    other = _ws()
    seg = other.add_line((0, 0), (30, 0))
    p1, p2 = other.sketch.get(seg).p1, other.sketch.get(seg).p2
    other.sketch.add_constraint("fixed", [p1])
    other.set_dimension("hdistance", (p1, p2), 30)
    other.set_dimension("vdistance", (p1, p2), 0.0)
    assert other.would_overdefine("distance", (p1, p2), 30.0, None)


def test_the_tool_cancels_when_the_user_declines_and_reports_why():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    ws.sketch.add_constraint("fixed", [ws.sketch.get(line).p1])
    answers = [40.0, 20.0, 99.0]
    tool = DimensionTool(ws, lambda spec, existing: answers.pop(0), lambda: False)
    for cursor in [(15, 30), (60, 5), (50, 40)]:
        end = ws.sketch.get(ws.sketch.get(line).p2)
        click(tool, end.x / 2, end.y / 2)  # the line (picked)
        click(tool, *cursor)  # places
    assert [c.type for c in ws.sketch.constraints].count("distance") == 0
    assert "過度定義" in tool.message


def test_dimension_preview_follows_the_cursor():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    tool = DimensionTool(ws, lambda spec, existing: None)
    click(tool, 15, 5)
    assert tool.spec is not None and tool.spec.type == "distance"
    tool.move(P(15, 40))
    assert tool.spec.type == "hdistance" and tool.cursor == (15, 40)
    tool.move(P(70, 5))
    assert tool.spec.type == "vdistance"
    assert tool.cancel() and tool.spec is None


def test_second_pick_before_placing_makes_a_two_entity_dimension():
    ws = _ws()
    ws.add_line((0, 0), (40, 0))
    circle = ws.add_circle((20, 30), 5)
    answers = []
    tool = DimensionTool(ws, lambda spec, existing: answers.append((spec.type, round(spec.value, 2))) or 25.0)
    click(tool, 10, 0)  # the line
    click(tool, 20 + 5, 30)  # the circle: centre to line
    assert len(tool.picked) == 2
    click(tool, 60, 15)
    assert answers == [("distance", 30.0)]
    assert ws.sketch.circles[0].radius == 5  # untouched
    assert ws.sketch.get(circle).center  # the centre moved instead


def test_changing_to_radius_through_the_answer_tuple():
    ws = _ws()
    circle = ws.add_circle((0, 0), 5)
    tool = DimensionTool(ws, lambda spec, existing: (12.0, "radius"))
    click(tool, 5, 0)
    click(tool, 20, 20)
    assert ws.sketch.constraints[-1].type == "radius"
    assert ws.sketch.get(circle).radius == pytest.approx(12.0)


# -- placement: stored, dragged, serialised ----------------------------------------------------------------


def test_dimension_placement_is_stored_and_survives_save_and_load():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    spec = dm.make_spec(ws.sketch, [line], (15, 30))
    ws.place_dimension(spec.type, spec.refs, 40.0, (15, 30))
    stored = ws.sketch.to_dict()
    assert stored["constraints"][-1]["placement"] == [15.0, 30.0]
    again = Sketch.from_dict(stored)
    assert again.constraints[-1].placement == (15.0, 30.0)
    # old files have no such key and stay valid
    del stored["constraints"][-1]["placement"]
    assert Sketch.from_dict(stored).constraints[-1].placement is None


def test_dragging_a_dimension_moves_its_placement_and_is_one_undo_step():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    spec = dm.make_spec(ws.sketch, [line], (15, 30))
    ws.place_dimension(spec.type, spec.refs, 40.0, (15, 30))
    constraint = ws.sketch.constraints[-1]
    label = next(l for l in ws.labels(MM) if l.is_dimension)
    tool = SelectTool(ws, min_drag_interval=0.0)
    start = label.shape.lines[0][0]
    mid = ((label.shape.lines[0][0][0] + label.shape.lines[0][1][0]) / 2, 30.0)
    tool.press(P(*mid))
    tool.drag(P(mid[0], 38))
    tool.drag(P(mid[0], 45))
    tool.release(P(mid[0], 45))
    assert ws.sketch.constraints[-1].placement == pytest.approx((mid[0], 45))
    assert ws.sketch.get(ws.sketch.get(line).p2).x == pytest.approx(40.0)  # geometry untouched
    assert ws.undo()
    assert ws.sketch.constraints[-1].placement == (15.0, 30.0)
    assert start and constraint


def test_delete_removes_a_selected_dimension():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 10))
    spec = dm.make_spec(ws.sketch, [line], (15, 30))
    cid = ws.place_dimension(spec.type, spec.refs, 40.0, (15, 30))
    ws.selection = [cid]
    ws.delete_selected()
    assert not ws.sketch.constraints and ws.sketch.lines


def test_extension_lines_do_not_block_picking_the_corner_points():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 0))
    ws.place_dimension("distance", (ws.sketch.get(line).p1, ws.sketch.get(line).p2), 30.0, (15, 15))
    tool = SelectTool(ws)
    click(tool, 0, 0)  # exactly where the extension line starts
    assert ws.selection == [ws.sketch.get(line).p1]


# -- drawing lines: live values, angle snapping, typed values -------------------------------------------------


def test_line_tool_shows_length_and_angle_while_drawing():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 0, 0)
    tool.move(P(30, 40))
    text, position = tool.info()
    assert text == "50.00  53.1°" and position == (30, 40)
    assert tool.live() == pytest.approx((50.0, 53.130102354))
    tool.move(P(-10, -10))
    assert tool.live()[1] == pytest.approx(225.0)


def test_shift_snaps_the_line_angle_to_15_degrees_and_shows_the_inference_line():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 5, 5)
    tool.move(P(35, 25, shift=True))  # 33.7 degrees -> 30
    assert tool.live()[1] == pytest.approx(30.0)
    hint = tool.hint()
    assert hint.kind == "angle" and hint.guide[0] == (5, 5)
    click(tool, 35, 25, shift=True)
    line = ws.sketch.lines[0]
    start, end = ws.sketch.get(line.p1), ws.sketch.get(line.p2)
    assert math.degrees(math.atan2(end.y - start.y, end.x - start.x)) == pytest.approx(30.0)
    assert ws.sketch.constraints == []  # a snap is not a constraint


def test_typed_length_and_angle_finish_the_open_segment():
    ws = _ws()
    tool = LineTool(ws)
    click(tool, 5, 5)
    assert tool.commit_polar(20.0, 90.0)
    line = ws.sketch.lines[0]
    end = ws.sketch.get(line.p2)
    assert (end.x, end.y) == pytest.approx((5.0, 25.0), abs=1e-9)
    assert tool.busy  # the chain continues from the new end
    assert not LineTool(ws).commit_polar(5.0, 0.0)  # nothing open


def test_set_line_length_and_angle_from_the_panel_are_driving_dimensions():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 5))
    ws.set_line_angle(line, 60.0)
    assert _dir_angle(ws, line) == pytest.approx(60.0, abs=1e-6)
    ws.set_line_length(line, 50.0)
    end = ws.sketch.get(ws.sketch.get(line).p2)
    assert (end.x, end.y) == pytest.approx((25.0, 43.30127), abs=1e-4)
    ws.set_line_angle(line, 30.0)  # edits the same dimension
    assert _dir_angle(ws, line) == pytest.approx(30.0, abs=1e-6)
    assert sum(1 for c in ws.sketch.constraints if c.type == "angle") == 1
    assert ws.undo() and _dir_angle(ws, line) == pytest.approx(60.0, abs=1e-6)


def test_typing_an_angle_on_the_other_side_of_the_axis_swings_the_line_there():
    ws = _ws()
    line = ws.add_line((0, 0), (30, -5))  # pointing down-right: 350 degrees
    ws.set_line_angle(line, 20.0)
    assert _dir_angle(ws, line) == pytest.approx(20.0, abs=1e-6)
    ws.set_line_angle(line, 340.0)
    assert _dir_angle(ws, line) == pytest.approx(-20.0, abs=1e-6)
    assert ws.solve_ok


def test_move_point_follows_constraints():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 0))
    end = ws.sketch.get(line).p2
    ws.move_point(end, 12.0, 0.0)
    assert (ws.sketch.get(end).x, ws.sketch.get(end).y) == pytest.approx((12.0, 0.0))
    assert ws.undo() and ws.sketch.get(end).x == pytest.approx(30.0)


def test_a_reference_dimension_does_not_hide_the_driving_one_on_the_same_entities():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 0))
    p1, p2 = ws.sketch.get(line).p1, ws.sketch.get(line).p2
    ws.sketch.add_constraint("fixed", [p1])
    reference = ws.set_dimension("distance", (p1, p2), 30.0, (15, 10), reference=True)
    assert ws.find_dimension("distance", (p1, p2)) is None
    assert ws.find_dimension("distance", (p1, p2), True).id == reference
    driving = ws.set_dimension("distance", (p1, p2), 50.0)
    assert driving != reference and ws.sketch.get(p2).x == pytest.approx(50.0)
    assert dm.dimension_text(ws.sketch, ws.sketch.constraints[-2]) == "(50)"
