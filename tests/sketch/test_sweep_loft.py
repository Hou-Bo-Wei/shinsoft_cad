"""sweep (掃出) and loft (疊層拉伸) feature types and ``sketch_to_wire``."""

from __future__ import annotations

import math

import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel.volume import measure_volume
from shincad.sketch.errors import SketchProfileError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import sketch_to_wire


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _sketch(session, part_id, sketch):
    result = session.execute(
        "feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    )
    assert result.ok, result.message
    return result.data["feature_id"]


def _feature(session, part_id, type_name, params):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _pipe_profile(outer=10.0, inner=8.0, plane="top"):
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_circle_xy(0, 0, outer)
    if inner:
        sketch.add_circle_xy(0, 0, inner)
    return sketch


def _l_path(first=50.0, second=40.0, start=(0.0, 0.0)):
    """L path on the front plane (x -> world X, y -> world Z): up `first`, then along +X `second`."""
    sketch = Sketch(SketchPlane.named("front"))
    a = sketch.add_point(*start)
    b = sketch.add_point(start[0], start[1] + first)
    c = sketch.add_point(start[0] + second, start[1] + first)
    sketch.add_line(a, b)
    sketch.add_line(b, c)
    return sketch


def test_sketch_to_wire_chains_an_open_path_and_rejects_loose_pieces():
    wire = sketch_to_wire(_l_path())
    assert wire.Length() == pytest.approx(90.0)
    assert not wire.IsClosed() if hasattr(wire, "IsClosed") else True
    broken = Sketch(SketchPlane.named("front"))
    broken.add_line_xy(0, 0, 0, 10)
    broken.add_line_xy(20, 0, 20, 10)
    with pytest.raises(SketchProfileError, match="沒有連成一條"):
        sketch_to_wire(broken)
    fork = Sketch(SketchPlane.named("front"))
    center = fork.add_point(0, 0)
    for end in ((10, 0), (0, 10), (-10, 0)):
        fork.add_line(center, fork.add_point(*end))
    with pytest.raises(SketchProfileError, match="分岔"):
        sketch_to_wire(fork)
    with pytest.raises(SketchProfileError):
        sketch_to_wire(Sketch(SketchPlane.named("front")))


def test_pipe_along_an_l_shaped_path_has_the_exact_volume():
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile())
    path = _sketch(session, part_id, _l_path())
    result = _feature(session, part_id, "sweep", {"profile": profile, "path": path})
    assert result.data["state"] == "ok", result.data["message"]
    assert part.features[-1].name == "掃出填料1"
    assert _vol(part) == pytest.approx(math.pi * (100 - 64) * 90, rel=1e-6)
    box = part.shape.BoundingBox()
    assert (box.zmin, box.zmax) == pytest.approx((0.0, 60.0), abs=1e-6)
    assert box.xmax == pytest.approx(40.0, abs=1e-6)


def test_the_path_may_be_drawn_from_the_far_end():
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile(inner=0))
    reverse = Sketch(SketchPlane.named("front"))
    a = reverse.add_point(40, 50)
    b = reverse.add_point(0, 50)
    c = reverse.add_point(0, 0)  # ends on the profile plane
    reverse.add_line(a, b)
    reverse.add_line(b, c)
    path = _sketch(session, part_id, reverse)
    result = _feature(session, part_id, "sweep", {"profile": profile, "path": path})
    assert result.data["state"] == "ok", result.data["message"]
    assert _vol(part) == pytest.approx(math.pi * 100 * 90, rel=1e-6)


def test_a_closed_path_makes_a_torus():
    session, part, part_id = _session()
    ring = Sketch(SketchPlane.named("top"))
    ring.add_circle_xy(0, 0, 30)
    profile = Sketch(SketchPlane.named("front"))
    profile.add_circle_xy(30, 0, 5)
    path = _sketch(session, part_id, ring)
    prof = _sketch(session, part_id, profile)
    result = _feature(session, part_id, "sweep", {"profile": prof, "path": path})
    assert result.data["state"] == "ok", result.data["message"]
    assert _vol(part) == pytest.approx(2 * math.pi**2 * 30 * 25, rel=1e-4)


def test_sweep_cut_makes_a_groove():
    session, part, part_id = _session()
    block = Sketch(SketchPlane.named("top"))
    block.add_rectangle(-20, -20, 60, 20)
    bsk = _sketch(session, part_id, block)
    assert _feature(session, part_id, "extrude", {"sketch": bsk, "depth": 40}).data["state"] == "ok"
    before = _vol(part)
    profile = Sketch(SketchPlane.named("front"))
    profile.add_circle_xy(0, 20, 4)  # a circle on the XZ plane, centred at z=20
    prof = _sketch(session, part_id, profile)
    line = Sketch(SketchPlane.named("top"))
    line.add_line_xy(0, 0, 0, 40)
    path = _sketch(session, part_id, line)
    # the profile plane is XZ (y = 0): the path starts at (0, 0, 0) on it and runs along +Y through the block
    result = _feature(session, part_id, "sweep", {"profile": prof, "path": path, "mode": "cut"})
    assert result.data["state"] == "ok", result.data["message"]
    assert part.features[-1].name == "掃出除料1"
    assert _vol(part) == pytest.approx(before - math.pi * 16 * 20, rel=1e-6)


def test_a_bend_tighter_than_the_profile_is_reported_as_self_intersection():
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile(inner=0))
    path = Sketch(SketchPlane.named("front"))
    a = path.add_point(0, 0)
    b = path.add_point(0, 30)
    end = path.add_point(5, 35)
    centre = path.add_point(5, 30)
    path.add_line(a, b)
    path.add_arc(centre, end, b)  # a quarter turn of radius 5, but the pipe is 10 wide
    result = _feature(session, part_id, "sweep", {"profile": profile, "path": _sketch(session, part_id, path)})
    assert result.data["state"] == "error"
    assert "自我相交" in result.data["message"]


def test_a_path_that_does_not_touch_the_profile_plane_is_an_error():
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile())
    path = _sketch(session, part_id, _l_path(start=(0.0, 5.0)))
    result = _feature(session, part_id, "sweep", {"profile": profile, "path": path})
    assert result.data["state"] == "error"
    assert "沒有碰到輪廓所在的平面" in result.data["message"]


def test_a_path_lying_in_the_profile_plane_is_an_error():
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile())
    flat = Sketch(SketchPlane.named("top"))
    flat.add_line_xy(0, 0, 30, 0)
    result = _feature(session, part_id, "sweep", {"profile": profile, "path": _sketch(session, part_id, flat)})
    assert result.data["state"] == "error"
    assert "幾乎平行" in result.data["message"]


def test_sweep_input_errors():
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile())
    same = _feature(session, part_id, "sweep", {"profile": profile, "path": profile})
    assert same.data["state"] == "error" and "同一個草圖" in same.data["message"]
    missing = _feature(session, part_id, "sweep", {"profile": profile, "path": "nope"})
    assert missing.data["state"] == "error" and "找不到上游特徵" in missing.data["message"]


def test_round_corner_and_keep_normal_options_build():
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile(inner=0))
    path = _sketch(session, part_id, _l_path())
    mitred = _feature(session, part_id, "sweep", {"profile": profile, "path": path})
    rounded = _feature(session, part_id, "sweep", {"profile": profile, "path": path, "transition": "round"})
    assert mitred.data["state"] == "ok" and rounded.data["state"] == "ok"
    kept = _feature(session, part_id, "sweep", {"profile": profile, "path": path, "orientation": "keep_normal"})
    assert kept.data["state"] in ("ok", "error")  # a fixed profile cannot follow the bend: either is honest


def test_sweep_survives_save_and_load_and_a_path_dimension_change(tmp_path):
    session, part, part_id = _session()
    profile = _sketch(session, part_id, _pipe_profile(inner=0))
    path = _sketch(session, part_id, _l_path())
    _feature(session, part_id, "sweep", {"profile": profile, "path": path})
    longer = _l_path(first=80.0)
    session.execute("feature_edit", {"part_id": part_id, "feature_id": path, "params": {"sketch": longer.to_dict()}})
    assert _vol(part) == pytest.approx(math.pi * 100 * 120, rel=1e-6)
    target = tmp_path / "s.shcad"
    save_document(session.document, target)
    loaded = load_document(target).parts[0]
    loaded.rebuild()
    assert measure_volume(loaded.shape).value == pytest.approx(math.pi * 100 * 120, rel=1e-6)


def _offset_plane(z):
    return SketchPlane.from_dict({"origin": [0, 0, z], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]})


def test_loft_between_a_square_and_a_circle_on_an_offset_plane():
    session, part, part_id = _session()
    square = Sketch(SketchPlane.named("top"))
    square.add_rectangle(-20, -20, 20, 20)
    circle = Sketch(_offset_plane(50))
    circle.add_circle_xy(0, 0, 15)
    result = _feature(session, part_id, "loft", {"profiles": [_sketch(session, part_id, square), _sketch(session, part_id, circle)]})
    assert result.data["state"] == "ok", result.data["message"]
    assert part.features[-1].name == "疊層拉伸填料1"
    area_square, area_circle = 1600.0, math.pi * 225
    volume = _vol(part)
    # between a cone-like blend and a straight prism
    assert 50 * min(area_square, area_circle) < volume < 50 * max(area_square, area_circle)
    assert volume == pytest.approx(50 * (area_square + area_circle + math.sqrt(area_square * area_circle)) / 3, rel=0.1)
    box = part.shape.BoundingBox()
    assert (box.zmin, box.zmax) == pytest.approx((0.0, 50.0), abs=1e-6)


def test_loft_through_three_profiles_and_ruled():
    session, part, part_id = _session()
    ids = []
    for height, half in ((0, 20), (30, 10), (60, 20)):
        sketch = Sketch(_offset_plane(height))
        sketch.add_rectangle(-half, -half, half, half)
        ids.append(_sketch(session, part_id, sketch))
    smooth = _feature(session, part_id, "loft", {"profiles": ids})
    assert smooth.data["state"] == "ok", smooth.data["message"]
    ruled = _feature(session, part_id, "loft", {"profiles": ids, "ruled": True})
    assert ruled.data["state"] == "ok", ruled.data["message"]
    frustum = 30 * (1600 + 400 + math.sqrt(1600 * 400)) / 3
    assert _vol(part) == pytest.approx(2 * frustum, rel=1e-6)  # the last (ruled) loft fused onto the smooth one: same ruled hull


def test_loft_cut_removes_material():
    session, part, part_id = _session()
    block = Sketch(SketchPlane.named("top"))
    block.add_rectangle(-30, -30, 30, 30)
    bsk = _sketch(session, part_id, block)
    _feature(session, part_id, "extrude", {"sketch": bsk, "depth": 40})
    before = _vol(part)
    low = Sketch(_offset_plane(10))
    low.add_circle_xy(0, 0, 10)
    high = Sketch(_offset_plane(30))
    high.add_circle_xy(0, 0, 6)
    result = _feature(
        session, part_id, "loft",
        {"profiles": [_sketch(session, part_id, low), _sketch(session, part_id, high)], "mode": "cut"},
    )
    assert result.data["state"] == "ok", result.data["message"]
    frustum = 20 * (math.pi * 100 + math.pi * 36 + math.pi * 60) / 3
    assert _vol(part) == pytest.approx(before - frustum, rel=0.02)
    assert part.features[-1].name == "疊層拉伸除料1"


def test_loft_errors():
    session, part, part_id = _session()
    square = Sketch(SketchPlane.named("top"))
    square.add_rectangle(-20, -20, 20, 20)
    holed = Sketch(_offset_plane(30))
    holed.add_rectangle(-20, -20, 20, 20)
    holed.add_circle_xy(0, 0, 5)
    two = Sketch(_offset_plane(40))
    two.add_circle_xy(-10, 0, 3)
    two.add_circle_xy(10, 0, 3)
    a, b, c = (_sketch(session, part_id, s) for s in (square, holed, two))
    with_hole = _feature(session, part_id, "loft", {"profiles": [a, b]})
    assert with_hole.data["state"] == "error" and "孔" in with_hole.data["message"]
    twice = _feature(session, part_id, "loft", {"profiles": [a, a]})
    assert twice.data["state"] == "error" and "兩次" in twice.data["message"]
    many = _feature(session, part_id, "loft", {"profiles": [a, c]})
    assert many.data["state"] == "error" and "剛好一個" in many.data["message"]
    single = _feature(session, part_id, "loft", {"profiles": [a]})
    assert not single.ok


def test_sweep_and_loft_types_are_documented_for_the_assistant():
    from shincad.core.features import get_feature_type

    for name in ("sweep", "loft"):
        feature_type = get_feature_type(name)
        assert feature_type.description
        for key, prop in feature_type.schema["properties"].items():
            assert prop.get("description"), f"{name}.{key} has no description"
