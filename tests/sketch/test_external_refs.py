"""Linked external references: dimensions to model geometry follow upstream changes (wave G)."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
from shincad.kernel.references import face_reference
from shincad.kernel.topology import list_faces
from shincad.sketch.external import (
    ExternalReferenceError,
    collect_items,
    distance_to,
    orient_line_for_point,
    pick_item,
    refresh_externals,
    resolve_source,
)
from shincad.sketch.features import effective_sketch_data, external_env_for_part
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.solver import solve_sketch


def _block(width=40.0, depth=30.0, height=10.0):
    """A block with its corner at the origin (top plane sketch, extruded up)."""
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, width, depth)
    sk = session.execute(
        "feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    ).data["feature_id"]
    ex = session.execute(
        "feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": height}}
    ).data["feature_id"]
    return session, session.document.parts[0], pid, sk, ex


def _front_sketch(session, part, pid, circle=(20.0, 5.0, 2.0)):
    """Circle on the front plane (sketch x = world X, y = world Z) with externals + two dimensions."""
    plane = SketchPlane.named("front")
    sketch = Sketch(plane)
    cid, centre = sketch.add_circle_xy(*circle)
    env, listing = external_env_for_part(part)
    items = collect_items(plane, env, listing)
    # the block's right edge x = 40 (a vertical line on the front plane) and its top edge z = 10
    vertical = next(i for i in items if i.kind == "line" and i.label == "模型邊線"
                    and abs(i.geometry[1][0] - 40) < 1e-9 and abs(i.geometry[2][0] - 40) < 1e-9)
    top = next(i for i in items if i.kind == "line" and i.label == "模型邊線"
               and abs(i.geometry[1][1] - 10) < 1e-9 and abs(i.geometry[2][1] - 10) < 1e-9)
    v_id = sketch.add_external(vertical.geometry, vertical.source)
    t_id = sketch.add_external(top.geometry, top.source)
    orient_line_for_point(sketch, v_id, centre)
    orient_line_for_point(sketch, t_id, centre)
    sketch.add_constraint("distance", [centre, v_id], 15.0)
    sketch.add_constraint("distance", [centre, t_id], 4.0)
    assert solve_sketch(sketch, apply=True).status == "ok"
    r = session.execute(
        "feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    )
    assert r.ok and r.data["state"] == "ok", r.data
    return r.data["feature_id"], cid, centre, v_id, t_id


def _centre(part, sk, centre_id):
    sketch = Sketch.from_dict(effective_sketch_data(part.find(sk).params, part.resolved.get(sk)))
    point = sketch.get(centre_id)
    return point.x, point.y


def test_externals_roundtrip_and_old_sketches_are_unchanged():
    plane = SketchPlane.named("top")
    plain = Sketch(plane)
    plain.add_rectangle(0, 0, 5, 5)
    assert "externals" not in plain.to_dict()  # files without references stay as they were
    sketch = Sketch(plane)
    pt = sketch.add_external(("point", (3.0, 4.0)), {"type": "origin"})
    line = sketch.add_external(("line", (0, 0), (10, 0)), {"type": "datum_axis", "name": "x"})
    again = Sketch.from_dict(sketch.to_dict())
    assert again.externals == sketch.externals == {pt: {"type": "origin"}, line: {"type": "datum_axis", "name": "x"}}
    assert again.is_external(pt) and again.is_external(sketch.get(line).p1)
    # the same source never makes a second entity
    assert sketch.add_external(("point", (3.0, 4.0)), {"type": "origin"}) == pt
    # a reference does not make the sketch bigger
    assert sketch.bounding_box() is None
    with pytest.raises(Exception):
        Sketch.from_dict({**sketch.to_dict(), "externals": [{"id": "nope", "source": {"type": "origin"}}]})


def test_removing_a_reference_removes_its_dimensions():
    sketch = Sketch(SketchPlane.named("top"))
    ext = sketch.add_external(("point", (0.0, 0.0)), {"type": "origin"})
    own = sketch.add_point(5, 5)
    cid = sketch.add_constraint("distance", [own, ext], 7.0)
    removed = sketch.remove_entity(ext)
    assert cid in removed and ext not in sketch.entities and not sketch.externals
    assert not sketch.constraints
    # unused references are dropped on request, used ones stay
    a = sketch.add_external(("point", (1.0, 1.0)), {"type": "vertex", "edge": {}, "near": [1, 1, 0]})
    b = sketch.add_external(("point", (2.0, 2.0)), {"type": "origin"})
    sketch.add_constraint("distance", [own, b], 3.0)
    assert a in sketch.remove_unused_externals()
    assert sketch.externals.keys() == {b}


def test_solver_holds_references_fixed_and_moves_the_sketch_entity():
    sketch = Sketch(SketchPlane.named("front"))
    ext = sketch.add_external(("line", (15, -5), (15, 20)), {"type": "datum_plane", "name": "right"})
    _, centre = sketch.add_circle_xy(5, 5, 2)
    sketch.add_constraint("distance", [centre, ext], 7.0)
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok"
    assert sketch.get(centre).x in (pytest.approx(22.0), pytest.approx(8.0))
    line = sketch.get(ext)
    assert (sketch.get(line.p1).x, sketch.get(line.p2).x) == (15, 15)  # untouched


def test_external_arc_does_not_make_the_solver_inconsistent():
    sketch = Sketch(SketchPlane.named("top"))
    arc = sketch.add_external(("arc", (0, 0), (10, 0), (0, 10)), {"type": "edge", "ref": {}})
    _, centre = sketch.add_circle_xy(20, 20, 2)
    sketch.add_constraint("distance", [centre, sketch.get(arc).center], 30.0)
    result = solve_sketch(sketch, apply=True)
    assert result.status == "ok"
    assert (sketch.get(sketch.get(arc).end).x, sketch.get(sketch.get(arc).end).y) == (0, 10)


def test_dimensions_to_model_edges_follow_a_change_of_the_block():
    session, part, pid, base_sketch, extrude = _block()
    sk, _, centre, v_id, t_id = _front_sketch(session, part, pid)
    x, z = _centre(part, sk, centre)
    assert (x, z) == pytest.approx((25.0, 6.0))  # 15 left of x = 40, 4 below z = 10
    # edit the block: wider and taller -> the edges move and the circle follows
    session.execute("feature_edit", {"part_id": pid, "feature_id": base_sketch, "params": {
        "sketch": _rect_data(60.0, 30.0)}})
    session.execute("feature_edit", {"part_id": pid, "feature_id": extrude, "params": {"depth": 16}})
    assert part.statuses[sk].state == "ok", part.statuses[sk].message
    assert _centre(part, sk, centre) == pytest.approx((45.0, 12.0))
    # the saved parameters still hold the old numbers; the resolved sketch carries the new ones
    stored = Sketch.from_dict(part.find(sk).params["sketch"])
    assert (stored.get(centre).x, stored.get(centre).y) == pytest.approx((25.0, 6.0))
    ext = Sketch.from_dict(effective_sketch_data(part.find(sk).params, part.resolved[sk]))
    line = ext.get(v_id)
    assert ext.get(line.p1).x == pytest.approx(60.0)


def _rect_data(width, depth):
    s = Sketch(SketchPlane.named("top"))
    s.add_rectangle(0, 0, width, depth)
    return s.to_dict()


def test_downstream_features_use_the_followed_sketch():
    session, part, pid, base_sketch, extrude = _block()
    sk, cid, centre, _, _ = _front_sketch(session, part, pid)
    # a pocket cut from the front plane (the block starts at y = 0, so the symmetric cut takes 5 mm of it)
    cut = session.execute(
        "feature_add",
        {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": 10, "mode": "cut", "end": "symmetric"}},
    )
    assert cut.data["state"] == "ok", cut.data
    volume = part.shape.Volume()
    session.execute("feature_edit", {"part_id": pid, "feature_id": base_sketch, "params": {
        "sketch": _rect_data(60.0, 30.0)}})
    assert part.statuses[cut.data["feature_id"]].state == "ok"
    assert part.shape.Volume() == pytest.approx(60 * 30 * 10 - math.pi * 4 * 5, rel=1e-3)
    assert volume == pytest.approx(40 * 30 * 10 - math.pi * 4 * 5, rel=1e-3)


def test_unresolvable_reference_is_a_chinese_rebuild_error_not_a_crash():
    session, part, pid, base_sketch, extrude = _block()
    sk, *_ = _front_sketch(session, part, pid)
    # shrink the block to nothing like it was: the edge that was picked (a 40-wide block's right edge)
    # cannot be found any more once the part has no solid at all
    session.execute("feature_edit", {"part_id": pid, "feature_id": extrude, "params": {"depth": 10}})
    session.execute("feature_suppress", {"part_id": pid, "feature_id": extrude, "suppressed": True}) \
        if "feature_suppress" in session.registry.names() else None
    part.find(extrude).suppressed = True
    part.rebuild()
    status = part.statuses[sk]
    assert status.state == "error"
    assert "外部參考" in status.message and "懸置" in status.message


def test_missing_reference_names_the_feature_and_the_kind():
    session, part, pid, base_sketch, extrude = _block()
    plane = SketchPlane.named("front")
    sketch = Sketch(plane)
    ref = sketch.add_external(("line", (0, 0), (10, 0)), {"type": "ref_plane", "feature": "gone"})
    _, centre = sketch.add_circle_xy(5, 5, 1)
    sketch.add_constraint("distance", [centre, ref], 3.0)
    r = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert r.data["state"] == "error"
    assert "外部參考" in r.data["message"] and "gone" in r.data["message"]


def test_origin_datum_plane_and_axis_references():
    plane = SketchPlane.named("front")  # x = world X, y = world Z
    env, listing = external_env_for_part(_block()[1])
    assert resolve_source({"type": "origin"}, plane, env) == ("point", (0.0, 0.0))
    right = resolve_source({"type": "datum_plane", "name": "right"}, plane, env)  # the YZ plane seen from the front
    assert right[0] == "line" and right[1][0] == pytest.approx(0) and right[2][0] == pytest.approx(0)
    top = resolve_source({"type": "datum_plane", "name": "top"}, plane, env)
    assert top[1][1] == pytest.approx(0) and top[2][1] == pytest.approx(0)
    with pytest.raises(ExternalReferenceError):  # the front plane is the sketch plane itself: parallel
        resolve_source({"type": "datum_plane", "name": "front"}, plane, env)
    z_axis = resolve_source({"type": "datum_axis", "name": "z"}, plane, env)
    assert z_axis[0] == "line" and z_axis[1][0] == pytest.approx(0) and z_axis[2][0] == pytest.approx(0)
    assert resolve_source({"type": "datum_axis", "name": "y"}, plane, env)[0] == "point"  # end-on


def test_vertices_and_circle_centres_and_picking():
    session, part, pid, *_ = _block()
    plane = SketchPlane.named("front")
    env, listing = external_env_for_part(part)
    items = collect_items(plane, env, listing)
    kinds = {i.label for i in items}
    assert {"原點", "模型頂點", "模型邊線", "上視基準面", "右視基準面"} <= kinds
    # a vertex at (40, 10): picked in the middle of nowhere else
    item = pick_item(items, (40.0, 10.0), 1.0)
    assert item is not None and item.kind == "point" and item.label == "模型頂點"
    source = item.source
    assert source["type"] == "vertex" and source["near"][0] == pytest.approx(40)
    # points beat the edges next to them
    assert pick_item(items, (39.9, 9.9), 1.0).kind == "point"
    # on an edge but away from any vertex: the edge
    assert pick_item(items, (40.0, 5.0), 0.5).kind == "line"
    assert pick_item(items, (100.0, 100.0), 1.0) is None
    assert distance_to(("circle", (0, 0), 5), (3, 0)) == pytest.approx(2)
    assert distance_to(("arc", (0, 0), (5, 0), (0, 5)), (-5, 0)) == pytest.approx(math.dist((-5, 0), (0, 5)))


def test_circular_edge_centre_and_other_sketch_entities():
    session, part, pid, base_sketch, extrude = _block()
    # a hole in the top face makes circular edges
    top_plane = SketchPlane.named("top")
    hole = Sketch(SketchPlane((0, 0, 10), (1, 0, 0), (0, 1, 0)))
    hole.add_circle_xy(12, 9, 3)
    top_face = next(f.index for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9)
    face_ref = {"kind": "face", "selector": face_reference(part.shape, top_face)}
    hs = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": hole.to_dict(), "face_ref": face_ref}}).data["feature_id"]
    hx = session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": hs, "depth": 5, "mode": "cut", "reverse": True}})
    assert hx.data["state"] == "ok", hx.data
    env, listing = external_env_for_part(part)
    items = collect_items(top_plane, env, listing)
    centre_item = next(i for i in items if i.label == "圓形邊線的圓心")
    assert centre_item.geometry[1] == pytest.approx((12, 9))
    assert centre_item.source["type"] == "edge_center"
    # entities of the earlier (hole) sketch are offered too: its circle and its centre
    sketch_items = [i for i in items if i.label.startswith("草圖")]
    assert any(i.kind == "circle" and i.geometry[2] == pytest.approx(3) for i in sketch_items)
    # the circle's centre is the same place as the edge's centre: one point candidate serves both
    assert sum(1 for i in items if i.kind == "point" and i.geometry[1] == pytest.approx((12, 9))) == 1
    # resolving the saved source finds the same place again
    resolved = resolve_source(centre_item.source, top_plane, env)
    assert resolved == ("point", pytest.approx((12, 9)))
    circle_item = next(i for i in sketch_items if i.kind == "circle")
    assert resolve_source(circle_item.source, top_plane, env)[0] == "circle"


def test_angle_to_a_model_edge_follows_too():
    session, part, pid, base_sketch, extrude = _block()
    plane = SketchPlane.named("front")
    sketch = Sketch(plane)
    env, listing = external_env_for_part(part)
    items = collect_items(plane, env, listing)
    top = next(i for i in items if i.kind == "line" and i.label == "模型邊線"
               and abs(i.geometry[1][1] - 10) < 1e-9 and abs(i.geometry[2][1] - 10) < 1e-9)
    t_id = sketch.add_external(top.geometry, top.source)
    line, p1, p2 = sketch.add_line_xy(5, 2, 25, 6)
    sketch.add_constraint("angle", [line, t_id], 30.0)
    assert solve_sketch(sketch, apply=True).status == "ok"
    r = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert r.data["state"] == "ok", r.data
    sk = r.data["feature_id"]
    ext = Sketch.from_dict(effective_sketch_data(part.find(sk).params, part.resolved[sk]))
    a, b = ext.get(p1), ext.get(p2)
    assert abs(math.degrees(math.atan2(b.y - a.y, b.x - a.x))) % 180 == pytest.approx(30.0, abs=1e-6) or \
        abs(math.degrees(math.atan2(b.y - a.y, b.x - a.x))) % 180 == pytest.approx(150.0, abs=1e-6)


def test_the_schema_documents_externals():
    from shincad.core.features import get_feature_type
    from shincad.core.schema import validate

    schema = get_feature_type("sketch").documented_schema()
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_external(("point", (0.0, 0.0)), {"type": "origin"})
    validate({"sketch": sketch.to_dict()}, schema)
    props = schema["properties"]["sketch"]["properties"]
    assert "externals" in props and "懸置" in props["externals"]["description"]
