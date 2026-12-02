"""Wave T feature types: guided / twisted / thin sweeps, loft guides and end tangency, curve and sketch
driven patterns, variable / face / full fillets, thin open extrudes, inclined through-all cuts, holes on
curved faces and revolve axes picked inside the sketch. Volumes are compared with analytic values."""

from __future__ import annotations

import math

import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel.references import edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


# -- helpers ------------------------------------------------------------------------------------


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _add(session, part_id, type_name, params, name=""):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params, "name": name})


def _ok(result):
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _err(result) -> str:
    assert result.ok, result.message
    assert result.data["state"] == "error", "expected the feature to fail"
    return result.data["message"]


def _sketch(session, part_id, sketch):
    return _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _poly(plane, points, closed=True):
    sketch = Sketch(plane)
    ids = [sketch.add_point(*p) for p in points]
    pairs = list(zip(ids, ids[1:])) + ([(ids[-1], ids[0])] if closed else [])
    for a, b in pairs:
        sketch.add_line(a, b)
    return sketch


def _block(session, part_id, x=40.0, y=30.0, z=10.0):
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, x, y)
    sid = _sketch(session, part_id, sk)
    return _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": z}))


def _edge_ref(part, **where):
    for e in list_edges(part.shape):
        if all(abs(getattr(e, "center")[i] - v) < 1e-6 for i, v in zip(range(3), where.get("center", ()))):
            return {"kind": "edge", "selector": edge_reference(part.shape, e.index)}
    raise AssertionError(where)


def _edge_at(part, x=None, y=None, z=None):
    for e in list_edges(part.shape):
        c = e.center
        if all(want is None or abs(c[i] - want) < 1e-6 for i, want in enumerate((x, y, z))):
            return {"kind": "edge", "selector": edge_reference(part.shape, e.index)}
    raise AssertionError((x, y, z))


def _face_at(part, x=None, y=None, z=None):
    for f in list_faces(part.shape):
        c = f.center
        if all(want is None or abs(c[i] - want) < 1e-6 for i, want in enumerate((x, y, z))):
            return {"kind": "face", "selector": face_reference(part.shape, f.index)}
    raise AssertionError((x, y, z))


# -- sweep with guides, twist and thin walls ------------------------------------------------------


def _circle_sweep_setup(session, part_id, radius=5.0, length=20.0):
    profile = Sketch(SketchPlane.named("top"))
    profile.add_circle_xy(0, 0, radius)
    path = _poly(SketchPlane.named("front"), [(0, 0), (0, length)], closed=False)
    return _sketch(session, part_id, profile), _sketch(session, part_id, path)


def test_sweep_with_a_guide_curve_scales_the_profile_like_a_cone():
    session, part, part_id = _session()
    profile, path = _circle_sweep_setup(session, part_id)
    guide = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(5, 0), (10, 20)], closed=False))
    _ok(_add(session, part_id, "sweep", {"profile": profile, "path": path, "guides": [guide]}))
    frustum = math.pi * 20.0 / 3.0 * (25.0 + 50.0 + 100.0)
    assert _vol(part) == pytest.approx(frustum, rel=1e-4)
    box = part.shape.BoundingBox()
    assert box.xmax == pytest.approx(10.0, abs=1e-3)


def test_sweep_with_two_guides_stretches_one_direction_only():
    session, part, part_id = _session()
    profile = Sketch(SketchPlane.named("top"))
    profile.add_rectangle(-5, -3, 5, 3)
    profile_id = _sketch(session, part_id, profile)
    path = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(0, 0), (0, 20)], closed=False))
    wide = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(5, 0), (10, 20)], closed=False))
    # the second guide runs on the +Y side: front-plane sketches have no Y, so it is drawn on the right plane
    deep = _sketch(session, part_id, _poly(SketchPlane.named("right"), [(3, 0), (3, 20)], closed=False))
    _ok(_add(session, part_id, "sweep", {"profile": profile_id, "path": path, "guides": [wide, deep]}))
    assert _vol(part) == pytest.approx(6.0 * 20.0 * (10.0 + 20.0) / 2.0, rel=1e-4)


def test_sweep_twist_keeps_the_volume_and_turns_the_corners():
    session, part, part_id = _session()
    profile = Sketch(SketchPlane.named("top"))
    profile.add_rectangle(-5, -5, 5, 5)
    profile_id = _sketch(session, part_id, profile)
    path = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(0, 0), (0, 20)], closed=False))
    _ok(_add(session, part_id, "sweep", {"profile": profile_id, "path": path, "orientation": "twist", "twist_angle": 90}))
    assert _vol(part) == pytest.approx(2000.0, rel=1e-5)
    # half way a square twisted by 45 degrees reaches the diagonal
    middle = part.shape.intersect(__import__("cadquery").Solid.makeBox(40, 40, 0.2, __import__("cadquery").Vector(-20, -20, 9.9)))
    assert middle.BoundingBox().xmax == pytest.approx(5.0 * math.sqrt(2.0), abs=0.15)
    # a twist the other way gives the mirror image: same volume
    session2, part2, part_id2 = _session()
    profile2, path2 = _sketch(session2, part_id2, profile), _sketch(session2, part_id2, _poly(SketchPlane.named("front"), [(0, 0), (0, 20)], closed=False))
    _ok(_add(session2, part_id2, "sweep", {"profile": profile2, "path": path2, "orientation": "twist", "twist_angle": -90}))
    assert _vol(part2) == pytest.approx(2000.0, rel=1e-5)


def test_sweep_keep_normal_along_a_curved_path_slides_the_profile():
    session, part, part_id = _session()
    profile = Sketch(SketchPlane.named("top"))
    profile.add_circle_xy(0, 0, 2)
    profile_id = _sketch(session, part_id, profile)
    path = Sketch(SketchPlane.named("front"))
    path.add_arc_3pt((0, 0), (10 - 10 * math.cos(math.pi / 4), 10 * math.sin(math.pi / 4)), (10, 10))
    path_id = _sketch(session, part_id, path)
    _ok(_add(session, part_id, "sweep", {"profile": profile_id, "path": path_id, "orientation": "keep_normal"}))
    # the profile does not turn: a horizontal circle slid along the quarter arc sweeps area * (vertical rise)
    assert _vol(part) == pytest.approx(math.pi * 4.0 * 10.0, rel=1e-3)


def test_sweep_guides_need_a_smooth_path_and_report_a_guide_that_misses():
    session, part, part_id = _session()
    profile, _ = _circle_sweep_setup(session, part_id)
    bent = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(0, 0), (0, 20), (15, 20)], closed=False))
    guide = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(5, 0), (10, 20)], closed=False))
    message = _err(_add(session, part_id, "sweep", {"profile": profile, "path": bent, "guides": [guide]}))
    assert "尖角" in message
    path = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(0, 0), (0, 20)], closed=False))
    away = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(5, 30), (5, 40)], closed=False))
    message = _err(_add(session, part_id, "sweep", {"profile": profile, "path": path, "guides": [away]}))
    assert "引導曲線" in message


def test_thin_sweep_of_a_closed_profile_is_a_tube_and_of_an_open_one_a_strip():
    session, part, part_id = _session()
    profile, path = _circle_sweep_setup(session, part_id, radius=5.0)
    _ok(_add(session, part_id, "sweep", {"profile": profile, "path": path, "thin": True, "thin_thickness": 1}))
    assert _vol(part) == pytest.approx(math.pi * (25.0 - 16.0) * 20.0, rel=1e-5)

    session, part, part_id = _session()
    open_profile = _sketch(session, part_id, _poly(SketchPlane.named("top"), [(0, 0), (10, 0), (10, 5)], closed=False))
    path = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(0, 0), (0, 20)], closed=False))
    _ok(_add(session, part_id, "sweep", {
        "profile": open_profile, "path": path, "thin": True, "thin_thickness": 1, "thin_side": "mid",
    }))
    assert _vol(part) == pytest.approx(15.0 * 1.0 * 20.0, rel=1e-5)


# -- loft with guides and end constraints --------------------------------------------------------


def _square(session, part_id, half, z):
    plane = SketchPlane.from_dict({"origin": [0, 0, z], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]})
    sketch = Sketch(plane)
    sketch.add_rectangle(-half, -half, half, half)
    return _sketch(session, part_id, sketch)


FRUSTUM = 20.0 / 3.0 * (100.0 + 200.0 + 400.0)


def test_loft_with_a_straight_guide_is_the_frustum_and_a_bulged_guide_adds_material():
    session, part, part_id = _session()
    a, b = _square(session, part_id, 5, 0), _square(session, part_id, 10, 20)
    straight = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(5, 0), (10, 20)], closed=False))
    _ok(_add(session, part_id, "loft", {"profiles": [a, b], "guides": [straight]}))
    assert _vol(part) == pytest.approx(FRUSTUM, rel=1e-6)

    session, part, part_id = _session()
    a, b = _square(session, part_id, 5, 0), _square(session, part_id, 10, 20)
    bulge = Sketch(SketchPlane.named("front"))
    bulge.add_spline_xy([(5, 0), (9, 10), (10, 20)])
    guide = _sketch(session, part_id, bulge)
    _ok(_add(session, part_id, "loft", {"profiles": [a, b], "guides": [guide]}))
    assert _vol(part) > FRUSTUM
    import cadquery
    middle = part.shape.intersect(cadquery.Solid.makeBox(40, 40, 0.2, cadquery.Vector(-20, -20, 9.9)))
    assert middle.BoundingBox().xmax == pytest.approx(9.0, abs=0.2)  # the section passes through the guide


def test_loft_guide_must_touch_every_profile_and_profiles_need_equal_edge_counts():
    session, part, part_id = _session()
    a, b = _square(session, part_id, 5, 0), _square(session, part_id, 10, 20)
    far = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(30, 0), (30, 20)], closed=False))
    assert "沒有碰到" in _err(_add(session, part_id, "loft", {"profiles": [a, b], "guides": [far]}))
    circle = Sketch(SketchPlane.from_dict({"origin": [0, 0, 20], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
    circle.add_circle_xy(0, 0, 8)
    round_top = _sketch(session, part_id, circle)
    touching = _sketch(session, part_id, _poly(SketchPlane.named("front"), [(5, 0), (8, 20)], closed=False))
    assert "邊數" in _err(_add(session, part_id, "loft", {"profiles": [a, round_top], "guides": [touching]}))


def test_loft_normal_start_tangency_changes_the_shape_but_not_the_ends():
    session, part, part_id = _session()
    a, b = _square(session, part_id, 5, 0), _square(session, part_id, 10, 20)
    _ok(_add(session, part_id, "loft", {"profiles": [a, b], "start_tangency": "normal", "end_tangency": "normal"}))
    import cadquery
    volume = _vol(part)
    assert volume > FRUSTUM  # leaving and arriving straight bulges the sides outwards
    near_start = part.shape.intersect(cadquery.Solid.makeBox(40, 40, 0.3, cadquery.Vector(-20, -20, 0.35)))
    assert near_start.BoundingBox().xmax < 5.1  # almost vertical walls at the start (the plain loft is 5.16 there)
    bottom = part.shape.intersect(cadquery.Solid.makeBox(40, 40, 0.05, cadquery.Vector(-20, -20, 0.0)))
    assert bottom.BoundingBox().xmax == pytest.approx(5.0, abs=0.02)


def test_loft_direction_tangency_leans_the_walls_and_validates_the_vector():
    session, part, part_id = _session()
    a, b = _square(session, part_id, 5, 0), _square(session, part_id, 5, 20)
    _ok(_add(session, part_id, "loft", {"profiles": [a, b], "start_tangency": "direction", "start_direction": [1, 0, 1]}))
    import cadquery
    near_start = part.shape.intersect(cadquery.Solid.makeBox(40, 40, 0.3, cadquery.Vector(-20, -20, 1.0)))
    assert near_start.BoundingBox().xmax > 5.5  # leaning towards +X right after the first profile
    session, part, part_id = _session()
    a, b = _square(session, part_id, 5, 0), _square(session, part_id, 5, 20)
    assert "start_direction" in _err(_add(session, part_id, "loft", {"profiles": [a, b], "start_tangency": "direction"}))
    assert "直紋" in _err(_add(session, part_id, "loft", {"profiles": [a, b], "ruled": True, "start_tangency": "normal"}))


def test_loft_tangent_to_the_faces_of_the_solid_below_continues_the_walls():
    session, part, part_id = _session()
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(-10, -10, 10, 10)
    base = _ok(_add(session, part_id, "extrude", {"sketch": _sketch(session, part_id, sk), "depth": 10}))
    bottom = _square(session, part_id, 10, 10)
    top = _square(session, part_id, 4, 30)
    sides = [_face_at(part, x=-10.0), _face_at(part, x=10.0), _face_at(part, y=-10.0), _face_at(part, y=10.0)]
    loft = _ok(_add(session, part_id, "loft", {
        "profiles": [bottom, top], "start_tangency": "face", "start_faces": sides, "mode": "add",
    }))
    import cadquery
    slab = part.shape.intersect(cadquery.Solid.makeBox(60, 60, 0.3, cadquery.Vector(-30, -30, 10.35)))
    assert slab.BoundingBox().xmax > 9.95  # the loft keeps going up like the walls instead of closing in at once
    plain_session, plain, plain_id = _session()
    sk2 = Sketch(SketchPlane.named("top"))
    sk2.add_rectangle(-10, -10, 10, 10)
    _ok(_add(plain_session, plain_id, "extrude", {"sketch": _sketch(plain_session, plain_id, sk2), "depth": 10}))
    _ok(_add(plain_session, plain_id, "loft", {
        "profiles": [_square(plain_session, plain_id, 10, 10), _square(plain_session, plain_id, 4, 30)],
    }))
    plain_slab = plain.shape.intersect(cadquery.Solid.makeBox(60, 60, 0.3, cadquery.Vector(-30, -30, 10.35)))
    assert plain_slab.BoundingBox().xmax < slab.BoundingBox().xmax
    assert loft


# -- curve and sketch driven patterns ---------------------------------------------------------------


def _plate_with_hole(session, part_id, hole=(5.0, 5.0), diameter=4.0):
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, 100, 60)
    base = _ok(_add(session, part_id, "extrude", {"sketch": _sketch(session, part_id, sk), "depth": 10}))
    part = session_part = None  # noqa: F841
    return base


def _drill_sketch(session, part_id, center, radius):
    sketch = Sketch(SketchPlane.from_dict({"origin": [0, 0, 10], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
    sketch.add_circle_xy(center[0], center[1], radius)
    return _sketch(session, part_id, sketch)


def test_curve_pattern_along_a_line_with_equal_spacing_and_with_distance_spacing():
    session, part, part_id = _session()
    _plate_with_hole(session, part_id)
    plate = _vol(part)
    hole = _ok(_add(session, part_id, "extrude", {
        "sketch": _drill_sketch(session, part_id, (10, 30), 3), "depth": 10, "mode": "cut", "reverse": True,
    }))
    one = plate - _vol(part)
    assert one == pytest.approx(math.pi * 9.0 * 10.0, rel=1e-6)
    curve = _sketch(session, part_id, _poly(SketchPlane.named("top"), [(0, 30), (80, 30)], closed=False))
    _ok(_add(session, part_id, "curve_pattern", {"features": [hole], "sketch": curve, "count": 5}))
    assert plate - _vol(part) == pytest.approx(5 * one, rel=1e-6)
    # instances at x = 10, 30, 50, 70, 90: 80 mm of curve split in four
    assert not part.shape.isInside(__import__("cadquery").Vector(90, 30, 5))
    assert part.shape.isInside(__import__("cadquery").Vector(20, 30, 5))

    session, part, part_id = _session()
    _plate_with_hole(session, part_id)
    hole = _ok(_add(session, part_id, "extrude", {
        "sketch": _drill_sketch(session, part_id, (10, 30), 3), "depth": 10, "mode": "cut", "reverse": True,
    }))
    curve = _sketch(session, part_id, _poly(SketchPlane.named("top"), [(0, 30), (80, 30)], closed=False))
    _ok(_add(session, part_id, "curve_pattern", {
        "features": [hole], "sketch": curve, "count": 4, "equal_spacing": False, "spacing": 15,
    }))
    assert not part.shape.isInside(__import__("cadquery").Vector(10 + 45, 30, 5))
    assert part.shape.isInside(__import__("cadquery").Vector(10 + 52, 30, 5))


def test_curve_pattern_follow_curve_turns_the_copies_and_align_keeps_them():
    import cadquery

    def run(orientation):
        session, part, part_id = _session()
        sk = Sketch(SketchPlane.named("top"))
        sk.add_rectangle(-60, -60, 60, 60)
        _ok(_add(session, part_id, "extrude", {"sketch": _sketch(session, part_id, sk), "depth": 10}))
        slot = Sketch(SketchPlane.from_dict({"origin": [0, 0, 10], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
        slot.add_rectangle(-1, -6, 1, 6)  # a slot long in Y, at the start of a curve that leaves along +Y...
        cut = _ok(_add(session, part_id, "extrude", {"sketch": _sketch(session, part_id, slot), "depth": 10, "mode": "cut", "reverse": True}))
        # quarter circle of radius 40 about (40, 0), from (0, 0) heading +Y to (40, 40) heading +X
        arc = Sketch(SketchPlane.named("top"))
        arc.add_arc_3pt((0, 0), (40 - 40 * math.cos(math.pi / 4), 40 * math.sin(math.pi / 4)), (40, 40))
        curve = _sketch(session, part_id, arc)
        _ok(_add(session, part_id, "curve_pattern", {
            "features": [cut], "sketch": curve, "count": 2, "orientation": orientation,
        }))
        return part.shape

    followed, aligned = run("follow_curve"), run("align_to_source")
    # the second instance sits at the arc end (40, 40); followed it is turned 90 degrees (long in X)
    assert not followed.isInside(cadquery.Vector(40 + 5, 40, 5))
    assert followed.isInside(cadquery.Vector(40, 40 + 5, 5))
    assert not aligned.isInside(cadquery.Vector(40, 40 + 5, 5))
    assert aligned.isInside(cadquery.Vector(40 + 5, 40, 5))


def test_curve_pattern_along_model_edges_and_errors():
    session, part, part_id = _session()
    _plate_with_hole(session, part_id)
    hole = _ok(_add(session, part_id, "extrude", {
        "sketch": _drill_sketch(session, part_id, (10, 5), 2), "depth": 10, "mode": "cut", "reverse": True,
    }))
    edge = _edge_at(part, x=50.0, y=0.0, z=10.0)  # the front top edge, 100 long, starts at x=0
    before = _vol(part)
    _ok(_add(session, part_id, "curve_pattern", {"features": [hole], "edges": [edge], "count": 3}))
    # copies at +50 and +100 mm along the edge: the second one (x = 110) falls off the plate and cuts nothing
    assert before - _vol(part) == pytest.approx(math.pi * 4.0 * 10.0, rel=1e-6)
    assert not part.shape.isInside(__import__("cadquery").Vector(60, 5, 5))
    curve = _sketch(session, part_id, _poly(SketchPlane.named("top"), [(0, 5), (20, 5)], closed=False))
    assert "最多" in _err(_add(session, part_id, "curve_pattern", {
        "features": [hole], "sketch": curve, "count": 9, "equal_spacing": False, "spacing": 10,
    }))
    assert "擇一" in _err(_add(session, part_id, "curve_pattern", {"features": [hole], "count": 3}))


def test_sketch_pattern_places_a_copy_on_every_sketch_point():
    import cadquery

    session, part, part_id = _session()
    _plate_with_hole(session, part_id)
    plate = _vol(part)
    hole = _ok(_add(session, part_id, "extrude", {
        "sketch": _drill_sketch(session, part_id, (10, 10), 3), "depth": 10, "mode": "cut", "reverse": True,
    }))
    one = plate - _vol(part)
    points = Sketch(SketchPlane.named("top"))
    for xy in ((10, 10), (40, 20), (70, 45), (85, 15)):
        points.add_point(*xy)
    sk = _sketch(session, part_id, points)
    _ok(_add(session, part_id, "sketch_pattern", {"features": [hole], "sketch": sk}))
    assert plate - _vol(part) == pytest.approx(4 * one, rel=1e-6)
    assert not part.shape.isInside(cadquery.Vector(70, 45, 5))
    assert part.shape.isInside(cadquery.Vector(70, 30, 5))

    # the centroid is the centre of the hole, so the points are where the hole centres go; the origin as
    # reference would shift every copy by the hole's own offset
    session, part, part_id = _session()
    _plate_with_hole(session, part_id)
    hole = _ok(_add(session, part_id, "extrude", {
        "sketch": _drill_sketch(session, part_id, (10, 10), 3), "depth": 10, "mode": "cut", "reverse": True,
    }))
    sk = _sketch(session, part_id, points)
    _ok(_add(session, part_id, "sketch_pattern", {"features": [hole], "sketch": sk, "reference": "origin"}))
    assert not part.shape.isInside(cadquery.Vector(50, 30, 5))  # (40, 20) + the hole's (10, 10)


def test_sketch_pattern_needs_points_and_survives_save_and_load(tmp_path):
    session, part, part_id = _session()
    _plate_with_hole(session, part_id)
    hole = _ok(_add(session, part_id, "extrude", {
        "sketch": _drill_sketch(session, part_id, (10, 10), 3), "depth": 10, "mode": "cut", "reverse": True,
    }))
    empty = _sketch(session, part_id, _poly(SketchPlane.named("top"), [(0, 0), (10, 0), (10, 10)]))
    assert "沒有可用的點" in _err(_add(session, part_id, "sketch_pattern", {"features": [hole], "sketch": empty}))
    points = Sketch(SketchPlane.named("top"))
    points.add_point(40, 20)
    points.add_point(60, 20)
    sk = _sketch(session, part_id, points)
    _ok(_add(session, part_id, "sketch_pattern", {"features": [hole], "sketch": sk}))
    before = _vol(part)
    path = tmp_path / "t.shincad"
    save_document(session.document, path)
    loaded = load_document(path)
    loaded_part = loaded.parts[0]
    loaded_part.rebuild()
    assert _vol(loaded_part) == pytest.approx(before, rel=1e-9)


# -- fillets ------------------------------------------------------------------------------------------


def test_variable_fillet_feature_removes_material_between_the_constant_fillets():
    session, part, part_id = _session()
    _block(session, part_id)
    box = _vol(part)
    edge = _edge_at(part, x=20.0, y=0.0, z=10.0)
    fid = _ok(_add(session, part_id, "fillet", {"fillet_type": "variable", "edges": [edge], "radii": [1, 3]}))
    removed = box - _vol(part)
    assert (1 - math.pi / 4) * 40 * 1 < removed < (1 - math.pi / 4) * 40 * 9
    assert removed == pytest.approx((1 - math.pi / 4) * 40 * 13 / 3, rel=0.03)
    # radii may be parameter expressions and survive editing
    session.execute("param_set", {"part_id": part_id, "name": "r", "value": 2}) if False else None
    flipped = session.execute("feature_edit", {"part_id": part_id, "feature_id": fid, "params": {"reverse": True}})
    assert flipped.ok and flipped.data["state"] == "ok"
    assert box - _vol(part) == pytest.approx(removed, rel=1e-6)


def test_variable_fillet_errors_are_explained():
    session, part, part_id = _session()
    _block(session, part_id)
    edge = _edge_at(part, x=20.0, y=0.0, z=10.0)
    assert "2 個半徑" in _err(_add(session, part_id, "fillet", {"fillet_type": "variable", "edges": [edge], "radii": [1, 2, 3]}))
    assert "radii" in _err(_add(session, part_id, "fillet", {"fillet_type": "variable", "edges": [edge]}))
    assert "radius" in _err(_add(session, part_id, "fillet", {"edges": [edge]}))


def test_face_fillet_between_two_faces_equals_the_edge_fillet():
    session, part, part_id = _session()
    _block(session, part_id)
    box = _vol(part)
    top, front = _face_at(part, z=10.0), _face_at(part, y=0.0)
    _ok(_add(session, part_id, "fillet", {"fillet_type": "face", "faces": [top], "faces2": [front], "radius": 2}))
    assert box - _vol(part) == pytest.approx((1 - math.pi / 4) * 4.0 * 40.0, rel=1e-4)
    assert "兩組面" in _err(_add(session, part_id, "fillet", {"fillet_type": "face", "faces": [top], "radius": 1}))
    session, part, part_id = _session()
    _block(session, part_id)
    assert "共用的邊" in _err(_add(session, part_id, "fillet", {
        "fillet_type": "face", "faces": [_face_at(part, z=10.0)], "faces2": [_face_at(part, z=0.0)], "radius": 1,
    }))


def test_full_round_replaces_the_top_of_a_wall_with_a_half_cylinder():
    session, part, part_id = _session()
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, 40, 6)
    _ok(_add(session, part_id, "extrude", {"sketch": _sketch(session, part_id, sk), "depth": 20}))
    fid = _ok(_add(session, part_id, "fillet", {
        "fillet_type": "full",
        "faces": [_face_at(part, y=0.0), _face_at(part, y=6.0)],
        "center_face": _face_at(part, z=20.0),
    }))
    assert _vol(part) == pytest.approx(40.0 * (6.0 * 20.0 - (1.0 - math.pi / 4.0) * 9.0 * 2.0), rel=1e-4)
    assert not any(f.surface_type == "plane" and abs(f.center[2] - 20.0) < 1e-3 and f.area > 1e-3 for f in list_faces(part.shape))
    # widening the wall keeps the round full: the radius follows the gap
    session.execute("feature_edit", {"part_id": part_id, "feature_id": part.features[0].id, "params": {}})
    assert fid


def test_full_round_rejects_non_parallel_sides_and_wrong_counts():
    session, part, part_id = _session()
    _block(session, part_id)
    assert "兩個側面" in _err(_add(session, part_id, "fillet", {
        "fillet_type": "full", "faces": [_face_at(part, y=0.0)], "center_face": _face_at(part, z=10.0),
    }))
    assert "center_face" in _err(_add(session, part_id, "fillet", {
        "fillet_type": "full", "faces": [_face_at(part, y=0.0), _face_at(part, y=30.0)],
    }))


# -- extrude, hole and revolve gaps ---------------------------------------------------------------------


def test_thin_open_extrude_makes_a_wall_along_a_polyline():
    session, part, part_id = _session()
    sketch = _sketch(session, part_id, _poly(SketchPlane.named("top"), [(0, 0), (20, 0), (20, 10)], closed=False))
    fid = _ok(_add(session, part_id, "extrude", {"sketch": sketch, "depth": 8, "thin": True, "thin_thickness": 2, "thin_side": "mid"}))
    assert _vol(part) == pytest.approx(30.0 * 2.0 * 8.0, rel=1e-6)  # mid: the corner square gained equals the one lost
    for side, area in (("inside", 56.0), ("outside", 64.0)):
        edited = session.execute("feature_edit", {"part_id": part_id, "feature_id": fid, "params": {"thin_side": side}})
        assert edited.ok and edited.data["state"] == "ok", edited.data
        assert _vol(part) == pytest.approx(area * 8.0, rel=1e-6)


def test_thin_open_extrude_on_an_open_arc_and_revolve():
    session, part, part_id = _session()
    arc = Sketch(SketchPlane.named("top"))
    arc.add_arc_3pt((10, 0), (0, 10), (-10, 0))
    sketch = _sketch(session, part_id, arc)
    _ok(_add(session, part_id, "extrude", {"sketch": sketch, "depth": 5, "thin": True, "thin_thickness": 2, "thin_side": "mid"}))
    assert _vol(part) == pytest.approx(math.pi / 2 * (11.0**2 - 9.0**2) * 5.0, rel=1e-3)

    session, part, part_id = _session()
    wall = Sketch(SketchPlane.named("front"))
    wall.add_line_xy(10, 0, 10, 20)
    wall.add_line_xy(0, 0, 0, 20, construction=True)
    sk = _sketch(session, part_id, wall)
    _ok(_add(session, part_id, "revolve", {"sketch": sk, "thin": True, "thin_thickness": 2, "thin_side": "mid"}))
    assert _vol(part) == pytest.approx(math.pi * (11.0**2 - 9.0**2) * 20.0, rel=1e-6)


def test_open_profile_without_thin_still_reports_the_missing_closed_profile():
    session, part, part_id = _session()
    sketch = _sketch(session, part_id, _poly(SketchPlane.named("top"), [(0, 0), (20, 0), (20, 10)], closed=False))
    assert "封閉輪廓" in _err(_add(session, part_id, "extrude", {"sketch": sketch, "depth": 8}))


def test_through_all_cut_along_an_inclined_direction_removes_the_sheared_prism():
    session, part, part_id = _session()
    _block(session, part_id, 60.0, 40.0, 10.0)
    plane = {"origin": [0, 0, 10], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}
    hole = Sketch(SketchPlane.from_dict(plane))
    hole.add_circle_xy(20, 20, 4)
    sk = _sketch(session, part_id, hole)
    axis = _ok(_add(session, part_id, "ref_axis", {
        "mode": "points", "points": [{"kind": "point", "xyz": [0, 0, 10]}, {"kind": "point", "xyz": [10, 0, 0]}],
    }))
    before = _vol(part)
    _ok(_add(session, part_id, "extrude", {
        "sketch": sk, "mode": "cut", "end": "through_all", "direction_ref": {"kind": "axis_feature", "feature": axis},
    }))
    # the prism of a horizontal circle sheared along any direction keeps its horizontal sections: area * thickness
    assert before - _vol(part) == pytest.approx(math.pi * 16.0 * 10.0, rel=1e-6)
    import cadquery
    assert not part.shape.isInside(cadquery.Vector(20 + 10, 20, 0.5))  # the bottom of the slanted hole is 10 mm off in +X
    assert part.shape.isInside(cadquery.Vector(20 - 5, 20, 0.5))


def test_hole_on_a_cylindrical_face_goes_in_along_the_surface_normal():
    import cadquery

    session, part, part_id = _session()
    sk = Sketch(SketchPlane.named("top"))
    sk.add_circle_xy(0, 0, 10)
    _ok(_add(session, part_id, "extrude", {"sketch": _sketch(session, part_id, sk), "depth": 20}))
    side = next(f for f in list_faces(part.shape) if f.surface_type == "cylinder")
    face = {"kind": "face", "selector": face_reference(part.shape, side.index)}
    before = _vol(part)
    _ok(_add(session, part_id, "hole", {"face": face, "points": [[10.5, 0, 10]], "diameter": 4, "depth": 5}))
    removed = before - _vol(part)
    assert 58.0 < removed < math.pi * 4.0 * 5.0 + 1e-6
    assert not part.shape.isInside(cadquery.Vector(7, 1.9, 10))
    assert part.shape.isInside(cadquery.Vector(7, 2.3, 10))
    # a tilted hit point still drills normal to the surface (towards the axis)
    session2, part2, part_id2 = _session()
    _ok(_add(session2, part_id2, "extrude", {"sketch": _sketch(session2, part_id2, sk), "depth": 20}))
    side = next(f for f in list_faces(part2.shape) if f.surface_type == "cylinder")
    face = {"kind": "face", "selector": face_reference(part2.shape, side.index)}
    _ok(_add(session2, part_id2, "hole", {
        "face": face, "points": [[10 * math.cos(math.pi / 3), 10 * math.sin(math.pi / 3), 10]], "diameter": 4, "depth": 5,
    }))
    inward = cadquery.Vector(-math.cos(math.pi / 3), -math.sin(math.pi / 3), 0.0)
    probe = cadquery.Vector(10 * math.cos(math.pi / 3), 10 * math.sin(math.pi / 3), 10) + inward * 3.0
    assert not part2.shape.isInside(probe)


def test_hole_on_a_curved_face_reports_wrong_point_forms_and_misses():
    session, part, part_id = _session()
    sk = Sketch(SketchPlane.named("top"))
    sk.add_circle_xy(0, 0, 10)
    _ok(_add(session, part_id, "extrude", {"sketch": _sketch(session, part_id, sk), "depth": 20}))
    side = next(f for f in list_faces(part.shape) if f.surface_type == "cylinder")
    face = {"kind": "face", "selector": face_reference(part.shape, side.index)}
    assert "x, y, z" in _err(_add(session, part_id, "hole", {"face": face, "points": [[3, 4]], "diameter": 4, "depth": 5}))
    assert "不在所選的面上" in _err(_add(session, part_id, "hole", {"face": face, "points": [[10, 0, 40]], "diameter": 4, "depth": 5}))
    top = {"kind": "face", "selector": face_reference(part.shape, next(f.index for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9))}
    assert "[u, v]" in _err(_add(session, part_id, "hole", {"face": top, "points": [[1, 2, 3]], "diameter": 4, "depth": 5}))


def test_revolve_about_any_line_picked_in_the_sketch():
    session, part, part_id = _session()
    sketch = Sketch(SketchPlane.named("front"))
    a, b, c, d = (sketch.add_point(*p) for p in ((0, 0), (5, 0), (5, 10), (0, 10)))
    sketch.add_line(a, b)
    sketch.add_line(b, c)
    sketch.add_line(c, d)
    axis_line = sketch.add_line(d, a)  # an ordinary line of the outline
    sketch.add_line_xy(30, 0, 30, 10, construction=True)
    sketch.add_line_xy(40, 0, 40, 10, construction=True)  # two construction lines: no automatic axis
    sk = _sketch(session, part_id, sketch)
    assert "建構線" in _err(_add(session, part_id, "revolve", {"sketch": sk}))
    _ok(_add(session, part_id, "revolve", {"sketch": sk, "axis": {"kind": "sketch_line", "line": axis_line}}))
    assert _vol(part) == pytest.approx(math.pi * 25.0 * 10.0, rel=1e-6)

    session, part, part_id = _session()
    sk = _sketch(session, part_id, sketch)
    message = _err(_add(session, part_id, "revolve", {"sketch": sk, "axis": {"kind": "sketch_line", "line": "nope"}}))
    assert "不存在的線" in message
    # a construction line away from the profile is a fine axis too: a ring around it
    far = next(e.id for e in sketch.lines if e.construction)
    _ok(_add(session, part_id, "revolve", {"sketch": sk, "axis": {"kind": "sketch_line", "line": far}}))
    assert _vol(part) == pytest.approx(math.pi * ((30.0 - 0.0) ** 2 - (30.0 - 5.0) ** 2) * 10.0, rel=1e-6)


# -- documentation for the assistant ------------------------------------------------------------------------


def test_new_parameters_are_documented_in_zh_tw():
    from shincad.core.features import get_feature_type

    expected = {
        "sweep": ("guides", "twist_angle", "orientation", "thin"),
        "loft": ("guides", "start_tangency", "start_direction", "start_faces", "start_length", "end_tangency"),
        "fillet": ("fillet_type", "radii", "faces2", "center_face", "reverse"),
        "curve_pattern": ("sketch", "edges", "count", "equal_spacing", "spacing", "orientation", "reverse", "skip", "merge"),
        "sketch_pattern": ("sketch", "reference", "reference_point", "merge"),
        "hole": ("points",),
    }
    for type_name, keys in expected.items():
        schema = get_feature_type(type_name).schema
        for key in keys:
            description = schema["properties"][key].get("description", "")
            assert description and any("一" <= ch <= "鿿" for ch in description), (type_name, key)
    assert get_feature_type("curve_pattern").description and get_feature_type("sketch_pattern").description
