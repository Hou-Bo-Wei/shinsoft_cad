"""Wave O engine: splines, ellipses / partial ellipses and linked converted entities."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
from shincad.kernel import projection
from shincad.kernel.references import face_plane_frame, face_reference
from shincad.kernel.topology import list_faces
from shincad.sketch import ops
from shincad.sketch import spline as spl
from shincad.sketch.errors import SketchError
from shincad.sketch.external import ExternalReferenceError, convert_sources_for_edge, refresh_externals
from shincad.sketch.features import effective_sketch_data, external_env_for_part
from shincad.sketch.model import Ellipse, Sketch, Spline
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import find_profiles, sketch_to_faces
from shincad.sketch.solver import solve_sketch


def _top() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _part_with_sketch(sketch: Sketch, depth: float = 5.0, mode: str = "add"):
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    sk = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert sk.data["state"] == "ok", sk.data
    ex = session.execute(
        "feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sk.data["feature_id"], "depth": depth, "mode": mode}}
    )
    return session, session.document.parts[0], pid, ex


# -- spline math and model -----------------------------------------------------------------------


def test_spline_passes_through_its_points_and_is_c1():
    pts = [(0.0, 0.0), (10.0, 6.0), (20.0, -4.0), (30.0, 3.0), (40.0, 0.0)]
    segments = spl.bezier_segments(pts)
    assert len(segments) == 4
    for seg, (a, b) in zip(segments, zip(pts, pts[1:])):
        assert seg[0] == pytest.approx(a) and seg[3] == pytest.approx(b)
    for left, right in zip(segments, segments[1:]):  # same tangent direction and speed ratio at the joints
        d1 = spl.bezier_derivative(left, 1.0)
        d2 = spl.bezier_derivative(right, 0.0)
        assert d1[0] / math.hypot(*d1) == pytest.approx(d2[0] / math.hypot(*d2), abs=1e-9)
        assert d1[1] / math.hypot(*d1) == pytest.approx(d2[1] / math.hypot(*d2), abs=1e-9)


def test_closed_spline_through_circle_points_is_nearly_a_circle():
    pts = [(10 * math.cos(2 * math.pi * k / 12), 10 * math.sin(2 * math.pi * k / 12)) for k in range(12)]
    segments = spl.bezier_segments(pts, closed=True)
    assert len(segments) == 12
    assert spl.segments_area(segments) == pytest.approx(math.pi * 100, rel=1e-3)
    radii = [math.hypot(*p) for p in spl.sample_segments(segments, 8)]
    assert max(radii) - min(radii) < 0.05


def test_spline_validation_messages():
    sketch = _top()
    a, b = sketch.add_point(0, 0), sketch.add_point(0, 0)
    with pytest.raises(SketchError, match="重合"):
        sketch.add_spline([a, b])
    with pytest.raises(SketchError, match="至少"):
        sketch.add_spline([a])
    c, d = sketch.add_point(5, 5), sketch.add_point(9, 0)
    with pytest.raises(SketchError, match="至少需要 3"):
        sketch.add_spline([c, d], closed=True)
    assert not sketch.splines


def test_spline_roundtrip_and_old_records():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 5), (20, 0)])
    handle = sketch.add_tangent_handle(sid, 0)
    data = sketch.to_dict()
    again = Sketch.from_dict(data)
    assert again.get(sid) == sketch.get(sid) and again.get(sid).tangents[0] == handle
    # a record written without the optional keys loads with the defaults
    for record in data["entities"]:
        if record["kind"] == "spline":
            for key in ("closed", "tangents", "construction"):
                del record[key]
    plain = Sketch.from_dict(data)
    assert plain.get(sid).tangents == () and plain.get(sid).closed is False


def test_tangent_handle_keeps_the_curve_until_it_moves_and_dies_with_its_spline_only():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 5), (20, 0), (30, 6)])
    before = spl.sample_segments(sketch.spline_segments(sid), 4)
    handle = sketch.add_tangent_handle(sid, 1)
    after = spl.sample_segments(sketch.spline_segments(sid), 4)
    assert [c for p in after for c in p] == pytest.approx([c for p in before for c in p], abs=1e-9)
    sketch.set_geometry(points={handle: (10.0, 25.0)})  # point the tangent up
    bent = sketch.spline_segments(sid)
    assert spl.bezier_derivative(bent[0], 1.0)[0] == pytest.approx(0.0, abs=1e-9)
    removed = sketch.remove_entity(handle)  # deleting the handle only drops it
    assert handle in removed and sid in sketch.entities and sketch.get(sid).tangents == ()
    handle = sketch.add_tangent_handle(sid, 0)
    sketch.remove_entity(pts[2])  # a through-point takes the whole spline with it
    assert sid not in sketch.entities


def test_spline_end_tangent_to_a_line_and_arc_solves():
    sketch = _top()
    sid, pts = sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10)])
    line, p1, p2 = sketch.add_line_xy(-12, 0, -3, 0)
    with pytest.raises(SketchError, match="重合"):  # the ends have to touch first
        sketch.add_constraint("tangent", [sid, line])
    sketch.add_constraint("coincident", [pts[0], p2])
    sketch.add_constraint("fixed", [p1])
    sketch.add_constraint("horizontal", [line])
    sketch.add_constraint("distance", [p1, p2], 9.0)
    assert solve_sketch(sketch, apply=True).status == "ok"
    sketch.add_constraint("tangent", [sid, line])
    handle = sketch.get(sid).tangents[0]
    assert handle
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok", result
    start, h = sketch.get(pts[0]), sketch.get(handle)
    assert h.y == pytest.approx(start.y, abs=1e-6)  # the handle follows the horizontal line
    assert Sketch.from_dict(sketch.to_dict()).get(sid).tangents[0] == handle
    # an arc: the handle ends up perpendicular to the radius
    arc_sketch = _top()
    sid2, pts2 = arc_sketch.add_spline_xy([(10, 0), (20, 8), (30, 3)])
    center = arc_sketch.add_point(0, 0)
    end = arc_sketch.add_point(0, 10)
    arc = arc_sketch.add_arc(center, pts2[0], end)
    arc_sketch.add_constraint("tangent", [sid2, arc])  # shares the point (10, 0)
    assert solve_sketch(arc_sketch, apply=True).status == "ok"
    s2 = arc_sketch.get(sid2)
    h2, p2_ = arc_sketch.get(s2.tangents[0]), arc_sketch.get(pts2[0])
    c_ = arc_sketch.get(center)
    assert (h2.x - p2_.x) * (p2_.x - c_.x) + (h2.y - p2_.y) * (p2_.y - c_.y) == pytest.approx(0.0, abs=1e-5)


# -- ellipse -------------------------------------------------------------------------------------


def test_ellipse_geometry_and_axes():
    sketch = _top()
    eid = sketch.add_ellipse_xy((5, 5), (25, 5), (5, 15))
    ellipse = sketch.get(eid)
    assert isinstance(ellipse, Ellipse) and not ellipse.partial
    geom = sketch.ellipse_geometry(eid)
    assert (geom.a, geom.b) == pytest.approx((20.0, 10.0))
    major, minor = sketch.get(ellipse.major_axis), sketch.get(ellipse.minor_axis)
    assert major.construction and minor.construction
    assert sketch.bounding_box() == pytest.approx((-15.0, -5.0, 25.0, 15.0))
    # a skewed minor point is squared up
    skew = _top()
    e2 = skew.add_ellipse_xy((0, 0), (10, 0), (3, 6))
    assert skew.ellipse_geometry(e2).b == pytest.approx(6.0)
    # deleting the ellipse removes its axes; deleting an axis removes the whole ellipse
    sketch.remove_entity(eid)
    assert not sketch.entities.get(ellipse.major_axis) and not sketch.ellipses
    e3 = skew.add_ellipse_xy((20, 20), (30, 20), (20, 25))
    skew.remove_entity(skew.get(e3).minor_axis)
    assert e3 not in skew.entities


def test_ellipse_dimensions_and_axis_angle():
    sketch = _top()
    eid = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    e = sketch.get(eid)
    sketch.add_constraint("fixed", [e.center])
    sketch.add_constraint("distance", [e.center, e.major], 30.0)  # major radius
    sketch.add_constraint("distance", [e.center, e.minor], 12.0)  # minor radius
    sketch.add_constraint("horizontal", [e.major_axis])  # axis angle
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok" and result.dof == 0
    geom = sketch.ellipse_geometry(eid)
    assert (geom.a, geom.b) == pytest.approx((30.0, 12.0), abs=1e-6)
    assert (geom.ux, geom.uy) == pytest.approx((1.0, 0.0), abs=1e-9)


def test_ellipse_axes_are_kept_square_by_the_solver():
    sketch = _top()
    eid = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    e = sketch.get(eid)
    sketch.add_constraint("fixed", [e.center])
    sketch.add_constraint("fixed", [e.major])
    sketch.add_constraint("distance", [e.center, e.minor], 8.0)
    assert solve_sketch(sketch, apply=True).status == "ok"
    minor = sketch.get(e.minor)
    assert abs(minor.x) < 1e-6 and abs(abs(minor.y) - 8.0) < 1e-6


def test_partial_ellipse_ends_stay_on_the_ellipse_and_take_coincident_relations():
    sketch = _top()
    eid = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10), (20, 0), (-20, 0))
    e = sketch.get(eid)
    assert e.partial
    base = solve_sketch(sketch)
    assert base.status == "ok" and base.dof == 7  # 5 for the ellipse, 1 for each end along the curve
    line, a, b = sketch.add_line_xy(-20, 0, -30, -30)
    sketch.add_constraint("coincident", [a, e.end])
    sketch.add_constraint("fixed", [b])
    sketch.add_constraint("fixed", [e.center])
    sketch.add_constraint("horizontal", [e.major_axis])
    sketch.add_constraint("distance", [e.center, e.major], 20.0)
    sketch.add_constraint("distance", [e.center, e.minor], 10.0)
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok", result
    geom = sketch.ellipse_geometry(eid)
    for pid in (e.start, e.end):
        p = sketch.get(pid)
        on = geom.point(geom.param((p.x, p.y)))
        assert math.hypot(p.x - on[0], p.y - on[1]) < 1e-6
    end, joint = sketch.get(e.end), sketch.get(a)
    assert (end.x, end.y) == pytest.approx((joint.x, joint.y), abs=1e-6)


def test_ellipse_roundtrip_and_copy_and_mirror():
    sketch = _top()
    eid = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10), (10, 8.66), (-10, 8.66))
    again = Sketch.from_dict(sketch.to_dict())
    assert again.get(eid) == sketch.get(eid)
    created = ops.copy_entities(sketch, [eid, sketch.get(eid).major_axis], lambda p: (p[0] + 50.0, p[1]))
    copies = [sketch.get(i) for i in created if isinstance(sketch.get(i), Ellipse)]
    assert len(copies) == 1 and copies[0].partial and copies[0].major_axis
    assert len(sketch.ellipses) == 2 and len(sketch.lines) == 4  # two axes each, none doubled
    axis = sketch.add_line_xy(100, -50, 100, 50, construction=True)[0]
    mirrored = ops.mirror_entities(sketch, [eid], axis)
    assert any(isinstance(sketch.get(i), Ellipse) for i in mirrored)


def test_trim_extend_offset_of_splines_and_ellipses_work_since_wave_s_and_still_explain_failures():
    sketch = _top()
    sid, _ = sketch.add_spline_xy([(0, 0), (10, 5), (20, 0)])
    eid = sketch.add_ellipse_xy((0, 30), (20, 30), (0, 40))
    with pytest.raises(SketchError, match="沒有可以接觸"):  # nothing to extend to
        ops.extend_at(sketch, sid, (0, 0))
    with pytest.raises(SketchError, match="沒有端點"):  # a whole ellipse has no ends
        ops.extend_at(sketch, eid, (20, 30))
    assert len(ops.offset_entities(sketch, [sid], 2.0, (10, 8))) == 1
    assert ops.trim_at(sketch, sid, (10, 5)) == "刪除"  # nobody crosses it: it goes whole
    assert ops.trim_at(sketch, eid, (20, 30)) == "刪除"


# -- profiles and features -----------------------------------------------------------------------


def test_extrude_a_closed_spline():
    sketch = _top()
    pts = [(10 * math.cos(2 * math.pi * k / 12), 10 * math.sin(2 * math.pi * k / 12)) for k in range(12)]
    sketch.add_spline_xy(pts, closed=True)
    ps = find_profiles(sketch)
    assert len(ps.profiles) == 1 and not ps.open_entities
    assert ps.profiles[0].area == pytest.approx(spl.segments_area(spl.bezier_segments(pts, True)))
    session, part, pid, ex = _part_with_sketch(sketch, depth=5.0)
    assert ex.data["state"] == "ok", ex.data
    assert part.shape.Volume() == pytest.approx(ps.profiles[0].area * 5.0, rel=1e-4)  # OCC integrates B-splines loosely


def test_extrude_an_ellipse_and_cut_with_a_dimensioned_one():
    sketch = _top()
    eid = sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    e = sketch.get(eid)
    sketch.add_constraint("fixed", [e.center])
    sketch.add_constraint("horizontal", [e.major_axis])
    sketch.add_constraint("distance", [e.center, e.major], 20.0)
    sketch.add_constraint("distance", [e.center, e.minor], 10.0)
    assert solve_sketch(sketch, apply=True).fully_defined
    session, part, pid, ex = _part_with_sketch(sketch, depth=4.0)
    assert ex.data["state"] == "ok", ex.data
    assert part.shape.Volume() == pytest.approx(math.pi * 20 * 10 * 4, rel=1e-6)
    # a smaller dimensioned ellipse cut through it
    pocket = _top()
    pe = pocket.add_ellipse_xy((0, 0), (10, 0), (0, 4))
    pocket_e = pocket.get(pe)
    pocket.add_constraint("fixed", [pocket_e.center])
    pocket.add_constraint("horizontal", [pocket_e.major_axis])
    pocket.add_constraint("distance", [pocket_e.center, pocket_e.major], 10.0)
    pocket.add_constraint("distance", [pocket_e.center, pocket_e.minor], 4.0)
    assert solve_sketch(pocket, apply=True).fully_defined
    sk = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": pocket.to_dict()}})
    cut = session.execute(
        "feature_add",
        {"part_id": pid, "type": "extrude", "params": {"sketch": sk.data["feature_id"], "depth": 4, "mode": "cut"}},
    )
    assert cut.data["state"] == "ok", cut.data
    assert part.shape.Volume() == pytest.approx(math.pi * (20 * 10 - 10 * 4) * 4, rel=1e-6)


def test_profiles_from_partial_ellipse_and_spline_bounded_regions():
    half = _top()
    eid = half.add_ellipse_xy((0, 0), (20, 0), (0, 10), (20, 0), (-20, 0))
    e = half.get(eid)
    half.add_line(e.end, e.start)
    (face,) = sketch_to_faces(half)
    assert face.Area() == pytest.approx(math.pi * 20 * 10 / 2, rel=1e-6)
    region = _top()
    sid, pts = region.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 0)])
    region.add_line(pts[-1], pts[0])
    ps = find_profiles(region)
    assert len(ps.profiles) == 1 and ps.profiles[0].area == pytest.approx(122.06, abs=0.05)
    session, part, pid, ex = _part_with_sketch(region, depth=2.0)
    assert ex.data["state"] == "ok", ex.data
    assert part.shape.Volume() == pytest.approx(ps.profiles[0].area * 2.0, rel=5e-3)


def test_spline_loop_with_a_circular_hole_and_a_crossing_is_reported():
    sketch = _top()
    pts = [(15 * math.cos(2 * math.pi * k / 8), 15 * math.sin(2 * math.pi * k / 8)) for k in range(8)]
    sketch.add_spline_xy(pts, closed=True)
    sketch.add_circle_xy(0, 0, 4)
    ps = find_profiles(sketch)
    assert len(ps.profiles) == 1 and len(ps.profiles[0].holes) == 1
    bad = _top()
    bad.add_spline_xy([(0, 0), (14, 10), (10, 0), (0, 12)], closed=True)  # a bow tie crosses itself
    with pytest.raises(Exception, match="自交|面積"):
        find_profiles(bad)


def test_ai_can_write_splines_and_ellipses_into_a_sketch():
    sketch = _top()
    sketch.add_spline_xy([(0, 0), (10, 8), (20, 0)])
    sketch.add_ellipse_xy((0, 40), (10, 40), (0, 45))
    data = sketch.to_dict()
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    r = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": data}})
    assert r.data["state"] == "ok"
    from shincad.core.features import get_feature_type

    description = get_feature_type("sketch").documented_schema()["properties"]["sketch"]["properties"]["entities"]["description"]
    assert "spline" in description and "ellipse" in description and "雲形線" in description and "橢圓" in description


# -- linked 轉換圖元 ------------------------------------------------------------------------------


def _block(width=40.0, depth=30.0, height=10.0):
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, width, depth)
    base = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}}).data["feature_id"]
    ex = session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": base, "depth": height}}).data["feature_id"]
    return session, session.document.parts[0], pid, base, ex


def _rect(width, depth) -> dict:
    s = Sketch(SketchPlane.named("top"))
    s.add_rectangle(0, 0, width, depth)
    return s.to_dict()


def _convert_top_face(session, part, pid, on_face: bool = True) -> tuple[str, Sketch]:
    """Convert the edges of the block's top face (sketch on that face) or of its bottom face (sketch on the top datum plane)."""
    shape = part.shape
    top = next(f for f in list_faces(shape) if f.normal and f.normal[2] * (1 if on_face else -1) > 0.9)
    frame = face_plane_frame(shape, top.index)
    sketch = Sketch(SketchPlane(frame.origin, frame.x_dir, frame.y_dir) if on_face else SketchPlane.named("top"))
    items = []
    for edge in projection.project_shape_edges(shape, sketch.plane):
        if top.index in edge.faces:
            items.extend(convert_sources_for_edge(shape, sketch.plane, edge.index, edge.curves))
    created = ops.add_linked_curves(sketch, items)
    assert len(created) == 4 and all(sketch.get(i).construction is False for i in created)
    params: dict = {"sketch": sketch.to_dict()}
    if on_face:
        params["face_ref"] = {"kind": "face", "selector": face_reference(shape, top.index)}
    r = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": params})
    assert r.data["state"] == "ok", r.data
    return r.data["feature_id"], sketch


def test_converted_entities_are_ordinary_geometry_linked_to_the_model():
    session, part, pid, base, ex = _block()
    sk, sketch = _convert_top_face(session, part, pid)
    assert len(sketch.converted) == 4 and sketch.externals.keys() == sketch.converted
    assert sketch.bounding_box() is not None and not sketch.reference_members()
    profiles = find_profiles(sketch)
    assert len(profiles.profiles) == 1 and profiles.profiles[0].area == pytest.approx(40 * 30)
    # saved with a "convert" flag, loaded back the same
    again = Sketch.from_dict(sketch.to_dict())
    assert again.converted == sketch.converted
    assert all(item.get("convert") for item in sketch.to_dict()["externals"])
    # the solver keeps them where the model put them
    assert solve_sketch(again, apply=True).status == "ok"


def test_converted_sketch_follows_the_block_and_extrudes_a_boss_on_it():
    session, part, pid, base, ex = _block()
    sk, _ = _convert_top_face(session, part, pid)
    boss = session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": 5}})
    assert boss.data["state"] == "ok", boss.data
    assert part.shape.Volume() == pytest.approx(40 * 30 * 15, rel=1e-6)
    session.execute("feature_edit", {"part_id": pid, "feature_id": base, "params": {"sketch": _rect(60.0, 30.0)}})
    assert part.statuses[sk].state == "ok", part.statuses[sk].message
    assert part.statuses[boss.data["feature_id"]].state == "ok"
    assert part.shape.Volume() == pytest.approx(60 * 30 * 15, rel=1e-6)
    resolved = Sketch.from_dict(effective_sketch_data(part.find(sk).params, part.resolved[sk]))
    assert resolved.bounding_box()[2] - resolved.bounding_box()[0] == pytest.approx(60.0)
    stored = Sketch.from_dict(part.find(sk).params["sketch"])
    assert stored.bounding_box()[2] - stored.bounding_box()[0] == pytest.approx(40.0)  # the file keeps the old copy


def test_dangling_converted_source_gives_a_clear_error_and_break_link_frees_it():
    session, part, pid, base, ex = _block()
    sk, sketch = _convert_top_face(session, part, pid, on_face=False)
    part.find(ex).suppressed = True  # the block disappears: every source edge is gone
    part.rebuild()
    status = part.statuses[sk]
    assert status.state == "error"
    assert "轉換圖元" in status.message and "懸置" in status.message and "模型邊線" in status.message
    # unlinked, the sketch no longer asks the model for anything
    freed = sketch.copy()
    ids = freed.break_links()
    assert len(ids) == 4 and not freed.externals and not freed.converted
    assert len(find_profiles(freed).profiles) == 1  # the geometry stays where it was
    with pytest.raises(ExternalReferenceError):
        refresh_externals(sketch, external_env_for_part(part, sk)[0])


def test_old_sketches_with_plain_converted_geometry_load_and_stay_unlinked():
    sketch = _top()
    ops.add_projected_curves(sketch, [("line", (0, 0), (10, 0)), ("line", (10, 0), (10, 5))])
    data = sketch.to_dict()
    assert "externals" not in data
    again = Sketch.from_dict(data)
    assert not again.converted and not again.externals
