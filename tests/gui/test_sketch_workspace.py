"""SketchWorkspace: construction with snapping, constraints, dimensions, history, solving."""

from __future__ import annotations

import math

import pytest

from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.geometry2d import Snap
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _ws(plane: str = "top") -> SketchWorkspace:
    return SketchWorkspace(Sketch(SketchPlane.named(plane)))


def _types(ws: SketchWorkspace) -> list[str]:
    return [c.type for c in ws.sketch.constraints]


def _xy(ws: SketchWorkspace, point_id: str) -> tuple[float, float]:
    point = ws.sketch.get(point_id)
    return (point.x, point.y)


# -- lines ---------------------------------------------------------------------------------


def test_free_line_has_no_constraints_and_four_dof():
    ws = _ws()
    ws.add_line((0, 0), (30, 20))
    assert _types(ws) == []
    assert ws.status_text() == "尚有 4 個自由度"
    assert not ws.fully_defined and ws.solve_ok


def test_near_horizontal_line_is_aligned_and_constrained():
    ws = _ws()
    line_id = ws.add_line((0, 0), (30, 0.8))
    line = ws.sketch.get(line_id)
    assert _types(ws) == ["horizontal"]
    assert _xy(ws, line.p2) == (30, 0)  # moved exactly onto the axis, not by the solver
    ws.add_line((50, 0), (50.9, 40))
    assert _types(ws) == ["horizontal", "vertical"]


def test_line_to_an_existing_point_shares_it():
    ws = _ws()
    first = ws.add_line((0, 0), (30, 20))
    end = ws.sketch.get(first).p2
    second = ws.add_line(Snap("point", (30, 20), end), (50, 40))
    assert ws.sketch.get(second).p1 == end
    assert len(ws.sketch.points) == 3


def test_snap_to_the_origin_creates_one_fixed_origin_point():
    ws = _ws()
    origin = Snap("origin", (0.0, 0.0), None)
    ws.add_line(origin, (30, 20))
    ws.add_line(origin, (-30, 20))
    fixed = [c for c in ws.sketch.constraints if c.type == "fixed"]
    assert len(fixed) == 1
    assert sum(1 for p in ws.sketch.points if (p.x, p.y) == (0, 0)) == 1
    assert ws.ensure_origin() == fixed[0].refs[0]


def test_zero_length_line_is_rejected_and_changes_nothing():
    ws = _ws()
    with pytest.raises(SketchError):
        ws.add_line((5, 5), (5, 5))
    assert not ws.sketch.entities and not ws.can_undo


# -- rectangles, circles, arcs ---------------------------------------------------------------


def test_rectangle_has_four_lines_and_axis_constraints():
    ws = _ws()
    ws.add_rectangle((0, 0), (40, 20))
    assert len(ws.sketch.lines) == 4 and len(ws.sketch.points) == 4
    assert sorted(_types(ws)) == ["horizontal", "horizontal", "vertical", "vertical"]
    assert ws.status_text() == "尚有 4 個自由度"


def test_rectangle_corner_on_the_origin_is_coincident_to_the_fixed_origin():
    ws = _ws()
    ws.add_rectangle(Snap("origin", (0.0, 0.0), None), (40, 20))
    assert "coincident" in _types(ws) and "fixed" in _types(ws)
    assert ws.status_text() == "尚有 2 個自由度"


def test_rectangle_corner_snapped_to_a_point_is_coincident_with_it():
    ws = _ws()
    line = ws.add_line((0, 0), (40, 40))
    end = ws.sketch.get(line).p2
    ws.add_rectangle(Snap("point", (40, 40), end), (80, 70))
    coincident = [c for c in ws.sketch.constraints if c.type == "coincident"]
    assert len(coincident) == 1 and end in coincident[0].refs


def test_center_rectangle_stays_centred_on_the_snapped_point():
    ws = _ws()
    ws.add_center_rectangle(Snap("origin", (0.0, 0.0), None), (20, 10))
    xs = sorted(p.x for p in ws.sketch.points)
    assert xs[0] == pytest.approx(-20) and xs[-1] == pytest.approx(20)
    assert ws.status_text() == "尚有 2 個自由度"  # width and height
    assert sum(1 for line in ws.sketch.lines if line.construction) == 1


def test_circle_reuses_a_snapped_centre():
    ws = _ws()
    origin = Snap("origin", (0.0, 0.0), None)
    ws.add_circle(origin, 12)
    circle = ws.sketch.circles[0]
    assert circle.radius == 12 and _xy(ws, circle.center) == (0, 0)
    with pytest.raises(SketchError):
        ws.add_circle((5, 5), 0)


def test_arc_takes_the_shorter_way_whichever_direction_the_cursor_moves():
    ws = _ws()
    arc_id = ws.add_arc((0, 0), (10, 0), (0, 10))  # counterclockwise quarter
    arc = ws.sketch.get(arc_id)
    assert _xy(ws, arc.start) == (10, 0)
    assert _xy(ws, arc.end)[1] == pytest.approx(10)
    other = ws.add_arc((0, 0), (10, 0), (0, -10))  # clockwise: start and end swap
    arc2 = ws.sketch.get(other)
    assert _xy(ws, arc2.end) == (10, 0)
    assert _xy(ws, arc2.start)[1] == pytest.approx(-10)
    with pytest.raises(SketchError):
        ws.add_arc((0, 0), (10, 0), (20, 0))  # end coincides with start


# -- history ---------------------------------------------------------------------------------


def test_undo_and_redo_restore_the_exact_sketch():
    ws = _ws()
    ws.add_line((0, 0), (30, 20))
    ws.add_circle((50, 50), 10)
    two = ws.sketch.to_dict()
    assert ws.undo() and len(ws.sketch.circles) == 0
    assert ws.undo() and not ws.sketch.entities
    assert not ws.undo() and ws.can_redo
    assert ws.redo() and ws.redo()
    assert ws.sketch.to_dict() == two
    assert not ws.redo()


def test_a_new_edit_clears_the_redo_stack_and_modified_tracks_changes():
    ws = _ws()
    assert not ws.modified
    ws.add_line((0, 0), (30, 20))
    assert ws.modified
    ws.undo()
    assert not ws.modified and ws.can_redo
    ws.add_line((1, 1), (9, 9))
    assert not ws.can_redo


# -- constraints and dimensions ---------------------------------------------------------------


def test_applicable_constraints_follow_the_selection_kinds():
    ws = _ws()
    first = ws.add_line((0, 0), (30, 20))
    second = ws.add_line((0, 40), (30, 50))
    names = [name for name, _ in ws.applicable_constraints([first])]
    assert "horizontal" in names and "vertical" in names and "parallel" not in names
    names = [name for name, _ in ws.applicable_constraints([first, second])]
    assert {"parallel", "perpendicular", "equal"} <= set(names)
    p1 = ws.sketch.get(first).p1
    assert "fixed" in [n for n, _ in ws.applicable_constraints([p1])]
    assert ws.applicable_constraints([]) == []
    assert ws.applicable_constraints(["nope"]) == []


def test_adding_a_listed_constraint_solves_it():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 20))
    ws.add_constraint("horizontal", (line,))
    start, end = (ws.sketch.get(line).p1, ws.sketch.get(line).p2)
    assert _xy(ws, start)[1] == pytest.approx(_xy(ws, end)[1])
    with pytest.raises(SketchError):
        ws.add_constraint("horizontal", (line,))  # duplicate
    assert _types(ws) == ["horizontal"]


def test_dimension_changes_geometry_and_keeps_its_anchor():
    ws = _ws()
    ids = ws.sketch.add_rectangle(10, 5, 50, 25)
    ws.solve()
    ws.set_dimension("distance", (ids.p1, ids.p2), 55)
    assert _xy(ws, ids.p1) == pytest.approx((10, 5))
    assert _xy(ws, ids.p2)[0] == pytest.approx(65)
    # the same dimension again edits the existing constraint instead of conflicting
    ws.set_dimension("distance", (ids.p1, ids.p2), 60)
    assert sum(1 for c in ws.sketch.constraints if c.type == "distance") == 1
    assert _xy(ws, ids.p2)[0] == pytest.approx(70)
    assert ws.solve_ok and ws.status_text() == "尚有 3 個自由度"


def test_distance_between_parallel_lines_keeps_the_sides():
    ws = _ws()
    ids = ws.sketch.add_rectangle(10, 5, 50, 25)
    ws.solve()
    spec = dimensioning.infer_dimension(ws.sketch, [ids.bottom, ids.top])
    assert spec.value == pytest.approx(20)
    ws.set_dimension(spec.type, spec.refs, 30)
    assert max(p.y for p in ws.sketch.points) - min(p.y for p in ws.sketch.points) == pytest.approx(30)
    assert _xy(ws, ids.p1) == pytest.approx((10, 5))


def test_diameter_and_radius_dimensions():
    ws = _ws()
    ws.add_circle((0, 0), 5)
    circle = ws.sketch.circles[0].id
    ws.set_dimension("diameter", (circle,), 30)
    assert ws.sketch.circles[0].radius == pytest.approx(15)
    arc = ws.add_arc((50, 0), (60, 0), (50, 10))
    ws.set_dimension("radius", (arc,), 20)
    arc_entity = ws.sketch.get(arc)
    center = _xy(ws, arc_entity.center)
    assert math.dist(center, _xy(ws, arc_entity.start)) == pytest.approx(20)
    assert math.dist(center, _xy(ws, arc_entity.end)) == pytest.approx(20)


def test_angle_between_lines_sharing_a_vertex_is_the_interior_angle():
    ws = _ws()
    a = ws.sketch.add_point(0, 0)
    b = ws.sketch.add_point(10, 0)
    c = ws.sketch.add_point(5, 8.66)
    first = ws.sketch.add_line(a, b)
    second = ws.sketch.add_line(b, c)  # head to tail: solver angle is the supplement
    spec = dimensioning.infer_dimension(ws.sketch, [first, second])
    assert spec.type == "angle" and spec.value == pytest.approx(60, abs=0.1)
    ws.set_dimension("angle", spec.refs, 90)
    pa, pb, pc = (_xy(ws, i) for i in (a, b, c))
    v1 = (pa[0] - pb[0], pa[1] - pb[1])
    v2 = (pc[0] - pb[0], pc[1] - pb[1])
    cosine = (v1[0] * v2[0] + v1[1] * v2[1]) / (math.hypot(*v1) * math.hypot(*v2))
    assert math.degrees(math.acos(cosine)) == pytest.approx(90, abs=1e-3)
    constraint = next(c for c in ws.sketch.constraints if c.type == "angle")
    assert constraint.value == pytest.approx(90, abs=1e-3)
    assert dimensioning.dimension_text(ws.sketch, constraint) == "90°"


def test_dimension_value_validation_leaves_the_sketch_untouched():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 20))
    refs = (ws.sketch.get(line).p1, ws.sketch.get(line).p2)
    before = ws.sketch.to_dict()
    with pytest.raises(SketchError):
        ws.set_dimension("distance", refs, -5)
    assert ws.sketch.to_dict() == before


# -- solver failures -----------------------------------------------------------------------------


def test_conflicting_constraints_are_reported_not_raised():
    ws = _ws()
    ws.add_rectangle((0, 0), (40, 20))
    bottom, right = ws.sketch.lines[0], ws.sketch.lines[1]
    ws.set_dimension("distance", (bottom.p1, bottom.p2), 30)
    ws.add_constraint("equal", (bottom.id, right.id))
    assert ws.solve_ok
    ws.set_dimension("distance", (right.p1, right.p2), 40)
    assert not ws.solve_ok
    assert ws.conflicting
    assert "衝突" in ws.status_text()
    assert any(label.conflicting for label in ws.labels(0.1))
    # the sketch can be repaired by deleting the offending dimension
    dimension = next(c for c in ws.sketch.constraints if c.type == "distance" and right.p1 in c.refs)
    ws.selection = [dimension.id]
    ws.delete_selected()
    assert ws.solve_ok and not ws.conflicting


def test_dimension_that_cannot_be_satisfied_is_a_status_not_an_exception():
    ws = _ws()
    ws.add_rectangle((0, 0), (40, 20))
    bottom = ws.sketch.lines[0]
    ws.set_dimension("distance", (bottom.p1, bottom.p2), 40)
    ws.set_dimension("distance", (bottom.p2, bottom.p1), 40)  # same dimension again: edit
    assert ws.solve_ok
    ids = [line.id for line in ws.sketch.lines]
    ws.add_constraint("equal", (ids[0], ids[1]))  # width == height ...
    ws.set_dimension("distance", (ws.sketch.lines[1].p1, ws.sketch.lines[1].p2), 25)  # ... but 25 != 40
    assert not ws.solve_ok
    assert ws.conflicting


# -- editing -----------------------------------------------------------------------------------


def test_delete_removes_dependants_and_selected_constraints():
    ws = _ws()
    ws.add_rectangle((0, 0), (40, 20))
    line = ws.sketch.lines[0]
    ws.selection = [line.id]
    ws.delete_selected()
    assert len(ws.sketch.lines) == 3
    assert all(line.id not in c.refs for c in ws.sketch.constraints)
    constraint = ws.sketch.constraints[0]
    ws.selection = [constraint.id]
    count = len(ws.sketch.constraints)
    ws.delete_selected()
    assert len(ws.sketch.constraints) == count - 1
    ws.undo()
    assert len(ws.sketch.constraints) == count


def test_deleting_a_point_removes_the_lines_that_use_it():
    ws = _ws()
    ids = ws.sketch.add_rectangle(0, 0, 10, 10)
    ws.selection = [ids.p1]
    ws.delete_selected()
    assert len(ws.sketch.lines) == 2


def test_construction_toggle_applies_to_non_points_only():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 20))
    ws.selection = [line, ws.sketch.get(line).p1]
    assert ws.set_construction(True) == 1
    assert ws.sketch.get(line).construction


def test_drag_keeps_constraints_and_is_one_undo_step():
    ws = _ws()
    ids = ws.sketch.add_rectangle(0, 0, 40, 20)
    ws.solve()
    ws.begin_drag()
    assert ws.drag({ids.p3: (50, 30)})
    assert ws.drag({ids.p3: (60, 35)})
    assert ws.end_drag()
    assert _xy(ws, ids.p3) == pytest.approx((60, 35), abs=1e-6)
    # horizontal/vertical constraints dragged the neighbours along
    assert _xy(ws, ids.p2)[0] == pytest.approx(60, abs=1e-6)
    assert _xy(ws, ids.p4)[1] == pytest.approx(35, abs=1e-6)
    assert ws.undo()
    assert _xy(ws, ids.p3) == pytest.approx((40, 20))


def test_drag_of_a_fully_fixed_point_is_refused_and_leaves_geometry_alone():
    ws = _ws()
    origin = ws.ensure_origin()
    ws.solve()
    ws.begin_drag()
    assert not ws.drag({origin: (5, 5)})
    assert _xy(ws, origin) == (0, 0)
    assert not ws.end_drag()


def test_dragging_a_circle_edge_changes_the_radius_unless_dimensioned():
    ws = _ws()
    ws.add_circle((0, 0), 5)
    circle = ws.sketch.circles[0].id
    ws.begin_drag()
    ws.drag({}, {circle: 12})
    ws.end_drag()
    assert ws.sketch.circles[0].radius == pytest.approx(12)
    ws.set_dimension("radius", (circle,), 8)
    ws.begin_drag()
    ws.drag({}, {circle: 20})
    ws.end_drag()
    assert ws.sketch.circles[0].radius == pytest.approx(8)


# -- labels -------------------------------------------------------------------------------------


def test_labels_cover_constraints_and_dimensions():
    ws = _ws()
    line = ws.add_line((0, 0), (30, 0.5))
    refs = (ws.sketch.get(line).p1, ws.sketch.get(line).p2)
    ws.set_dimension("distance", refs, 30)
    labels = ws.labels(0.1)
    assert [label.text for label in labels] == ["H", "30"]
    assert [label.is_dimension for label in labels] == [False, True]
    dim = labels[1]
    assert ws.label_hit(dim.position, 0.5, 0.1) == dim.constraint_id
    assert ws.label_hit((500, 500), 0.5, 0.1) is None


def test_over_defined_status_names_the_relations_not_internal_ids():
    ws = _ws()
    line = ws.add_line((0, 0), (40, 0))
    p1, p2 = ws.sketch.get(line).p1, ws.sketch.get(line).p2
    ws.add_constraint("fixed", (p1,))
    ws.add_constraint("distance", (p1, p2), 40.0)
    try:
        ws.add_constraint("hdistance", (p1, p2), 50.0)
    except SketchError:
        pytest.skip("the workspace refuses the conflicting dimension up front")
    assert ws.result.status in ("inconsistent", "over_constrained"), ws.result.status
    text = ws.status_text()
    assert text.startswith("限制條件衝突或多餘（紅色）：")
    assert "cn" not in text and "尺寸" in text


def test_conflicting_dimension_is_named_with_its_value():
    from shincad.gui.sketch.relations import constraint_display_name

    ws = _ws()
    line = ws.add_line((0, 0), (40, 0))
    cid = ws.add_constraint("distance", (ws.sketch.get(line).p1, ws.sketch.get(line).p2), 40.0)
    name = constraint_display_name(ws.sketch, cid)
    assert name.startswith("距離尺寸") and name.endswith("（40 mm）") and "cn" not in name
    assert constraint_display_name(ws.sketch, "missing") == "missing"
