"""Wave X features: rib (肋) and dome (圓頂), with analytic volumes."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
from shincad.kernel.references import face_reference
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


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


def _err(result) -> str:
    assert result.ok, result.message
    assert result.data["state"] == "error", "expected the feature to fail"
    return result.data["message"]


def _sketch(session, part_id, sketch):
    return _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _top_plane(z: float) -> SketchPlane:
    return SketchPlane(origin=(0, 0, z), x_dir=(1, 0, 0), y_dir=(0, 1, 0))


def _boss(session, part_id, rect, plane, depth):
    sk = Sketch(plane)
    sk.add_rectangle(*rect)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": depth}))


def _bracket():
    """Plate 60 x 40 x 5 with a wall 60 x 5 x 30 along its y = 0..5 edge."""
    session, part, part_id = _session()
    _boss(session, part_id, (0, 0, 60, 40), _top_plane(0), 5)
    _boss(session, part_id, (0, 0, 60, 5), _top_plane(5), 30)
    return session, part, part_id


def _top_face_ref(part, z: float) -> dict:
    for info in list_faces(part.shape):
        if info.surface_type == "plane" and info.normal is not None and info.normal[2] > 0.99 and abs(info.center[2] - z) < 1e-6:
            return {"kind": "face", "selector": face_reference(part.shape, info.index)}
    raise AssertionError(z)


def _cylinder(radius=10.0, height=5.0):
    session, part, part_id = _session()
    sk = Sketch(_top_plane(0))
    sk.add_circle_xy(0, 0, radius)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": height}))
    return session, part, part_id


# -- dome ------------------------------------------------------------------------------------------


def test_dome_on_a_circular_face_is_a_spherical_cap():
    session, part, part_id = _cylinder(10, 5)
    base = _vol(part)
    _ok(_add(session, part_id, "dome", {"face": _top_face_ref(part, 5), "height": 4}))
    cap = math.pi * 4 * (3 * 10**2 + 4**2) / 6
    assert _vol(part) == pytest.approx(base + cap, rel=1e-6)
    assert part.shape.BoundingBox().zmax == pytest.approx(9.0, abs=1e-6)


def test_elliptical_dome_is_half_an_ellipsoid():
    session, part, part_id = _cylinder(10, 5)
    base = _vol(part)
    _ok(_add(session, part_id, "dome", {"face": _top_face_ref(part, 5), "height": 6, "elliptical": True}))
    assert _vol(part) == pytest.approx(base + 2.0 / 3.0 * math.pi * 10**2 * 6, rel=1e-6)


def test_reverse_dome_dents_the_face():
    session, part, part_id = _cylinder(10, 8)
    base = _vol(part)
    _ok(_add(session, part_id, "dome", {"face": _top_face_ref(part, 8), "height": 3, "reverse": True}))
    cap = math.pi * 3 * (3 * 10**2 + 3**2) / 6
    assert _vol(part) == pytest.approx(base - cap, rel=1e-6)
    assert part.shape.BoundingBox().zmax == pytest.approx(8.0, abs=1e-6)


def test_dome_on_a_rectangular_face_stays_inside_the_outline_and_reaches_the_height():
    session, part, part_id = _session()
    _boss(session, part_id, (0, 0, 40, 20), _top_plane(0), 10)
    base = _vol(part)
    _ok(_add(session, part_id, "dome", {"face": _top_face_ref(part, 10), "height": 5}))
    box = part.shape.BoundingBox()
    assert box.zmax == pytest.approx(15.0, abs=1e-4)
    assert (box.xmin, box.xmax, box.ymin, box.ymax) == pytest.approx((0, 40, 0, 20), abs=1e-6)
    added = _vol(part) - base
    assert 0.3 * 40 * 20 * 5 < added < 40 * 20 * 5
    assert len(part.shape.Solids()) == 1


def test_dome_needs_a_planar_face_a_solid_and_a_positive_height():
    session, part, part_id = _cylinder(10, 5)
    side = next(i for i in list_faces(part.shape) if i.surface_type == "cylinder")
    ref = {"kind": "face", "selector": face_reference(part.shape, side.index)}
    assert "平面" in _err(_add(session, part_id, "dome", {"face": ref, "height": 3}))
    assert "height" in _err(_add(session, part_id, "dome", {"face": _top_face_ref(part, 5), "height": 0}))
    empty_session, _, empty_id = _session()
    assert "實體" in _err(_add(empty_session, empty_id, "dome", {"face": {"kind": "face", "selector": {}}, "height": 3}))


def test_dome_follows_a_changed_upstream_dimension():
    session, part, part_id = _cylinder(10, 5)
    dome_id = _ok(_add(session, part_id, "dome", {"face": _top_face_ref(part, 5), "height": 4}))
    session.execute("feature_edit", {"part_id": part_id, "feature_id": dome_id, "params": {"height": 6}})
    assert part.statuses[dome_id].state == "ok"
    assert part.shape.BoundingBox().zmax == pytest.approx(11.0, abs=1e-6)


# -- rib -------------------------------------------------------------------------------------------

# the gusset line lies on the plane x = 30 (a plane with x_dir = +Y, y_dir = +Z): y 10 -> 25, z 21 -> 9 (slope
# -0.8, so it meets the wall face y = 5 at z = 25 and the plate top z = 5 at y = 30: a right triangle, legs 25 and 20)
_GUSSET_AREA = 0.5 * 25 * 20


def _gusset_sketch(reverse: bool = False) -> Sketch:
    plane = SketchPlane(origin=(30, 0, 0), x_dir=(0, 1, 0), y_dir=(0, 0, 1))
    sk = Sketch(plane)
    a, b = ((10, 21), (25, 9)) if not reverse else ((25, 9), (10, 21))
    sk.add_line_xy(*a, *b)
    return sk


def test_parallel_rib_fills_the_corner_triangle_and_extends_the_line_to_the_walls():
    session, part, part_id = _bracket()
    base = _vol(part)
    sid = _sketch(session, part_id, _gusset_sketch(reverse=True))
    _ok(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4}))
    assert _vol(part) == pytest.approx(base + _GUSSET_AREA * 4, rel=1e-6)
    assert len(part.shape.Solids()) == 1
    assert part.shape.BoundingBox().xlen == pytest.approx(60.0)  # the rib stays inside the plate and wall


def test_rib_flip_changes_the_side_it_grows_to():
    session, part, part_id = _bracket()
    sid = _sketch(session, part_id, _gusset_sketch(reverse=False))
    assert "碰到實體" in _err(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4}))
    session2, part2, part_id2 = _bracket()
    base = _vol(part2)
    sid2 = _sketch(session2, part_id2, _gusset_sketch(reverse=False))
    _ok(_add(session2, part_id2, "rib", {"sketch": sid2, "thickness": 4, "flip": True}))
    assert _vol(part2) == pytest.approx(base + _GUSSET_AREA * 4, rel=1e-6)


@pytest.mark.parametrize("side, x0, x1", [("both", 28, 32), ("one", 30, 34), ("other", 26, 30)])
def test_rib_side_puts_the_thickness_on_one_or_both_sides_of_the_sketch(side, x0, x1):
    session, part, part_id = _bracket()
    sid = _sketch(session, part_id, _gusset_sketch(reverse=True))
    rib = _ok(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4, "side": side}))
    added = part.shape.cut(part.shape_before(rib))
    box = added.BoundingBox()
    assert (box.xmin, box.xmax) == pytest.approx((x0, x1), abs=1e-6)


def test_parallel_rib_draft_thickens_the_wall_towards_the_solid():
    session, part, part_id = _bracket()
    base = _vol(part)
    sid = _sketch(session, part_id, _gusset_sketch(reverse=True))
    _ok(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4, "draft_angle": 5}))
    altitude = 25 * 20 / math.hypot(25, 20)
    expected = _GUSSET_AREA * (4 + 2 * math.tan(math.radians(5)) * altitude / 3)
    assert _vol(part) - base == pytest.approx(expected, rel=2e-3)


def _plate_with_line_sketch():
    session, part, part_id = _session()
    _boss(session, part_id, (0, 0, 60, 40), _top_plane(0), 5)
    sk = Sketch(_top_plane(25))
    sk.add_line_xy(10, 20, 50, 20)
    return session, part, part_id, _sketch(session, part_id, sk)


def test_normal_rib_grows_along_the_sketch_normal_until_the_solid():
    session, part, part_id, sid = _plate_with_line_sketch()
    base = _vol(part)
    failed = _add(session, part_id, "rib", {"sketch": sid, "thickness": 4, "direction": "normal"})
    assert "碰到實體" in _err(failed)
    session.execute("feature_delete", {"part_id": part_id, "feature_id": failed.data["feature_id"]})
    _ok(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4, "direction": "normal", "flip": True}))
    assert _vol(part) == pytest.approx(base + 40 * 4 * 20, rel=1e-6)
    assert part.shape.BoundingBox().zmax == pytest.approx(25.0)


def test_normal_rib_with_draft_is_wider_at_the_root():
    session, part, part_id, sid = _plate_with_line_sketch()
    base = _vol(part)
    _ok(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4, "direction": "normal", "flip": True, "draft_angle": 5}))
    t = math.tan(math.radians(5))
    # cross-section (40 + 2dt) x (4 + 2dt) at depth d below the sketch plane, d = 0..20
    expected = sum((40 + 2 * d * t) * (4 + 2 * d * t) * 0.001 for d in [(i + 0.5) * 0.001 for i in range(20000)])
    # the kernel's tapered extrusion rounds the corners a little (0.4 % less than the sharp frustum)
    assert _vol(part) - base == pytest.approx(expected, rel=1e-2)
    assert _vol(part) - base > 3200 * 1.4


def test_rib_needs_a_solid_and_a_connected_open_curve_and_a_positive_thickness():
    session, part, part_id = _session()
    sid = _sketch(session, part_id, _gusset_sketch())
    assert "實體" in _err(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4}))
    session, part, part_id = _bracket()
    sk = _gusset_sketch()
    sk.add_line_xy(10, 30, 20, 35)  # a second, separate curve
    sid = _sketch(session, part_id, sk)
    assert _err(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4}))
    sid2 = _sketch(session, part_id, _gusset_sketch(reverse=True))
    assert "thickness" in _err(_add(session, part_id, "rib", {"sketch": sid2, "thickness": -1}))


def test_a_rib_follows_a_changed_parameter():
    session, part, part_id = _bracket()
    sid = _sketch(session, part_id, _gusset_sketch(reverse=True))
    rib = _ok(_add(session, part_id, "rib", {"sketch": sid, "thickness": 4}))
    base = _vol(part) - _GUSSET_AREA * 4
    session.execute("feature_edit", {"part_id": part_id, "feature_id": rib, "params": {"thickness": 8}})
    assert _vol(part) == pytest.approx(base + _GUSSET_AREA * 8, rel=1e-6)


def test_the_new_feature_types_are_described_for_the_assistant():
    from shincad.core.features import get_feature_type

    for name in ("rib", "dome"):
        feature_type = get_feature_type(name)
        assert feature_type.description and feature_type.schema["additionalProperties"] is False
        for key, prop in feature_type.schema["properties"].items():
            assert prop.get("description"), (name, key)
