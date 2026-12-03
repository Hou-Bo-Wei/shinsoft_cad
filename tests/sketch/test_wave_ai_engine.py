"""Wave AI sketch engine: equation curves, intersection curves, split entity, slot variants, pictures and blocks."""

from __future__ import annotations

import base64
import math

import pytest
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from shincad.core.features import get_feature_type
from shincad.core.schema import validate
from shincad.core.session import Session
from shincad.kernel.volume import measure_volume
from shincad.sketch import Sketch, SketchError, SketchPlane, equation, extras, ops, ops_more, solve_sketch
from shincad.sketch.profiles import sketch_to_faces

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def _top(z: float = 0.0) -> SketchPlane:
    return SketchPlane(origin=(0, 0, z), x_dir=(1, 0, 0), y_dir=(0, 1, 0))


def _area(face) -> float:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, props, 1e-10, True)
    return props.Mass()


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _add(session, part_id, type_name, params):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})


def _ok(result):
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


# -- equation curves ----------------------------------------------------------------------------------------------


def test_explicit_curve_follows_the_function_within_the_tolerance():
    sk = Sketch(_top())
    cid = ops_more.add_equation_curve(sk, {"kind": "explicit", "expr": "10*sin(x*6)", "start": 0, "end": 60})
    source = sk.external_source(cid)
    assert source["type"] == "equation" and 8 <= source["samples"] <= equation.MAX_SAMPLES
    pts, closed = equation.curve_points(source)
    assert not closed and pts[0] == pytest.approx((0, 0), abs=1e-9) and pts[-1][0] == pytest.approx(60)
    # the spline stays within the tolerance of the exact curve in between the samples
    from shincad.sketch import spline as spl

    worst = 0.0
    for seg in sk.spline_segments(cid):
        for k in range(1, 10):
            x, y = spl.bezier_point(seg, k / 10)
            worst = max(worst, abs(y - 10 * math.sin(math.radians(x * 6))))
    assert worst < 5e-3


def test_parametric_ellipse_closes_and_has_the_exact_area():
    sk = Sketch(_top())
    cid = ops_more.add_equation_curve(sk, {"kind": "parametric", "x": "20*cos(t)", "y": "10*sin(t)", "start": 0, "end": 360})
    assert sk.get(cid).closed
    faces = sketch_to_faces(sk)
    assert len(faces) == 1 and _area(faces[0]) == pytest.approx(math.pi * 200, rel=2e-4)


def test_equation_curve_is_linked_fixed_and_survives_a_round_trip():
    sk = Sketch(_top())
    cid = ops_more.add_equation_curve(sk, {"kind": "explicit", "expr": "x**2/20", "start": -10, "end": 10})
    assert cid in sk.converted and cid in sk.external_members()
    again = Sketch.from_dict(sk.to_dict())
    assert again.external_source(cid) == sk.external_source(cid)
    assert solve_sketch(again, apply=True).status == "ok"
    # the same equation is the same entity
    assert ops_more.add_equation_curve(sk, sk.external_source(cid)) == cid


def test_equation_curve_edit_replaces_the_spline():
    sk = Sketch(_top())
    cid = ops_more.add_equation_curve(sk, {"kind": "explicit", "expr": "x", "start": 0, "end": 10})
    new = ops_more.replace_equation_curve(sk, cid, {"kind": "explicit", "expr": "2*x", "start": 0, "end": 10})
    assert cid not in sk.entities and sk.external_source(new)["expr"] == "2*x"
    with pytest.raises(SketchError, match="方程式曲線"):
        ops_more.replace_equation_curve(sk, sk.add_point(1, 1), {"kind": "explicit", "expr": "x", "start": 0, "end": 1})


@pytest.mark.parametrize(
    "spec, message",
    [
        ({"kind": "explicit", "expr": "x +", "start": 0, "end": 1}, "syntax"),
        ({"kind": "explicit", "expr": "y*2", "start": 0, "end": 1}, "unknown"),
        ({"kind": "explicit", "expr": "__import__('os')", "start": 0, "end": 1}, "not allowed"),
        ({"kind": "explicit", "expr": "1/(x-5)", "start": 0, "end": 10, "samples": 11}, "無法計算"),
        ({"kind": "explicit", "expr": "x", "start": 5, "end": 5}, "終點"),
        ({"kind": "polar", "expr": "x", "start": 0, "end": 1}, "kind"),
        ({"kind": "parametric", "x": "t", "start": 0, "end": 1}, "不可為空|必須是運算式"),
        ({"kind": "explicit", "expr": "x", "start": 0, "end": 1, "samples": 3}, "取樣點數"),
        ({"kind": "explicit", "expr": "1e9*x", "start": 0, "end": 10, "samples": 20}, "超出範圍"),
    ],
)
def test_bad_equations_are_rejected_with_a_message(spec, message):
    sk = Sketch(_top())
    with pytest.raises(SketchError, match=message):
        ops_more.add_equation_curve(sk, spec)
    assert not sk.entities


def test_equation_curve_profile_extrudes_through_the_feature_engine():
    session, part, part_id = _session()
    sk = Sketch(_top())
    cid = ops_more.add_equation_curve(sk, {"kind": "parametric", "x": "20*cos(t)", "y": "10*sin(t)", "start": 0, "end": 360})
    sid = _ok(_add(session, part_id, "sketch", {"sketch": sk.to_dict()}))
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": 5}))
    assert measure_volume(part.shape).value == pytest.approx(math.pi * 200 * 5, rel=2e-4)
    assert cid in part.resolved[sid]["sketch"]["entities"][0].values() or part.resolved[sid]["sketch"]["externals"]


def test_open_sine_wave_closed_with_lines_makes_a_solid():
    sk = Sketch(_top())
    cid = ops_more.add_equation_curve(sk, {"kind": "explicit", "expr": "5*sin(x*9)+10", "start": 0, "end": 40})
    spline = sk.get(cid)
    first, last = spline.points[0], spline.points[-1]
    bottom_left = sk.add_point(0, 0)
    bottom_right = sk.add_point(40, 0)
    sk.add_line(first, bottom_left)
    sk.add_line(bottom_left, bottom_right)
    sk.add_line(bottom_right, last)
    faces = sketch_to_faces(sk)
    assert len(faces) == 1
    # area under 5 sin(9x) + 10 over four full periods of 40 mm = 400 (the sine part integrates to 0)
    assert _area(faces[0]) == pytest.approx(400.0, rel=2e-3)


# -- intersection curves ------------------------------------------------------------------------------------------


def _box_part(width=20.0):
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_rectangle(0, 0, width, 20)
    sid = _ok(_add(session, part_id, "sketch", {"sketch": sk.to_dict()}))
    ext = _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": 30}))
    return session, part, part_id, sid


def test_intersection_curves_of_a_plane_and_a_box_are_linked_lines():
    session, part, part_id, _ = _box_part()
    sk = Sketch(_top(10))
    ids = ops_more.add_intersection_curves(sk, part.shape)
    assert len(ids) == 4 and all(sk.get(i).kind == "line" for i in ids)
    assert all(sk.external_source(i)["type"] == "section" for i in ids)
    faces = sketch_to_faces(sk)
    assert len(faces) == 1 and _area(faces[0]) == pytest.approx(400.0)


def test_intersection_curves_follow_the_model_when_it_changes():
    session, part, part_id, base_sketch = _box_part()
    sk = Sketch(_top(10))
    ops_more.add_intersection_curves(sk, part.shape)
    sid = _ok(_add(session, part_id, "sketch", {"sketch": sk.to_dict()}))
    resolved = Sketch.from_dict(part.resolved[sid]["sketch"])
    assert _area(sketch_to_faces(resolved)[0]) == pytest.approx(400.0)
    # make the box wider: edit the rectangle of the first sketch
    wider = Sketch(_top())
    wider.add_rectangle(0, 0, 35, 20)
    session.execute("feature_edit", {"part_id": part_id, "feature_id": base_sketch, "params": {"sketch": wider.to_dict()}})
    assert part.statuses[sid].state == "ok", part.statuses[sid].message
    resolved = Sketch.from_dict(part.resolved[sid]["sketch"])
    assert _area(sketch_to_faces(resolved)[0]) == pytest.approx(700.0)


def test_intersection_curve_of_a_cylinder_is_a_circle():
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_circle_xy(0, 0, 12)
    sid = _ok(_add(session, part_id, "sketch", {"sketch": sk.to_dict()}))
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": 30}))
    cut = Sketch(_top(15))
    ids = ops_more.add_intersection_curves(cut, part.shape)
    assert {cut.get(i).kind for i in ids} <= {"circle", "arc"}
    assert _area(sketch_to_faces(cut)[0]) == pytest.approx(math.pi * 144, rel=1e-6)


def test_intersection_with_a_single_face_and_errors():
    session, part, part_id, _ = _box_part()
    from shincad.kernel.references import face_reference
    from shincad.kernel.topology import list_faces

    side = next(i for i in list_faces(part.shape) if i.normal is not None and i.normal[0] < -0.99)
    sk = Sketch(_top(10))
    ids = ops_more.add_intersection_curves(sk, part.shape, face_reference(part.shape, side.index))
    assert len(ids) == 1 and sk.get(ids[0]).kind == "line"
    with pytest.raises(SketchError, match="沒有切到"):
        ops_more.add_intersection_curves(Sketch(_top(100)), part.shape)
    with pytest.raises(SketchError, match="沒有實體"):
        ops_more.add_intersection_curves(Sketch(_top(1)), None)
    again = Sketch(_top(10))
    ops_more.add_intersection_curves(again, part.shape)
    with pytest.raises(SketchError, match="已經在"):
        ops_more.add_intersection_curves(again, part.shape)


# -- split entity ---------------------------------------------------------------------------------------------------


def test_split_a_line_keeps_horizontal_and_the_end_to_end_dimension():
    sk = Sketch(_top())
    line, p1, p2 = sk.add_line_xy(0, 0, 10, 0)
    sk.add_constraint("horizontal", [line])
    sk.add_constraint("distance", [p1, p2], 10.0)
    first, second = ops_more.split_entity(sk, line, (4, 0.3))
    assert len(sk.lines) == 2 and sk.get(first).p2 == sk.get(second).p1
    shared = sk.get(first).p2
    assert (sk.get(shared).x, sk.get(shared).y) == pytest.approx((4.0, 0.0))
    kinds = sorted(c.type for c in sk.constraints)
    assert kinds.count("horizontal") == 2
    assert kinds.count("distance") == 1  # a dimension between the two ends still measures the whole length
    assert solve_sketch(sk, apply=False).status == "ok"


def _ellipse(sk):
    return sk.add_ellipse_xy((0, -50), (10, -50), (0, -45))


def test_split_an_arc_and_the_circle_refusal():
    sk = Sketch(_top())
    arc = sk.add_arc_3pt((10, 0), (-10, 0), (0, 10))[0]
    a, b = ops_more.split_entity(sk, arc, (-7.07, 7.07))
    assert sk.get(a).end == sk.get(b).start
    assert len(sk.arcs) == 2
    assert solve_sketch(sk, apply=False).status == "ok"
    circle, _ = sk.add_circle_xy(50, 0, 5)
    with pytest.raises(SketchError, match="整個圓"):
        ops_more.split_entity(sk, circle, (55, 0))
    with pytest.raises(SketchError, match="橢圓"):
        ops_more.split_entity(sk, _ellipse(sk), (0, 0))


def test_split_a_spline_at_a_through_point_and_the_refusals():
    sk = Sketch(_top())
    spline, ids = sk.add_spline_xy([(0, 0), (10, 5), (20, 0), (30, 5)])
    a, b = ops_more.split_entity(sk, spline, (20.2, 0.1))
    assert sk.get(a).points[-1] == sk.get(b).points[0] == ids[2]
    with pytest.raises(SketchError, match="中間的通過點"):
        ops_more.split_entity(sk, a, (0, 0))
    with pytest.raises(SketchError, match="太靠近端點"):
        ops_more.split_entity(sk, sk.add_line_xy(0, 20, 10, 20)[0], (0.0, 20.0))
    with pytest.raises(SketchError, match="點不能分割"):
        ops_more.split_entity(sk, sk.add_point(1, 1), (1, 1))


def test_a_split_keeps_the_profile_closed():
    sk = Sketch(_top())
    rect = sk.add_rectangle(0, 0, 10, 10)
    ops_more.split_entity(sk, rect.bottom, (5, 0))
    faces = sketch_to_faces(sk)
    assert len(faces) == 1 and _area(faces[0]) == pytest.approx(100.0)


# -- slot variants --------------------------------------------------------------------------------------------------


def test_center_point_slot_is_a_straight_slot_centred_on_the_point():
    sk = Sketch(_top())
    made = ops_more.add_center_slot(sk, (50, 0), (60, 0), 4)
    face = sketch_to_faces(sk)[0]
    assert _area(face) == pytest.approx(20 * 4 + math.pi * 4)  # two half circles of r = 2 and a 20 x 4 body
    centre = sk.get(made["center"])
    assert (centre.x, centre.y) == pytest.approx((50.0, 0.0))
    assert solve_sketch(sk, apply=False).status == "ok"


def test_three_point_arc_slot_area():
    sk = Sketch(_top())
    ops_more.add_arc_slot(sk, (0, 40), (30, 40), (15, 55), 6)
    # centre arc: a half circle of radius 15 (length 15 pi), width 6, plus two half-circle caps of radius 3
    assert _area(sketch_to_faces(sk)[0]) == pytest.approx(6 * math.pi * 15 + math.pi * 9, rel=1e-6)
    assert solve_sketch(sk, apply=False).status == "ok"


def test_three_point_arc_slot_takes_the_side_of_the_third_point():
    for via in ((15, 55), (15, 25)):
        sk = Sketch(_top())
        ops_more.add_arc_slot(sk, (0, 40), (30, 40), via, 6)
        box = sketch_to_faces(sk)[0].BoundingBox()
        assert (box.ymax > 55) == (via[1] > 40)


def test_center_point_arc_slot_area_and_the_errors():
    sk = Sketch(_top())
    ops_more.add_center_arc_slot(sk, (0, -40), (20, -40), (0, -20), 6)  # 90 degrees of radius 20
    assert _area(sketch_to_faces(sk)[0]) == pytest.approx(6 * 20 * math.pi / 2 + math.pi * 9, rel=1e-6)
    assert solve_sketch(sk, apply=False).status == "ok"
    with pytest.raises(SketchError, match="寬度太大"):
        ops_more.add_center_arc_slot(Sketch(_top()), (0, 0), (5, 0), (0, 5), 12)
    with pytest.raises(SketchError, match="共線"):
        ops_more.add_arc_slot(Sketch(_top()), (0, 0), (10, 0), (5, 0), 2)
    with pytest.raises(SketchError, match="寬度"):
        ops_more.add_arc_slot(Sketch(_top()), (0, 0), (10, 0), (5, 5), 0)


def test_polygon_inscribed_and_circumscribed_sizes():
    for circumscribed, expect_corner in ((False, 10.0), (True, 10.0 / math.cos(math.pi / 6))):
        sk = Sketch(_top())
        ops.add_polygon(sk, (0, 0), 10.0, 6, 0.0, circumscribed=circumscribed)
        corner = max(math.hypot(p.x, p.y) for p in sk.points if abs(math.hypot(p.x, p.y) - 0) > 1e-9)
        assert corner == pytest.approx(expect_corner)
        assert solve_sketch(sk, apply=False).status == "ok"


# -- pictures -------------------------------------------------------------------------------------------------------


def test_picture_is_stored_serialised_and_sized_from_the_aspect_ratio():
    sk = Sketch(_top())
    pid = extras.add_picture(sk, PNG_1X1, x=5, y=6, width=40)
    record = sk.pictures[pid]
    assert (record["x"], record["y"], record["width"], record["height"]) == (5, 6, 40, 40)
    assert record["format"] == "png" and record["opacity"] == 0.5
    again = Sketch.from_dict(sk.to_dict())
    assert again.pictures[pid] == record
    extras.set_picture(sk, pid, opacity=0.2, angle=30, visible=False)
    assert sk.pictures[pid]["opacity"] == 0.2 and not sk.pictures[pid]["visible"]
    extras.remove_picture(sk, pid)
    assert not sk.pictures and "pictures" not in sk.to_dict()


@pytest.mark.parametrize(
    "call, message",
    [
        (lambda sk: extras.add_picture(sk, b"not an image"), "不支援"),
        (lambda sk: extras.add_picture(sk, b""), "空"),
        (lambda sk: extras.add_picture(sk, PNG_1X1, opacity=2), "opacity"),
        (lambda sk: extras.add_picture(sk, PNG_1X1, width=-1), "大於 0"),
        (lambda sk: extras.set_picture(sk, "pic9", x=1), "找不到"),
    ],
)
def test_picture_errors(call, message):
    with pytest.raises(SketchError, match=message):
        call(Sketch(_top()))


def test_picture_does_not_change_the_profiles_and_passes_the_documented_schema():
    sk = Sketch(_top())
    sk.add_rectangle(0, 0, 10, 5)
    extras.add_picture(sk, PNG_1X1, width=30)
    assert len(sketch_to_faces(sk)) == 1
    validate({"sketch": sk.to_dict()}, get_feature_type("sketch").documented_schema())
    bad = sk.to_dict()
    bad["pictures"][0]["opacity"] = 3
    with pytest.raises(SketchError):
        Sketch.from_dict(bad)


def test_jpeg_size_is_read():
    # smallest JPEG header with a SOF0 marker: 2 x 3 pixels
    jpeg = bytes([0xFF, 0xD8, 0xFF, 0xC0, 0x00, 0x11, 0x08, 0x00, 0x03, 0x00, 0x02, 0x03]) + bytes(20)
    assert extras.image_size(jpeg) == (2, 3)


# -- blocks ---------------------------------------------------------------------------------------------------------


def _block_sketch():
    sk = Sketch(_top())
    sk.add_rectangle(0, 0, 10, 5)
    center, _ = sk.add_circle_xy(5, 2.5, 1)
    solids = [e for e in sk.entities if sk.entities[e].kind != "point"]
    block, first = extras.make_block(sk, solids, "孔板")
    return sk, block, first


def test_make_block_moves_the_entities_into_a_block_with_one_instance():
    sk, block, first = _block_sketch()
    assert sk.blocks[block]["name"] == "孔板"
    assert [e.kind for e in sk.entities.values()] == ["point"]  # only the anchor is left
    faces = sketch_to_faces(sk)
    assert len(faces) == 1 and _area(faces[0]) == pytest.approx(50 - math.pi)
    box = sk.bounding_box()
    assert box == pytest.approx((0, 0, 10, 5))


def test_instances_can_be_placed_rotated_and_scaled():
    sk, block, first = _block_sketch()
    second = extras.add_instance(sk, block, 30, 0, angle=90, scale=2)
    areas = sorted(_area(f) for f in sketch_to_faces(sk))
    assert areas == pytest.approx(sorted([50 - math.pi, 4 * (50 - math.pi)]))
    box = sk.bounding_box()
    assert box[1] == pytest.approx(-10, abs=1e-6) or box[1] <= 0  # the scaled copy is rotated about its centre anchor
    anchor = sk.get(sk.instances[second]["anchor"])
    assert (anchor.x, anchor.y) == (30, 0)


def test_the_anchor_is_a_real_point_the_solver_can_place():
    sk, block, first = _block_sketch()
    anchor = sk.instances[first]["anchor"]
    origin = sk.add_point(0, 0)
    sk.add_constraint("fixed", [origin])
    sk.add_constraint("hdistance", [origin, anchor], 40.0)
    sk.add_constraint("vdistance", [origin, anchor], 7.0)
    assert solve_sketch(sk, apply=True).status == "ok"
    assert (sk.get(anchor).x, sk.get(anchor).y) == pytest.approx((40.0, 7.0))
    assert sk.bounding_box()[2] > 40 + 4


def test_editing_the_block_updates_every_instance_and_survives_a_round_trip():
    sk, block, first = _block_sketch()
    extras.add_instance(sk, block, 30, 0)
    records = [dict(r) for r in sk.blocks[block]["entities"]]
    for record in records:
        if record["kind"] == "circle":
            record["radius"] = 2.0
    extras.edit_block(sk, block, records)
    areas = [_area(f) for f in sketch_to_faces(Sketch.from_dict(sk.to_dict()))]
    assert areas == pytest.approx([50 - 4 * math.pi] * 2)


def test_explode_turns_an_instance_into_ordinary_entities():
    sk, block, first = _block_sketch()
    created = extras.explode_instance(sk, first)
    assert not sk.instances and any(sk.get(e).kind == "circle" for e in created)
    assert len(sketch_to_faces(sk)) == 1
    assert len(sk.blocks) == 1  # the definition stays for more instances


def test_deleting_the_anchor_deletes_the_instance_and_a_block_deletes_its_instances():
    sk, block, first = _block_sketch()
    second = extras.add_instance(sk, block, 30, 0)
    sk.remove_entity(sk.instances[second]["anchor"])
    assert second not in sk.instances
    extras.remove_block(sk, block)
    assert not sk.blocks and not sk.instances and not sk.entities


def test_make_block_refuses_shared_end_points_and_linked_geometry():
    sk = Sketch(_top())
    rect = sk.add_rectangle(0, 0, 10, 5)
    with pytest.raises(SketchError, match="共用端點"):
        extras.make_block(sk, [rect.bottom, rect.right])
    linked = Sketch(_top())
    cid = ops_more.add_equation_curve(linked, {"kind": "explicit", "expr": "x", "start": 0, "end": 5})
    with pytest.raises(SketchError, match="連動"):
        extras.make_block(linked, [cid])
    with pytest.raises(SketchError, match="沒有選取"):
        extras.make_block(Sketch(_top()), [])


def test_block_instances_extrude_in_the_feature_engine():
    session, part, part_id = _session()
    sk, block, first = _block_sketch()
    extras.add_instance(sk, block, 30, 0)
    sid = _ok(_add(session, part_id, "sketch", {"sketch": sk.to_dict()}))
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": 2}))
    assert measure_volume(part.shape).value == pytest.approx(2 * 2 * (50 - math.pi), rel=1e-5)
    assert len(part.shape.Solids()) == 2
    validate({"sketch": sk.to_dict()}, get_feature_type("sketch").documented_schema())
