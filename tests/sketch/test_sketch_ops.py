"""Sketch editing operations (trim, extend, offset, mirror, fillet, chamfer, patterns, ...)."""

from __future__ import annotations

import math

import pytest

from shincad.sketch import curves as cv
from shincad.sketch import ops
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Circle, Line, Point, Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import find_profiles
from shincad.sketch.solver import solve_sketch


def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("front"))


def _xy(sk: Sketch, pid: str) -> tuple[float, float]:
    return ops.xy(sk, pid)


def _line_xy(sk: Sketch, lid: str):
    line = sk.get(lid)
    return _xy(sk, line.p1), _xy(sk, line.p2)


def _types(sk: Sketch) -> list[str]:
    return [c.type for c in sk.constraints]


def _dof(sk: Sketch) -> int:
    result = solve_sketch(sk, apply=False)
    assert result.status == "ok", (result.status, result.conflicting)
    return result.dof


# -- curve math -------------------------------------------------------------------------------------


def test_intersections_of_segments_circles_and_arcs():
    seg = cv.Seg((0, 0), (10, 0))
    assert cv.intersect(seg, cv.Seg((5, -5), (5, 5))) == [(5.0, 0.0)]
    assert cv.intersect(seg, cv.Seg((12, -5), (12, 5))) == []
    assert cv.intersect(seg, cv.Seg((12, -5), (12, 5)), ext_a=True) == [(12.0, 0.0)]
    pts = cv.intersect(seg, cv.Circ((5, 0), 3))
    assert sorted(round(p[0], 6) for p in pts) == [2.0, 8.0]
    half = cv.ArcCurve((5, 0), 3, 0.0, math.pi)  # the upper half of the circle
    assert len(cv.intersect(seg, half)) == 2  # both ends of the arc lie on the segment
    two = cv.intersect(cv.Circ((0, 0), 5), cv.Circ((6, 0), 5))
    assert len(two) == 2 and all(math.isclose(p[0], 3.0) for p in two)
    assert cv.intersect(cv.Circ((0, 0), 1), cv.Circ((10, 0), 1)) == []
    assert cv.circumcircle((0, 0), (1, 0), (2, 0)) is None
    centre, radius = cv.circumcircle((1, 0), (0, 1), (-1, 0))
    assert centre == pytest.approx((0, 0), abs=1e-12) and radius == pytest.approx(1.0)


# -- trim -------------------------------------------------------------------------------------------


def _cross_lines():
    sk = _sketch()
    h, *_ = sk.add_line_xy(-10, 0, 10, 0)
    v, *_ = sk.add_line_xy(0, -10, 0, 10)
    return sk, h, v


def test_trim_removes_the_clicked_end_of_a_line_and_adds_point_on():
    sk, h, v = _cross_lines()
    ops.trim_at(sk, h, (7, 0))  # right of the crossing
    (a, b) = _line_xy(sk, h)
    assert sorted([a, b]) == [pytest.approx((-10, 0)), pytest.approx((0, 0))]
    line = sk.get(h)
    new_end = line.p2 if _xy(sk, line.p2)[0] == pytest.approx(0) else line.p1
    assert any(c.type == "point_on" and new_end in c.refs and v in c.refs for c in sk.constraints)
    assert len(sk.lines) == 2


def test_trim_the_middle_of_a_line_splits_it_in_two():
    sk = _sketch()
    base, *_ = sk.add_line_xy(0, 0, 30, 0)
    sk.add_constraint("horizontal", [base])
    a, *_ = sk.add_line_xy(10, -5, 10, 5)
    b, *_ = sk.add_line_xy(20, -5, 20, 5)
    ops.trim_at(sk, base, (15, 0))
    lines = [l for l in sk.lines if l.id not in (a, b)]
    assert len(lines) == 2
    spans = sorted(sorted(p[0] for p in _line_xy(sk, l.id)) for l in lines)
    assert spans == [[pytest.approx(0), pytest.approx(10)], [pytest.approx(20), pytest.approx(30)]]
    assert all(any(c.type == "horizontal" and c.refs == (l.id,) for c in sk.constraints) for l in lines)
    assert solve_sketch(sk, apply=False).status == "ok"


def test_trim_a_line_nobody_crosses_deletes_it():
    sk = _sketch()
    lone, *_ = sk.add_line_xy(0, 0, 5, 0)
    ops.trim_at(sk, lone, (2, 0))
    assert not sk.lines and not sk.points


def test_trim_an_arc_and_a_circle_into_arcs():
    sk = _sketch()
    ci = sk.add_circle_xy(0, 0, 10)[0]
    cut1 = sk.add_line_xy(-20, 5, 20, 5)[0]
    cut2 = sk.add_line_xy(-20, -5, 20, -5)[0]
    ops.trim_at(sk, ci, (0, 10))  # the cap above the upper line
    arcs = sk.arcs
    assert len(arcs) == 1 and not sk.circles
    c = cv.arc_from_points(*(_xy(sk, i) for i in (arcs[0].center, arcs[0].start, arcs[0].end)))
    assert c.sweep > math.pi
    assert cv.dist(c.start, c.c) == pytest.approx(10.0)
    # an arc is cut like a line
    ops.trim_at(sk, arcs[0].id, (0, -10))  # the cap below the lower line splits the rest in two
    assert len(sk.arcs) == 2


def test_trimming_a_rectangle_with_a_crossing_circle_makes_one_closed_profile():
    sk = _sketch()
    rect = sk.add_rectangle(0, 0, 40, 20)
    circle = sk.add_circle_xy(40, 10, 12)[0]  # overlaps the right edge
    # the right edge lies wholly inside the circle: nobody crosses it, so it is deleted
    ops.trim_at(sk, rect.right, (40, 10))
    ops.trim_at(sk, rect.top, (38, 20))  # the part of the top / bottom edge inside the circle
    ops.trim_at(sk, rect.bottom, (38, 0))
    ops.trim_at(sk, circle, (28, 10))  # the circle arc inside the rectangle
    profiles = find_profiles(sk)
    assert len(list(profiles.profiles)) == 1
    assert not sk.circles and len(sk.arcs) == 1
    assert solve_sketch(sk, apply=False).status == "ok"


def test_trim_needs_two_crossings_on_a_circle():
    sk = _sketch()
    ci = sk.add_circle_xy(0, 0, 10)[0]
    sk.add_line_xy(0, -20, 0, 20)  # two crossings -> fine
    sk.add_line_xy(-20, 3, 0, 3)  # a third
    ops.trim_at(sk, ci, (10, 0))
    sk2 = _sketch()
    c2 = sk2.add_circle_xy(0, 0, 10)[0]
    sk2.add_line_xy(0, 0, 20, 0)  # touches the circle once
    with pytest.raises(SketchError):
        ops.trim_at(sk2, c2, (-10, 0))


# -- extend -----------------------------------------------------------------------------------------


def test_extend_a_line_to_the_next_geometry():
    sk = _sketch()
    wall, *_ = sk.add_line_xy(20, -10, 20, 10)
    ln, p1, p2 = sk.add_line_xy(0, 0, 10, 0)
    sk.add_constraint("horizontal", [ln])
    ops.extend_at(sk, ln, (9, 0))
    assert _xy(sk, p2) == pytest.approx((20, 0))
    assert any(c.type == "point_on" and c.refs == (p2, wall) for c in sk.constraints)
    with pytest.raises(SketchError):
        ops.extend_at(sk, ln, (1, 0))  # nothing at the start side


def test_extend_an_arc_along_its_circle():
    sk = _sketch()
    sk.add_line_xy(-20, 0, 20, 0)
    c = sk.add_point(0, 0)
    s = sk.add_point(0, 10)
    e = sk.add_point(-math.sqrt(50), math.sqrt(50))
    arc = sk.add_arc(c, s, e)  # from 90 deg to 135 deg
    ops.extend_at(sk, arc, (-7, 7))
    assert _xy(sk, e) == pytest.approx((-10, 0), abs=1e-9)


def test_trim_corner_meets_two_lines_at_their_intersection():
    sk = _sketch()
    a, *_ = sk.add_line_xy(0, 0, 8, 0)
    b, *_ = sk.add_line_xy(12, 4, 12, 20)
    ops.trim_corner(sk, (a, (2, 0)), (b, (12, 15)))
    (a1, a2), (b1, b2) = _line_xy(sk, a), _line_xy(sk, b)
    assert a2 == pytest.approx((12, 0)) and b1 == pytest.approx((12, 0))
    assert sk.get(a).p2 == sk.get(b).p1  # one shared point


# -- fillet and chamfer -----------------------------------------------------------------------------


def _corner():
    sk = _sketch()
    a = sk.add_point(0, 0)
    b = sk.add_point(20, 0)
    c = sk.add_point(0, 20)
    l1 = sk.add_line(a, b)
    l2 = sk.add_line(a, c)
    return sk, a, l1, l2


def test_fillet_a_right_angle_corner():
    sk, a, l1, l2 = _corner()
    arc_id = ops.fillet_corner(sk, a, 5.0)
    arc = sk.get(arc_id)
    assert isinstance(arc, Arc)
    centre = _xy(sk, arc.center)
    assert centre == pytest.approx((5, 5))
    assert cv.dist(_xy(sk, arc.start), centre) == pytest.approx(5.0)
    ends = sorted([_xy(sk, arc.start), _xy(sk, arc.end)])
    assert ends == [pytest.approx((0, 5)), pytest.approx((5, 0))]
    ends = sorted([_line_xy(sk, l1)[0], _line_xy(sk, l1)[1]])
    assert ends == [pytest.approx((5, 0)), pytest.approx((20, 0))]
    assert "tangent" in _types(sk) and "radius" in _types(sk)
    assert a not in sk.entities  # the corner point is gone
    assert solve_sketch(sk, apply=False).status == "ok"
    # geometry counterclockwise: the arc lies between the tangent points on the side of the corner
    mid = cv.point_at(cv.arc_from_points(centre, _xy(sk, arc.start), _xy(sk, arc.end)), 0.0)
    assert mid[0] + mid[1] < 10.1


def test_fillet_radius_too_large_reports_the_limit():
    sk, a, *_ = _corner()
    with pytest.raises(SketchError, match="最大約 20"):
        ops.fillet_corner(sk, a, 25.0)


def test_fillet_corner_of_an_acute_angle_and_a_rectangle():
    sk = _sketch()
    p0, p1, p2 = sk.add_point(0, 0), sk.add_point(30, 0), sk.add_point(15, 20)
    l1, l2 = sk.add_line(p0, p1), sk.add_line(p0, p2)
    arc_id = ops.fillet_corner(sk, p0, 3.0)
    arc = sk.get(arc_id)
    theta = math.atan2(20, 15)
    # the centre lies on the bisector at r / sin(theta / 2)
    centre = _xy(sk, arc.center)
    assert math.hypot(*centre) == pytest.approx(3.0 / math.sin(theta / 2), rel=1e-9)
    rect = _sketch()
    ids = rect.add_rectangle(0, 0, 30, 20)
    ops.fillet_corner(rect, ids.p1, 4.0)
    ops.fillet_corner(rect, ids.p3, 4.0)
    assert len(rect.arcs) == 2 and len(list(find_profiles(rect).profiles)) == 1
    assert solve_sketch(rect, apply=False).status == "ok"


def test_chamfer_equal_and_unequal_and_angle_distance():
    sk, a, l1, l2 = _corner()
    line_id = ops.chamfer_corner(sk, a, 4.0)
    p, q = _line_xy(sk, line_id)
    assert sorted([p, q]) == [pytest.approx((0, 4)), pytest.approx((4, 0))]
    sk, a, l1, l2 = _corner()
    p, q = _line_xy(sk, ops.chamfer_corner(sk, a, 5.0, 3.0))
    assert sorted([p, q]) == [pytest.approx((0, 3)), pytest.approx((5, 0))]
    sk, a, l1, l2 = _corner()
    line_id = ops.chamfer_corner(sk, a, 6.0, angle=45.0)  # 45 degrees to the first line on a right angle
    p, q = _line_xy(sk, line_id)
    assert abs(abs(p[0] - q[0]) - abs(p[1] - q[1])) < 1e-9
    with pytest.raises(SketchError):
        ops.chamfer_corner(sk, ops.corner_points(sk)[0] if ops.corner_points(sk) else a, 100.0)


def test_corner_points_lists_two_line_joints():
    sk = _sketch()
    ids = sk.add_rectangle(0, 0, 5, 5)
    assert sorted(ops.corner_points(sk)) == sorted([ids.p1, ids.p2, ids.p3, ids.p4])


# -- offset -----------------------------------------------------------------------------------------


def test_offset_a_rectangle_inward_by_three():
    sk = _sketch()
    rect = sk.add_rectangle(0, 0, 40, 20)
    ids = [rect.bottom, rect.right, rect.top, rect.left]
    created = ops.offset_entities(sk, ids, 3.0, side=(20, 10))
    assert len(created) == 4
    xs = sorted({round(_xy(sk, p.id)[0], 6) for p in sk.points if p.id not in (rect.p1, rect.p2, rect.p3, rect.p4)})
    ys = sorted({round(_xy(sk, p.id)[1], 6) for p in sk.points if p.id not in (rect.p1, rect.p2, rect.p3, rect.p4)})
    assert xs == [3.0, 37.0] and ys == [3.0, 17.0]
    assert sum(1 for c in sk.constraints if c.type == "parallel") == 4
    assert sum(1 for c in sk.constraints if c.type == "distance") == 1
    assert solve_sketch(sk, apply=False).status == "ok"
    assert len(list(find_profiles(sk).profiles)) >= 1


def test_offset_outward_and_reverse_and_bidirectional():
    sk = _sketch()
    ids = sk.add_rectangle(0, 0, 10, 10)
    lines = [ids.bottom, ids.right, ids.top, ids.left]
    ops.offset_entities(sk, lines, 2.0, side=(50, 50))
    coords = {round(c, 6) for p in sk.points for c in _xy(sk, p.id)}
    assert {-2.0, 12.0} <= coords
    sk2 = _sketch()
    ids = sk2.add_rectangle(0, 0, 10, 10)
    lines = [ids.bottom, ids.right, ids.top, ids.left]
    ops.offset_entities(sk2, lines, 2.0, side=(5, 5), reverse=True)  # inside, reversed -> outside
    assert {-2.0, 12.0} <= {round(c, 6) for p in sk2.points for c in _xy(sk2, p.id)}
    sk3 = _sketch()
    ids = sk3.add_rectangle(0, 0, 10, 10)
    created = ops.offset_entities(sk3, [ids.bottom, ids.right, ids.top, ids.left], 2.0, side=(5, 5), bidirectional=True)
    assert len(created) == 8


def test_offset_a_circle_and_an_open_line_chain_with_an_arc():
    sk = _sketch()
    ci = sk.add_circle_xy(0, 0, 10)[0]
    (new,) = ops.offset_entities(sk, [ci], 3.0, side=(0, 0))  # inside -> smaller
    assert sk.get(new).radius == pytest.approx(7.0)
    assert sk.get(new).center == sk.get(ci).center  # concentric by sharing the centre
    with pytest.raises(SketchError):
        ops.offset_entities(sk, [ci], 12.0, side=(0, 0))
    sk = _sketch()
    p = [sk.add_point(0, 0), sk.add_point(10, 0), sk.add_point(10, 10)]
    l1, l2 = sk.add_line(p[0], p[1]), sk.add_line(p[1], p[2])
    created = ops.offset_entities(sk, [l1, l2], 2.0, side=(5, 5))  # on the inner side of the corner
    assert len(created) == 2
    corner = _line_xy(sk, created[0])[1]
    assert corner == pytest.approx((8, 2))
    with pytest.raises(SketchError):
        ops.offset_entities(sk, [l1], 0.0, side=(0, 1))


def test_offset_fillet_shape_keeps_arcs_concentric():
    sk = _sketch()
    ids = sk.add_rectangle(0, 0, 30, 20)
    ops.fillet_corner(sk, ids.p1, 4.0)
    chain = ops.expand_chain(sk, ids.bottom)
    assert len(chain) == 5
    created = ops.offset_entities(sk, chain, 2.0, side=(15, 10))
    arcs = [sk.get(i) for i in created if isinstance(sk.get(i), Arc)]
    assert len(arcs) == 1
    assert cv.dist(_xy(sk, arcs[0].center), _xy(sk, arcs[0].start)) == pytest.approx(2.0)  # 4 - 2


def test_chains_follow_shared_points():
    sk = _sketch()
    ids = sk.add_rectangle(0, 0, 10, 10)
    chains = ops.chains_of(sk, [ids.bottom, ids.right, ids.top, ids.left])
    assert len(chains) == 1 and chains[0].closed and len(chains[0].items) == 4
    lone, *_ = sk.add_line_xy(50, 0, 60, 0)
    assert len(ops.chains_of(sk, [lone, ids.bottom])) == 2


# -- mirror -----------------------------------------------------------------------------------------


def test_mirror_lines_circles_and_arcs_about_a_centerline():
    sk = _sketch()
    axis, ax1, ax2 = sk.add_line_xy(0, -20, 0, 20, construction=True)
    tri = [sk.add_point(5, 0), sk.add_point(15, 0), sk.add_point(5, 10)]
    lines = [sk.add_line(tri[0], tri[1]), sk.add_line(tri[1], tri[2]), sk.add_line(tri[2], tri[0])]
    ci = sk.add_circle_xy(10, 15, 2)[0]
    created = ops.mirror_entities(sk, [*lines, ci], axis)
    mirrored_lines = [sk.get(i) for i in created if isinstance(sk.get(i), Line)]
    assert len(mirrored_lines) == 3
    xs = sorted(round(_xy(sk, pid)[0], 6) for ln in mirrored_lines for pid in (ln.p1, ln.p2))
    assert xs == [-15.0, -15.0, -5.0, -5.0, -5.0, -5.0]
    new_circle = next(sk.get(i) for i in created if isinstance(sk.get(i), Circle))
    assert _xy(sk, new_circle.center) == pytest.approx((-10, 15)) and new_circle.radius == 2
    assert _types(sk).count("symmetric") == 4 and "equal" in _types(sk)
    assert solve_sketch(sk, apply=False).status == "ok"
    with pytest.raises(SketchError):
        ops.mirror_entities(sk, lines, ci)  # the axis must be a line


def test_mirror_an_arc_keeps_it_counterclockwise():
    sk = _sketch()
    axis, *_ = sk.add_line_xy(0, -20, 0, 20, construction=True)
    c = sk.add_point(10, 0)
    s = sk.add_point(15, 0)
    e = sk.add_point(10, 5)
    arc = sk.add_arc(c, s, e)  # 0 -> 90 degrees around (10, 0)
    (new,) = ops.mirror_entities(sk, [arc], axis)
    mirrored = sk.get(new)
    cur = cv.arc_from_points(_xy(sk, mirrored.center), _xy(sk, mirrored.start), _xy(sk, mirrored.end))
    assert cur.sweep == pytest.approx(math.pi / 2)
    assert cur.start == pytest.approx((-10, 5), abs=1e-9)


def test_mirror_shares_points_that_lie_on_the_axis():
    sk = _sketch()
    axis, *_ = sk.add_line_xy(0, -20, 0, 20, construction=True)
    a = sk.add_point(0, 0)
    b = sk.add_point(10, 5)
    line = sk.add_line(a, b)
    (new,) = ops.mirror_entities(sk, [line], axis)
    assert sk.get(new).p1 == a  # the on-axis end is shared, not duplicated


# -- patterns and transforms ------------------------------------------------------------------------


def test_linear_pattern_of_a_circle_and_a_grid():
    sk = _sketch()
    ci = sk.add_circle_xy(0, 0, 2)[0]
    created = ops.linear_pattern(sk, [ci], spacing=10, count=4)
    assert len(created) == 3
    centres = sorted(_xy(sk, c.center)[0] for c in sk.circles)
    assert centres == [0, 10, 20, 30]
    sk2 = _sketch()
    ci2 = sk2.add_circle_xy(0, 0, 2)[0]
    made = ops.linear_pattern(sk2, [ci2], spacing=10, count=3, spacing2=5, count2=2)
    assert len(made) == 5 and len(sk2.circles) == 6
    with pytest.raises(SketchError):
        ops.linear_pattern(sk2, [ci2], spacing=10, count=1)


def test_circular_pattern_five_circles_around_the_origin():
    sk = _sketch()
    ci = sk.add_circle_xy(10, 0, 1.5)[0]
    created = ops.circular_pattern(sk, [ci], (0, 0), count=5)
    assert len(created) == 4 and len(sk.circles) == 5
    for k, circle in enumerate(sorted(sk.circles, key=lambda c: math.atan2(*reversed(_xy(sk, c.center))) % (2 * math.pi))):
        x, y = _xy(sk, circle.center)
        assert math.hypot(x, y) == pytest.approx(10.0)
        assert (math.degrees(math.atan2(y, x)) % 360) == pytest.approx(72.0 * k, abs=1e-6)
    sk2 = _sketch()
    c2 = sk2.add_circle_xy(10, 0, 1)[0]
    ops.circular_pattern(sk2, [c2], (0, 0), count=3, angle=90.0)  # equal spacing across 90 degrees: 0, 45, 90
    angles = sorted(round(math.degrees(math.atan2(*reversed(_xy(sk2, c.center)))), 6) for c in sk2.circles)
    assert angles == [0.0, 45.0, 90.0]


def test_pattern_copies_keep_the_relations_between_copied_entities():
    sk = _sketch()
    ids = sk.add_rectangle(0, 0, 4, 2)
    ops.linear_pattern(sk, [ids.bottom, ids.right, ids.top, ids.left], spacing=10, count=2)
    assert len(sk.lines) == 8
    assert _types(sk).count("horizontal") == 4 and _types(sk).count("vertical") == 4


def test_move_rotate_scale_entities_in_place():
    sk = _sketch()
    ids = sk.add_rectangle(0, 0, 10, 5)
    lines = [ids.bottom, ids.right, ids.top, ids.left]
    sk.add_constraint("distance", [ids.p1, ids.p2], 10)
    ops.move_entities(sk, lines, 3, 4)
    assert _xy(sk, ids.p1) == pytest.approx((3, 4))
    assert "distance" in _types(sk)  # a relation among the moved entities stays
    ops.rotate_entities(sk, lines, (3, 4), 90.0)
    assert _xy(sk, ids.p2) == pytest.approx((3, 14))
    assert "horizontal" not in _types(sk) and "vertical" not in _types(sk)  # turned away
    ops.scale_entities(sk, lines, (3, 4), 2.0)
    assert _xy(sk, ids.p2) == pytest.approx((3, 24))
    dist_c = next(c for c in sk.constraints if c.type == "distance")
    assert dist_c.value == pytest.approx(20.0)
    assert solve_sketch(sk, apply=False).status == "ok"


def test_move_copy_and_circles_scale_radius():
    sk = _sketch()
    ci = sk.add_circle_xy(0, 0, 2)[0]
    (copy,) = ops.scale_entities(sk, [ci], (0, 0), 3.0, copy=True)
    assert sk.get(copy).radius == pytest.approx(6.0) and sk.get(ci).radius == 2.0
    ops.scale_entities(sk, [ci], (0, 0), 0.5)
    assert sk.get(ci).radius == pytest.approx(1.0)
    (c2,) = ops.move_entities(sk, [ci], 5, 0, copy=True)
    assert _xy(sk, sk.get(c2).center) == pytest.approx((5, 0))
    with pytest.raises(SketchError):
        ops.scale_entities(sk, [ci], (0, 0), -1.0)


def test_moving_geometry_drops_relations_to_what_stays_behind():
    sk = _sketch()
    fixed_pt = sk.add_point(0, 0)
    sk.add_constraint("fixed", [fixed_pt])
    line = sk.add_line(fixed_pt, sk.add_point(10, 0))
    ops.move_entities(sk, [line], 0, 5)
    assert "fixed" not in _types(sk)


# -- compound shapes --------------------------------------------------------------------------------


def test_slot_has_five_degrees_of_freedom_and_one_closed_profile():
    sk = _sketch()
    made = ops.add_slot(sk, (0, 0), (30, 0), 10.0)
    assert len(sk.arcs) == 2 and len([l for l in sk.lines if not l.construction]) == 2
    assert _dof(sk) == 5
    profiles = list(find_profiles(sk).profiles)
    assert len(profiles) == 1
    top = sk.get(made["lines"][0])
    assert abs(_xy(sk, top.p1)[1]) == pytest.approx(5.0)
    for arc in sk.arcs:
        assert cv.dist(_xy(sk, arc.center), _xy(sk, arc.start)) == pytest.approx(5.0)


def test_slot_on_a_slant_still_closes():
    sk = _sketch()
    ops.add_slot(sk, (0, 0), (10, 10), 4.0)
    assert len(list(find_profiles(sk).profiles)) == 1
    assert _dof(sk) == 5


def test_regular_polygons():
    for sides in (3, 5, 6, 8):
        sk = _sketch()
        ops.add_polygon(sk, (0, 0), 10.0, sides)
        assert len(sk.lines) == sides
        lengths = {round(math.dist(*_line_xy(sk, l.id)), 6) for l in sk.lines}
        assert len(lengths) == 1
        assert _dof(sk) == 4
        assert len(list(find_profiles(sk).profiles)) == 1  # the construction circle is not a profile
    hexagon = _sketch()
    ops.add_polygon(hexagon, (0, 0), 10.0, 6)
    assert max(math.hypot(*_xy(hexagon, p.id)) for p in hexagon.points if p.id) == pytest.approx(10.0)
    assert any(c.construction for c in hexagon.circles)


def test_circumscribed_polygon_touches_the_circle_with_its_sides():
    sk = _sketch()
    ops.add_polygon(sk, (0, 0), 10.0, 6, circumscribed=True)
    for line in (l for l in sk.lines if not l.construction):
        a, b = _line_xy(sk, line.id)
        d = abs(cv.cross(cv.sub(b, a), cv.sub((0, 0), a))) / cv.dist(a, b)
        assert d == pytest.approx(10.0)
    assert _dof(sk) == 4


def test_three_point_rectangle_and_parallelogram():
    sk = _sketch()
    lines = ops.add_three_point_rectangle(sk, (0, 0), (10, 10), (0, 10))
    corners = [_line_xy(sk, l)[0] for l in lines]
    sides = [math.dist(*_line_xy(sk, l)) for l in lines]
    assert sides[0] == pytest.approx(sides[2]) and sides[1] == pytest.approx(sides[3])
    assert abs(cv.dot(cv.sub(*_line_xy(sk, lines[0])[::-1]), cv.sub(*_line_xy(sk, lines[1])[::-1]))) < 1e-9
    assert _dof(sk) == 5 and len(list(find_profiles(sk).profiles)) == 1
    assert len(corners) == 4
    sk2 = _sketch()
    pl = ops.add_parallelogram(sk2, (0, 0), (10, 0), (13, 5))
    assert sorted(_line_xy(sk2, pl[2])) == [pytest.approx((3, 5)), pytest.approx((13, 5))]
    assert _dof(sk2) == 6
    with pytest.raises(SketchError):
        ops.add_parallelogram(sk2, (0, 0), (1, 1), (2, 2))


def test_tangent_arc_geometry_and_constraint():
    sk = _sketch()
    a, b = sk.add_point(0, 0), sk.add_point(10, 0)
    line = sk.add_line(a, b)
    arc_id = ops.add_tangent_arc(sk, line, b, (20, 10))
    arc = sk.get(arc_id)
    centre = _xy(sk, arc.center)
    assert centre == pytest.approx((10, 10))
    assert cv.dist(centre, (20, 10)) == pytest.approx(10.0)
    assert ("tangent", (line, arc_id)) in [(c.type, c.refs) for c in sk.constraints]
    assert solve_sketch(sk, apply=False).status == "ok"
    # to the right-hand side the arc runs clockwise; it must still be stored counterclockwise
    sk = _sketch()
    a, b = sk.add_point(0, 0), sk.add_point(10, 0)
    line = sk.add_line(a, b)
    arc2 = sk.get(ops.add_tangent_arc(sk, line, b, (20, -10)))
    assert arc2.end == b or arc2.start == b
    with pytest.raises(SketchError):
        ops.add_tangent_arc(sk, line, b, (30, 0))  # straight ahead: no arc


def test_tangent_arc_from_an_arc_end():
    sk = _sketch()
    c, s, e = sk.add_point(0, 0), sk.add_point(10, 0), sk.add_point(0, 10)
    arc = sk.add_arc(c, s, e)
    new = ops.add_tangent_arc(sk, arc, e, (-5, 15))
    assert isinstance(sk.get(new), Arc)
    assert solve_sketch(sk, apply=False).status == "ok"


def test_add_projected_curves_pins_the_geometry():
    sk = _sketch()
    ids = ops.add_projected_curves(
        sk,
        [("line", (0, 0), (10, 0)), ("line", (10, 0), (10, 5)), ("circle", (3, 3), 1.0), ("arc", (0, 0), (5, 0), (0, 5))],
    )
    assert len(ids) == 4
    assert len(sk.points) == 6  # the joint (10, 0) is shared; (0, 0) is shared by the line and the arc centre
    assert _types(sk).count("fixed") == len(sk.points) - 1  # the arc centre is given by the radius instead
    assert _dof(sk) == 0
    with pytest.raises(SketchError):
        ops.add_projected_curves(sk, [("spline", (0, 0))])


def test_add_projected_curves_skips_what_the_sketch_already_has():
    sk = _sketch()
    curves = [("line", (0, 0), (10, 0)), ("circle", (3, 3), 1.0), ("arc", (0, 0), (5, 0), (0, 5))]
    first = ops.add_projected_curves(sk, curves)
    assert len(first) == 3
    again = ops.add_projected_curves(sk, curves)
    assert again == [] and len(sk.lines) == 1 and len(sk.circles) == 1 and len(sk.arcs) == 1
    assert _dof(sk) == 0


def test_mirrored_arcs_do_not_over_constrain_the_solver():
    sk = _sketch()
    ops.add_slot(sk, (-35, 32), (-20, 32), 4)
    members = [e.id for e in sk.entities.values() if not isinstance(e, Point)]
    axis = sk.add_line(sk.add_point(0, -40), sk.add_point(0, 40), True)
    before = _dof(sk)
    created = ops.mirror_entities(sk, members, axis)
    assert len(sk.arcs) == 4 and created
    result = solve_sketch(sk, apply=False)
    assert result.status == "ok", result.status
    assert result.dof == before + 2  # each mirrored arc keeps one end that can slide along it
    # the image really is the reflection
    xs = sorted(round(ops.xy(sk, p.id)[0], 6) for p in sk.points if True)
    assert xs[-1] == pytest.approx(35.0) and xs[0] == pytest.approx(-35.0)
