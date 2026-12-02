"""Wave S engine: trim / extend / offset of splines and ellipses, point-on-curve relations, spline tangents
(circles, arcs, direction), linked converted ellipse and spline edges, and the solver fixes (point-on-line drift,
point-line distance side)."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
from shincad.kernel import projection
from shincad.sketch import curve_ops, ops, pcurve
from shincad.sketch import spline as spl
from shincad.sketch.errors import SketchError
from shincad.sketch.external import convert_sources_for_edge, refresh_externals
from shincad.sketch.features import effective_sketch_data, external_env_for_part
from shincad.sketch.model import Ellipse, Sketch, Spline
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import find_profiles
from shincad.sketch.solver import solve_sketch


def _top() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _curve(sketch: Sketch, entity_id: str) -> pcurve.PCurve:
    curve = curve_ops.pcurve_of(sketch, entity_id)
    assert curve is not None
    return curve


def _gap(sketch: Sketch, point_id: str, entity_id: str) -> float:
    curve = _curve(sketch, entity_id)
    p = (sketch.get(point_id).x, sketch.get(point_id).y)
    return math.dist(p, curve.point(curve.closest(p)))


def _deviation(piece: pcurve.PCurve, original: pcurve.PCurve) -> float:
    return max(
        math.dist(piece.point(piece.span * k / 80), original.point(original.closest(piece.point(piece.span * k / 80))))
        for k in range(81)
    )


# -- point on ellipse / spline ---------------------------------------------------------------------


def test_point_on_ellipse_stays_on_it_when_the_ellipse_is_resized():
    sketch = _top()
    el = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    ellipse = sketch.get(el)
    p = sketch.add_point(14.0, 9.0)
    sketch.add_constraint("point_on", [p, el])
    sketch.add_constraint("fixed", [ellipse.center])
    sketch.add_constraint("horizontal", [ellipse.major_axis])
    sketch.add_constraint("distance", [ellipse.center, ellipse.major], 20.0)
    sketch.add_constraint("distance", [ellipse.center, ellipse.minor], 10.0)
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok" and result.dof == 1  # the point slides along the ellipse
    px, py = sketch.get(p).x, sketch.get(p).y
    assert (px / 20) ** 2 + (py / 10) ** 2 == pytest.approx(1.0, abs=1e-9)
    # a bigger ellipse: the point comes along
    sketch.set_constraint_value(next(c.id for c in sketch.constraints if c.type == "distance" and c.value == 20.0), 30.0)
    assert solve_sketch(sketch, apply=True).status == "ok"
    assert _gap(sketch, p, el) == pytest.approx(0.0, abs=1e-7)
    px, py = sketch.get(p).x, sketch.get(p).y
    assert (px / 30) ** 2 + (py / 10) ** 2 == pytest.approx(1.0, abs=1e-8)


def test_dragging_a_point_on_an_ellipse_or_a_spline_slides_it_along_the_curve():
    sketch = _top()
    el = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    p = sketch.add_point(14.0, 7.0)
    sketch.add_constraint("point_on", [p, el])
    result = solve_sketch(sketch, {p: (0.5, 30.0)}, apply=True)  # far away from the curve: it goes to the nearest point
    assert result.status == "ok"
    assert (sketch.get(p).x, sketch.get(p).y) == pytest.approx((0.0, 10.0), abs=0.5)
    sk2 = _top()
    sid, pts = sk2.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10)])
    q = sk2.add_point(12.0, 5.0)
    sk2.add_constraint("point_on", [q, sid])
    result = solve_sketch(sk2, {q: (25.0, 2.0)}, apply=True)
    assert result.status == "ok" and _gap(sk2, q, sid) < 1e-6


def test_point_on_spline_follows_the_curve_when_a_through_point_moves():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10)])
    q = sketch.add_point(14.0, 7.0)
    sketch.add_constraint("point_on", [q, sid])
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok" and result.dof == 9  # 8 + 2 - 1
    assert _gap(sketch, q, sid) < 1e-6
    before = (sketch.get(q).x, sketch.get(q).y)
    sketch.set_geometry(points={pts[1]: (10.0, 14.0)})
    assert solve_sketch(sketch, apply=True).status == "ok"
    assert _gap(sketch, q, sid) < 1e-6
    assert math.dist((sketch.get(q).x, sketch.get(q).y), before) > 0.1  # it moved with the curve


def test_point_on_curve_is_a_valid_stored_constraint_and_has_its_own_name():
    from shincad.gui.sketch.relations import relation_label_for

    sketch = _top()
    el = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    sid, pts = sketch.add_spline_xy([(0, 20), (10, 28), (20, 23)])
    p = sketch.add_point(0, 10.0)
    c1 = sketch.add_constraint("point_on", [p, el])
    c2 = sketch.add_constraint("point_on", [pts[1], el])
    c3 = sketch.add_constraint("point_on", [p, sid])
    assert relation_label_for(sketch, "point_on", (p, el)) == "點在橢圓上"
    assert relation_label_for(sketch, "point_on", (p, sid)) == "點在雲形線上"
    again = Sketch.from_dict(sketch.to_dict())
    assert {c.id for c in again.constraints} == {c1, c2, c3}
    with pytest.raises(SketchError):
        sketch.add_constraint("point_on", [el, p])  # the point comes first


# -- spline tangents -------------------------------------------------------------------------------


def _start_dir(sketch: Sketch, spline_id: str) -> tuple[float, float]:
    segment = sketch.spline_segments(spline_id)[0]
    return spl.bezier_derivative(segment, 0.0)


def test_tangent_spline_does_not_fold_back_onto_the_line_it_continues():
    sketch = _top()
    line, a, b = sketch.add_line_xy(-10, 0, 0, 0)
    # the automatic tangent at the first point points back along the line
    sid, pts = sketch.add_spline_xy([(0, 0), (-5, 3), (-10, 8), (-15, 6)])
    sketch.add_constraint("coincident", [pts[0], b])
    sketch.add_constraint("tangent", [sid, line])
    assert _start_dir(sketch, sid)[0] > 0  # leaves in the direction the line arrives from, not back over it
    assert solve_sketch(sketch, apply=True).status == "ok"
    assert _start_dir(sketch, sid)[0] > 0
    # a handle forced to the wrong side is mirrored by the next solve
    handle = sketch.get(sid).tangents[0]
    base = (sketch.get(pts[0]).x, sketch.get(pts[0]).y)
    h = (sketch.get(handle).x, sketch.get(handle).y)
    sketch.set_geometry(points={handle: (2 * base[0] - h[0], 2 * base[1] - h[1])})
    assert _start_dir(sketch, sid)[0] < 0
    assert solve_sketch(sketch, apply=True).status == "ok"
    assert _start_dir(sketch, sid)[0] > 0


def test_tangent_at_the_far_end_of_a_spline_also_keeps_its_direction():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (-8, 4), (-15, 0), (-8, -4)])  # ends heading back towards the line
    line, a, b = sketch.add_line_xy(0, 0, 10, 0)
    sketch.add_constraint("coincident", [pts[-1], a])
    sketch.set_geometry(points={pts[-1]: (0.0, 0.0)})
    sketch.add_constraint("tangent", [sid, line])
    end = sketch.spline_segments(sid)[-1]
    d = spl.bezier_derivative(end, 1.0)
    assert d[0] > 0  # arrives at the line moving the way the line goes


def test_spline_end_tangent_to_a_circle_anywhere_and_an_arc_in_the_middle():
    sketch = _top()
    circle, center = sketch.add_circle_xy(0, 0, 10)
    sid, pts = sketch.add_spline_xy([(10, 0), (20, 8), (30, 3)])
    other = _top()  # an end that is not on the circle cannot be tangent to it
    cid, _c = other.add_circle_xy(0, 0, 10)
    s2, _p2 = other.add_spline_xy([(15, 0), (20, 8), (30, 3)])
    with pytest.raises(SketchError, match="落在"):
        other.add_constraint("tangent", [s2, cid])
    sketch.add_constraint("point_on", [pts[0], circle])
    sketch.add_constraint("tangent", [sid, circle])
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok", result
    spline = sketch.get(sid)
    p0, h = sketch.get(pts[0]), sketch.get(spline.tangents[0])
    c0 = sketch.get(center)
    radial = (p0.x - c0.x, p0.y - c0.y)
    assert radial[0] * (h.x - p0.x) + radial[1] * (h.y - p0.y) == pytest.approx(0.0, abs=1e-6)
    # an arc: the end of the spline lies in the middle of it, not at one of its ends
    arc_sketch = _top()
    cp, s_, e_ = (arc_sketch.add_point(*xy) for xy in ((0, 0), (10, 0), (0, 10)))
    arc = arc_sketch.add_arc(cp, s_, e_)
    sid2, pts2 = arc_sketch.add_spline_xy([(7.0710678, 7.0710678), (12, 14), (20, 14)])
    arc_sketch.add_constraint("point_on", [pts2[0], arc])
    arc_sketch.add_constraint("tangent", [sid2, arc])
    assert solve_sketch(arc_sketch, apply=True).status == "ok"
    sp2 = arc_sketch.get(sid2)
    q0, q1 = arc_sketch.get(pts2[0]), arc_sketch.get(sp2.tangents[0])
    center2 = arc_sketch.get(cp)
    assert (q0.x - center2.x) * (q1.x - q0.x) + (q0.y - center2.y) * (q1.y - q0.y) == pytest.approx(0.0, abs=1e-6)


# -- trim ------------------------------------------------------------------------------------------


def _splines(sketch: Sketch) -> list[Spline]:
    return [e for e in sketch.entities.values() if isinstance(e, Spline)]


def test_trim_spline_between_two_crossings_leaves_two_exact_pieces():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10), (40, 0)])
    sketch.add_line_xy(8, -10, 8, 20)
    sketch.add_line_xy(33, -10, 33, 20)
    original = _curve(sketch, sid)
    assert ops.trim_span(sketch, sid, (20, 3)) is not None
    assert ops.trim_at(sketch, sid, (20, 3)) == "修剪"
    pieces = _splines(sketch)
    assert len(pieces) == 2
    for piece in pieces:
        assert len(piece.points) == 2 and any(piece.tangents)  # the new end carries a pinned tangent handle
        assert _deviation(_curve(sketch, piece.id), original) < 1e-6  # a single cubic is cut exactly
    assert solve_sketch(sketch).status == "ok"
    # the through-points between the cuts are gone with their cut-away part
    assert not {pts[1], pts[2], pts[3]} & set(sketch.entities)


def test_trim_spline_with_more_points_keeps_its_shape_closely():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10), (40, 0), (50, 6)])
    sketch.add_line_xy(25, -10, 25, 20)
    original = _curve(sketch, sid)
    ops.trim_at(sketch, sid, (45, 3))  # the right-hand part goes
    (piece,) = _splines(sketch)
    assert len(piece.points) == 4  # three old points and the crossing
    assert _deviation(_curve(sketch, piece.id), original) < 0.1  # only the single-cubic pieces are exact
    assert solve_sketch(sketch).status == "ok"


def test_trim_spline_carries_a_point_on_relation_to_the_piece_that_holds_it():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10), (40, 0)])
    probe = sketch.add_point(37.0, 6.0)
    sketch.add_constraint("point_on", [probe, sid])
    solve_sketch(sketch, apply=True)
    sketch.add_line_xy(8, -10, 8, 20)
    sketch.add_line_xy(33, -10, 33, 20)
    ops.trim_at(sketch, sid, (20, 3))
    owners = [c.refs[1] for c in sketch.constraints if c.type == "point_on" and c.refs[0] == probe]
    assert len(owners) == 1 and _gap(sketch, probe, owners[0]) < 1e-5
    assert solve_sketch(sketch).status == "ok"


def test_trim_closed_spline_and_a_spline_nobody_crosses():
    sketch = _top()
    pts = [(10 * math.cos(a), 10 * math.sin(a)) for a in [k * math.pi / 3 for k in range(6)]]
    sid, ids = sketch.add_spline_xy(pts, closed=True)
    sketch.add_line_xy(-20, 0, 20, 0)
    ops.trim_at(sketch, sid, (0, 10))  # the upper half goes
    (piece,) = _splines(sketch)
    assert not piece.closed and all(sketch.get(p).y <= 1e-6 for p in piece.points)
    lone = _top()
    lonely, _ = lone.add_spline_xy([(0, 0), (10, 5), (20, 0)])
    assert ops.trim_at(lone, lonely, (10, 5)) == "刪除" and not lone.splines


def test_trim_full_ellipse_leaves_a_partial_one_and_the_remaining_pieces_solve():
    sketch = _top()
    el = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    sketch.add_line_xy(-30, 0, 30, 0)  # passes through the ends of the major axis
    sketch.add_line_xy(0, -20, 0, 20)  # and of the minor axis
    assert ops.trim_at(sketch, el, (14, 7)) == "修剪"
    ellipse = sketch.get(el)
    assert ellipse.partial
    t0, sweep = sketch.ellipse_span(ellipse)
    assert sweep == pytest.approx(1.5 * math.pi, abs=1e-6)
    assert solve_sketch(sketch).status == "ok"
    # a cut in the middle of the partial ellipse gives two partial ellipses that share its centre
    sketch.add_line_xy(-30, -5, 30, -5)
    ops.trim_at(sketch, el, (0, -10))
    ellipses = [e for e in sketch.entities.values() if isinstance(e, Ellipse)]
    assert len(ellipses) == 2 and len({e.center for e in ellipses}) == 1
    assert solve_sketch(sketch).status == "ok"
    lone = _top()  # a line that touches the ellipse once cannot cut a piece out of it
    e2 = lone.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    lone.add_line_xy(0, -20, 0, 0)
    with pytest.raises(SketchError, match="兩個交點"):
        ops.trim_at(lone, e2, (14, 7))


def test_trimmed_ellipse_still_makes_a_profile_with_a_line():
    sketch = _top()
    el = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    line, _a, _b = sketch.add_line_xy(-30, 0, 30, 0)
    ops.trim_at(sketch, el, (0, -10))  # the lower half goes
    assert sketch.get(el).partial
    ops.trim_at(sketch, line, (25, 0))  # and the line is cut back to the ellipse on both sides
    ops.trim_at(sketch, line, (-25, 0))
    profiles = find_profiles(sketch)
    assert len(profiles.profiles) == 1
    assert profiles.profiles[0].area == pytest.approx(math.pi * 20 * 10 / 2, rel=1e-4)
    assert solve_sketch(sketch).status == "ok"


def test_lines_and_circles_are_cut_by_splines_and_ellipses():
    sketch = _top()
    sid, _ = sketch.add_spline_xy([(5, -10), (5.5, 0), (5, 10)])
    line, a, b = sketch.add_line_xy(0, 0, 20, 0)
    assert ops.trim_at(sketch, line, (15, 0)) == "修剪"
    assert sketch.get(sketch.get(line).p2).x == pytest.approx(5.5, abs=0.2)  # the spline is where it was cut
    sk2 = _top()
    el = sk2.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    l2, a2, b2 = sk2.add_line_xy(-30, 0, 30, 0)
    ops.trim_at(sk2, l2, (0, 0))  # the middle part inside the ellipse goes
    pieces = [e for e in sk2.lines if not e.construction]
    assert len(pieces) == 2
    assert all(abs(abs(sk2.get(p.p1).x) - 20.0) < 1e-6 or abs(abs(sk2.get(p.p2).x) - 20.0) < 1e-6 for p in pieces)
    # a circle is cut by a spline too
    sk3 = _top()
    circle, c = sk3.add_circle_xy(0, 0, 10)
    sk3.add_spline_xy([(-15, 4), (0, 6), (15, 4)])
    ops.trim_at(sk3, circle, (0, 10))
    assert sk3.arcs and not sk3.circles


# -- extend ----------------------------------------------------------------------------------------


def test_extend_partial_ellipse_to_a_line_and_spline_end_to_a_line():
    sketch = _top()
    el = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10), start=(14, 7), end=(0, 10))
    line, a, b = sketch.add_line_xy(-30, 5, 30, 5)
    assert ops.extend_span(sketch, el, (0, 10)) is not None
    assert ops.extend_at(sketch, el, (0, 10)) == "延伸"
    end = sketch.get(sketch.get(el).end)
    assert end.y == pytest.approx(5.0, abs=1e-6) and end.x < 0
    assert (end.x / 20) ** 2 + (end.y / 10) ** 2 == pytest.approx(1.0, abs=1e-9)
    assert solve_sketch(sketch).status == "ok"
    sk2 = _top()
    sid, pts = sk2.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10)])
    sk2.add_line_xy(34, -10, 34, 30)
    before = _curve(sk2, sid)
    assert ops.extend_at(sk2, sid, (30, 10)) == "延伸"
    spline = sk2.get(sid)
    assert len(spline.points) == 5 and sk2.get(spline.points[-1]).x == pytest.approx(34.0, abs=1e-6)
    after = _curve(sk2, sid)
    assert max(math.dist(before.point(before.span * k / 40), after.point(after.closest(before.point(before.span * k / 40))))
               for k in range(41)) < 1e-6  # the old part did not change
    assert solve_sketch(sk2).status == "ok"
    with pytest.raises(SketchError):
        full = _top()
        e = full.add_ellipse_xy((0, 0), (20, 0), (0, 10))
        ops.extend_at(full, e, (20, 0))


# -- offset ----------------------------------------------------------------------------------------


def test_offset_ellipse_gives_a_spline_on_the_offset_curve_both_ways():
    sketch = _top()
    el = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    outside = ops.offset_entities(sketch, [el], 3.0, (30, 0))
    inside = ops.offset_entities(sketch, [el], 3.0, (0, 0))
    assert len(outside) == len(inside) == 1
    ellipse = pcurve.EllipsePCurve(sketch.ellipse_geometry(el), 0.0, spl.TWO_PI)
    for created, sign in ((outside[0], 1.0), (inside[0], -1.0)):
        curve = _curve(sketch, created)
        assert curve.closed
        worst = 0.0
        for k in range(300):
            p = curve.point(curve.span * k / 300)
            q = ellipse.point(ellipse.closest(p))
            inward = (q[0] / 20) ** 2 + (q[1] / 10) ** 2
            worst = max(worst, abs(math.dist(p, q) - 3.0))
        assert worst < 3e-3
    area_out = find_profiles(sketch)
    assert area_out.profiles  # the copies are real closed profiles
    both = ops.offset_entities(sketch, [el], 1.0, (0, 0), bidirectional=True)
    assert len(both) == 2
    with pytest.raises(SketchError, match="太大"):
        ops.offset_entities(sketch, [el], 9.5, (0, 0))  # more than the smallest radius of curvature


def test_offset_open_spline_and_partial_ellipse():
    sketch = _top()
    sid, _ = sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10)])
    (copy,) = ops.offset_entities(sketch, [sid], 2.0, (10, 20))
    assert not sketch.get(copy).closed
    original, offset = _curve(sketch, sid), _curve(sketch, copy)
    assert max(abs(math.dist(offset.point(offset.span * k / 50), original.point(original.closest(offset.point(offset.span * k / 50)))) - 2.0)
               for k in range(5, 46)) < 5e-3
    top_side = offset.point(offset.span / 2)
    assert top_side[1] > original.point(original.closest(top_side))[1]  # it went to the side that was clicked
    el = sketch.add_ellipse_xy((0, 40), (20, 40), (0, 50), start=(20, 40), end=(-20, 40))
    (arc_copy,) = ops.offset_entities(sketch, [el], 2.0, (0, 60))
    assert not sketch.get(arc_copy).closed


# -- linked converted ellipse and spline edges ---------------------------------------------------------


def _cylinder_with_inclined_cut(radius: float = 10.0):
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    base = _top()
    base.add_circle_xy(0, 0, radius)
    b = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": base.to_dict()}}).data["feature_id"]
    session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": b, "depth": 30}})
    cut = Sketch(SketchPlane.named("front"))
    ids = [cut.add_point(*p) for p in [(-20, 10), (20, 30), (20, 40), (-20, 40)]]
    for i in range(4):
        cut.add_line(ids[i], ids[(i + 1) % 4])
    c = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": cut.to_dict()}}).data["feature_id"]
    r = session.execute(
        "feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": c, "depth": 40, "end": "symmetric", "mode": "cut"}}
    )
    assert r.data["state"] == "ok", r.data
    return session, session.document.parts[0], pid, b


def test_converted_inclined_cut_edge_becomes_a_linked_ellipse_that_follows_the_model():
    session, part, pid, base_sketch = _cylinder_with_inclined_cut()
    plane = SketchPlane((0, 0, 0), (math.cos(0.5), 0, math.sin(0.5)), (0, 1, 0))  # a plane the cut is seen at an angle in
    shape = part.shape
    sketch = Sketch(plane)
    kinds = {}
    for edge in projection.project_shape_edges(shape, plane):
        pairs = convert_sources_for_edge(shape, plane, edge.index, edge.curves)
        kinds[edge.index] = [(curve[0], source is not None) for curve, source in pairs]
        created = ops.add_linked_curves(sketch, pairs)
    ellipses = [e for e in sketch.entities.values() if isinstance(e, Ellipse)]
    assert len(ellipses) == 2 and all(e.id in sketch.converted for e in ellipses)
    assert {k for v in kinds.values() for k, _ in v} >= {"ellipse"}
    assert not sketch.reference_members()  # the converted entities are ordinary geometry
    # geometry check: the converted ellipse of the cut really is the projected edge
    cut_edge = next(e for e in shape.Edges() if e.geomType() == "ELLIPSE")
    ellipse = max(ellipses, key=lambda e: sketch.ellipse_geometry(e).a)
    geom = sketch.ellipse_geometry(ellipse)
    for k in range(12):
        p3 = cut_edge.positionAt(k / 12)
        p2 = plane.to_2d((p3.x, p3.y, p3.z))
        assert abs(((p2[0] - geom.cx) * geom.ux + (p2[1] - geom.cy) * geom.uy) ** 2 / geom.a ** 2
                   + (-(p2[0] - geom.cx) * geom.uy + (p2[1] - geom.cy) * geom.ux) ** 2 / geom.b ** 2 - 1.0) < 1e-9
    assert solve_sketch(sketch).status == "ok"
    # saved with the part, the sketch follows when the cylinder gets bigger
    r = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert r.data["state"] == "ok", r.data
    sk_id = r.data["feature_id"]
    wider = _top()
    wider.add_circle_xy(0, 0, 14.0)
    session.execute("feature_edit", {"part_id": pid, "feature_id": base_sketch, "params": {"sketch": wider.to_dict()}})
    assert part.statuses[sk_id].state == "ok", part.statuses[sk_id].message
    resolved = Sketch.from_dict(effective_sketch_data(part.find(sk_id).params, part.resolved[sk_id]))
    radii = sorted(resolved.ellipse_geometry(e).a for e in resolved.ellipses)
    assert radii[0] > 0 and radii[-1] / radii[0] > 1.0  # both ellipses scale with the cylinder
    stored = Sketch.from_dict(part.find(sk_id).params["sketch"])
    assert max(stored.ellipse_geometry(e).a for e in stored.ellipses) == pytest.approx(
        max(sketch.ellipse_geometry(e).a for e in sketch.ellipses)
    )
    assert max(resolved.ellipse_geometry(e).a for e in resolved.ellipses) == pytest.approx(
        14.0 / 10.0 * max(sketch.ellipse_geometry(e).a for e in sketch.ellipses), rel=1e-6
    )
    # break the link: ordinary ellipses, nothing left to ask the model for
    freed = sketch.copy()
    assert len(freed.break_links()) == len(sketch.converted) and not freed.externals and not freed.converted


def test_converted_half_ellipse_edge_is_a_partial_ellipse_in_the_right_direction():
    session, part, pid, _ = _cylinder_with_inclined_cut()
    plane = SketchPlane((0, 0, 0), (1, 0, 0), (0, 0, 1))  # the front plane: the cut is a slanted line, the bottom a line
    shape = part.shape
    sketch = Sketch(SketchPlane((0, 0, 0), (math.cos(0.3), 0, math.sin(0.3)), (0, 1, 0)))
    for edge in projection.project_shape_edges(shape, sketch.plane):
        ops.add_linked_curves(sketch, convert_sources_for_edge(shape, sketch.plane, edge.index, edge.curves))
    assert sketch.ellipses
    for ellipse in sketch.ellipses:
        t0, sweep = sketch.ellipse_span(ellipse)
        assert 0 < sweep <= spl.TWO_PI + 1e-9


def test_converted_spline_edge_is_a_linked_spline_that_follows_its_sketch():
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    profile = _top()
    profile.add_spline_xy([(20 * math.cos(a) * (1 + 0.2 * math.cos(3 * a)), 12 * math.sin(a)) for a in [k * math.pi / 4 for k in range(8)]], closed=True)
    sk_id = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": profile.to_dict()}}).data["feature_id"]
    session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sk_id, "depth": 5}})
    part = session.document.parts[0]
    shape = part.shape
    plane = SketchPlane((0, 0, 5), (1, 0, 0), (0, 1, 0))  # the top face
    sketch = Sketch(plane)
    spline_edges = 0
    for edge in projection.project_shape_edges(shape, plane):
        if shape.Edges()[edge.index].geomType() != "BSPLINE":
            continue
        pairs = convert_sources_for_edge(shape, plane, edge.index, edge.curves)
        if pairs and pairs[0][0][0] == "spline":
            ops.add_linked_curves(sketch, pairs)
            spline_edges += 1
    assert spline_edges >= 1 and sketch.splines and all(s.id in sketch.converted for s in sketch.splines)
    assert solve_sketch(sketch).status == "ok"
    bbox = sketch.bounding_box()
    assert bbox is not None and bbox[2] - bbox[0] > 25


# -- solver fixes ----------------------------------------------------------------------------------


def test_resolving_a_satisfied_sketch_with_point_on_line_tangent_and_ellipse_does_not_drift():
    sketch = _top()
    line, a, b = sketch.add_line_xy(0, 0, 20, 0)
    p = sketch.add_point(7.0, 0.0)
    sketch.add_constraint("point_on", [p, line])
    cid, center = sketch.add_circle_xy(10, 8, 8)
    sketch.add_constraint("tangent", [line, cid])
    el = sketch.add_ellipse_xy((0, 30), (20, 30), (0, 40), start=(14, 37), end=(-14, 37))
    before = {pt.id: (pt.x, pt.y) for pt in sketch.points}
    for _ in range(5):
        result = solve_sketch(sketch, apply=True)
        assert result.status == "ok"
    for pt in sketch.points:
        assert (pt.x, pt.y) == pytest.approx(before[pt.id], abs=1e-6)
    assert sketch.get(cid).radius == pytest.approx(8.0, abs=1e-6)


def test_point_to_line_distance_keeps_the_side_the_point_is_on():
    sketch = _top()
    line, a, b = sketch.add_line_xy(0, 0, 20, 0)
    for pid_ in (a, b):
        sketch.add_constraint("fixed", [pid_])
    above = sketch.add_point(5.0, 3.0)
    below = sketch.add_point(15.0, -3.0)
    sketch.add_constraint("distance", [above, line], 8.0)
    sketch.add_constraint("distance", [below, line], 8.0)
    assert solve_sketch(sketch, apply=True).status == "ok"
    assert sketch.get(above).y == pytest.approx(8.0, abs=1e-9)
    assert sketch.get(below).y == pytest.approx(-8.0, abs=1e-9)
    for c in sketch.constraints:  # editing the values keeps the sides too
        if c.type == "distance":
            sketch.set_constraint_value(c.id, 12.0)
    assert solve_sketch(sketch, apply=True).status == "ok"
    assert sketch.get(above).y == pytest.approx(12.0, abs=1e-9) and sketch.get(below).y == pytest.approx(-12.0, abs=1e-9)


def test_closing_and_opening_a_spline():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10)])
    sketch.set_spline_closed(sid, True)
    assert sketch.get(sid).closed and len(sketch.spline_segments(sid)) == 4
    sketch.set_spline_closed(sid, False)
    assert not sketch.get(sid).closed
    two, _ = sketch.add_spline_xy([(0, 20), (10, 25)])
    with pytest.raises(SketchError, match="三個點"):
        sketch.set_spline_closed(two, True)
