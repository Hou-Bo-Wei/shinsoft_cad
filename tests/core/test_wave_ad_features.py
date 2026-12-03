"""Wave AD: surface features (曲面) built through the session, like the app and the AI do."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel import bodies as bd
from shincad.kernel import surfaces as sf
from shincad.kernel.export import export_step
from shincad.kernel.measure import mass_properties
from shincad.kernel.references import face_reference
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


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


def _plane(z=0.0, kind="top") -> SketchPlane:
    if kind == "front":  # XZ plane, normal -Y
        return SketchPlane(origin=(0, 0, 0), x_dir=(1, 0, 0), y_dir=(0, 0, 1))
    return SketchPlane(origin=(0, 0, z), x_dir=(1, 0, 0), y_dir=(0, 1, 0))


def _sketch(session, pid, sketch) -> str:
    return _ok(_add(session, pid, "sketch", {"sketch": sketch.to_dict()}))


def _polyline(plane, points, closed=False) -> Sketch:
    sk = Sketch(plane)
    ids = [sk.add_point(*p) for p in points]
    pairs = list(zip(ids, ids[1:]))
    if closed:
        pairs.append((ids[-1], ids[0]))
    for a, b in pairs:
        sk.add_line(a, b)
    return sk


def _area(shape) -> float:
    return float(sum(i.area for i in sf.list_surface_bodies(shape)))


def _surface_ref(part, index=0):
    return sf.surface_reference(part.shape, index)


# ---------------------------------------------------------------------------
# creating surfaces
# ---------------------------------------------------------------------------


def test_extruded_surface_open_profile_area():
    session, part, pid = _session()
    sid = _sketch(session, pid, _polyline(_plane(), [(0, 0), (10, 0), (10, 5)]))
    _ok(_add(session, pid, "extruded_surface", {"sketch": sid, "depth": 7}))
    assert not part.shape.Solids()
    infos = sf.list_surface_bodies(part.shape)
    assert len(infos) == 1 and not infos[0].closed
    assert infos[0].area == pytest.approx((10 + 5) * 7, rel=1e-9)


def test_extruded_surface_symmetric_and_two_sided_and_reverse():
    session, part, pid = _session()
    sid = _sketch(session, pid, _polyline(_plane(), [(0, 0), (10, 0)]))
    fid = _ok(_add(session, pid, "extruded_surface", {"sketch": sid, "depth": 8, "end": "symmetric"}))
    box = part.shape.BoundingBox()
    assert (box.zmin, box.zmax) == (pytest.approx(-4), pytest.approx(4))
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"end": "two_sided", "depth": 3, "depth2": 5}})
    box = part.shape.BoundingBox()
    assert (box.zmin, box.zmax) == (pytest.approx(-5), pytest.approx(3))
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"end": "blind", "depth": 6, "reverse": True}})
    box = part.shape.BoundingBox()
    assert (box.zmin, box.zmax) == (pytest.approx(-6), pytest.approx(0))


def test_extruded_surface_closed_profile_is_an_open_tube():
    session, part, pid = _session()
    sk = Sketch(_plane())
    sk.add_circle_xy(0, 0, 5)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "extruded_surface", {"sketch": sid, "depth": 10}))
    info = sf.list_surface_bodies(part.shape)[0]
    assert info.area == pytest.approx(2 * math.pi * 5 * 10, rel=1e-6)
    assert not info.closed


def test_revolved_surface_area_matches_cone():
    session, part, pid = _session()
    sk = Sketch(_plane(kind="front"))
    sk.add_line_xy(0, 0, 0, 10, construction=True)  # axis: Z
    sk.add_line_xy(0, 10, 4, 0)  # a cone side, radius 4 at the bottom, apex up
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "revolved_surface", {"sketch": sid, "axis": {"kind": "sketch_line", "line": next(e.id for e in sk.lines if e.construction)}}))
    slant = math.hypot(10, 4)
    assert _area(part.shape) == pytest.approx(math.pi * 4 * slant, rel=1e-6)


def test_revolved_surface_partial_angle():
    session, part, pid = _session()
    sk = Sketch(_plane(kind="front"))
    axis = sk.add_line_xy(0, 0, 0, 10, construction=True)[0]
    sk.add_line_xy(3, 0, 3, 10)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "revolved_surface", {"sketch": sid, "axis": {"kind": "sketch_line", "line": axis}, "angle": 90}))
    assert _area(part.shape) == pytest.approx(0.25 * 2 * math.pi * 3 * 10, rel=1e-6)


def test_lofted_surface_between_circles():
    session, part, pid = _session()
    a = Sketch(_plane(0))
    a.add_circle_xy(0, 0, 5)
    b = Sketch(_plane(10))
    b.add_circle_xy(0, 0, 3)
    ids = [_sketch(session, pid, a), _sketch(session, pid, b)]
    _ok(_add(session, pid, "lofted_surface", {"profiles": ids}))
    assert _area(part.shape) == pytest.approx(math.pi * (5 + 3) * math.hypot(2, 10), rel=1e-6)


def test_lofted_surface_open_profiles_ruled():
    session, part, pid = _session()
    a = _polyline(_plane(0), [(0, 0), (10, 0)])
    b = _polyline(_plane(8), [(0, 0), (10, 0)])
    ids = [_sketch(session, pid, a), _sketch(session, pid, b)]
    _ok(_add(session, pid, "lofted_surface", {"profiles": ids, "ruled": True}))
    assert _area(part.shape) == pytest.approx(80.0, rel=1e-9)


def test_swept_surface_area():
    session, part, pid = _session()
    profile = _polyline(_plane(), [(0, 0), (6, 0)])  # a 6 mm segment on the XY plane
    path = Sketch(_plane(kind="front"))
    path.add_line_xy(0, 0, 0, 12)  # straight up from the profile start
    ids = [_sketch(session, pid, profile), _sketch(session, pid, path)]
    _ok(_add(session, pid, "swept_surface", {"profile": ids[0], "path": ids[1]}))
    assert _area(part.shape) == pytest.approx(6 * 12, rel=1e-6)


def test_planar_surface_from_sketch_with_hole_and_from_edges():
    session, part, pid = _session()
    sk = Sketch(_plane())
    sk.add_rectangle(0, 0, 20, 10)
    sk.add_circle_xy(10, 5, 2)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "planar_surface", {"sketch": sid}))
    assert _area(part.shape) == pytest.approx(200 - math.pi * 4, rel=1e-6)


def test_planar_surface_needs_a_source():
    session, part, pid = _session()
    assert "封閉輪廓" in _err(_add(session, pid, "planar_surface", {}))


def test_surface_does_not_disturb_solids_and_later_solid_features():
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 20, 20)
    bid = _sketch(session, pid, base)
    _ok(_add(session, pid, "extrude", {"sketch": bid, "depth": 10}))
    line = _polyline(_plane(30), [(0, 0), (10, 0)])
    lid = _sketch(session, pid, line)
    _ok(_add(session, pid, "extruded_surface", {"sketch": lid, "depth": 5}))
    assert len(part.shape.Solids()) == 1 and len(sf.list_surface_bodies(part.shape)) == 1
    # a solid feature after the surface still sees only the solid, and the surface stays
    second = Sketch(_plane(10))
    second.add_rectangle(5, 5, 15, 15)
    s2 = _sketch(session, pid, second)
    _ok(_add(session, pid, "extrude", {"sketch": s2, "depth": 5}))
    assert measure_volume(part.shape.Solids()[0]).value == pytest.approx(20 * 20 * 10 + 10 * 10 * 5, rel=1e-9)
    assert len(sf.list_surface_bodies(part.shape)) == 1
    # solids come first in the compound, so a face of the solid keeps its index
    owners = sf.surface_face_owners(part.shape)
    assert owners[-1] == 0 and all(o == -1 for o in owners[:-1])


def test_mass_properties_ignore_surfaces_and_export_step_keeps_them(tmp_path):
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 10, 10)
    bid = _sketch(session, pid, base)
    _ok(_add(session, pid, "extrude", {"sketch": bid, "depth": 10}))
    props_before = mass_properties(part.shape, 1000.0)
    line = _polyline(_plane(30), [(0, 0), (10, 0)])
    lid = _sketch(session, pid, line)
    _ok(_add(session, pid, "extruded_surface", {"sketch": lid, "depth": 5}))
    props = mass_properties(part.shape, 1000.0)
    assert props.volume == pytest.approx(props_before.volume, rel=1e-9)
    assert props.mass == pytest.approx(props_before.mass, rel=1e-9)
    assert props.center == pytest.approx(props_before.center, abs=1e-6)
    assert props.area == pytest.approx(props_before.area + 50.0, rel=1e-9)
    out = tmp_path / "mixed.step"
    export_step(part.shape, out)
    back = cq.importers.importStep(str(out)).val()
    assert len(back.Solids()) == 1
    assert len(sf.free_faces(back)) == 1
    # a surface-only part exports too, and has zero mass
    session3, part3, pid3 = _session()
    sid = _sketch(session3, pid3, _polyline(_plane(), [(0, 0), (10, 0)]))
    _ok(_add(session3, pid3, "extruded_surface", {"sketch": sid, "depth": 4}))
    export_step(part3.shape, tmp_path / "surface.step")
    only = mass_properties(part3.shape, 1000.0)
    assert only.volume == 0.0 and only.mass == 0.0 and only.area == pytest.approx(40.0)


# ---------------------------------------------------------------------------
# knit / thicken / cut / trim
# ---------------------------------------------------------------------------


def _box_of_planar_surfaces(session, pid, size=10.0):
    """Six planar surface features: the faces of a cube, as surface bodies that touch edge to edge."""
    for k, (axis, level) in enumerate([("z", 0), ("z", size), ("x", 0), ("x", size), ("y", 0), ("y", size)]):
        if axis == "z":
            sk = Sketch(_plane(level))
            sk.add_rectangle(0, 0, size, size)
        elif axis == "x":
            sk = Sketch(SketchPlane(origin=(level, 0, 0), x_dir=(0, 1, 0), y_dir=(0, 0, 1)))
            sk.add_rectangle(0, 0, size, size)
        else:
            sk = Sketch(SketchPlane(origin=(0, level, 0), x_dir=(1, 0, 0), y_dir=(0, 0, 1)))
            sk.add_rectangle(0, 0, size, size)
        sid = _sketch(session, pid, sk)
        _ok(_add(session, pid, "planar_surface", {"sketch": sid}))


def test_knit_six_planar_surfaces_into_a_solid_cube():
    session, part, pid = _session()
    _box_of_planar_surfaces(session, pid)
    assert len(sf.list_surface_bodies(part.shape)) == 6
    _ok(_add(session, pid, "knit_surface", {"try_solid": True}))
    assert not sf.has_surface_bodies(part.shape)
    solids = part.shape.Solids()
    assert len(solids) == 1
    assert measure_volume(solids[0]).value == pytest.approx(1000.0, rel=1e-9)


def test_knit_without_try_solid_gives_a_closed_surface():
    session, part, pid = _session()
    _box_of_planar_surfaces(session, pid)
    _ok(_add(session, pid, "knit_surface", {"try_solid": False}))
    infos = sf.list_surface_bodies(part.shape)
    assert len(infos) == 1 and infos[0].closed and infos[0].face_count == 6
    assert not part.shape.Solids()


def test_knit_leaves_open_result_as_surface():
    session, part, pid = _session()
    _box_of_planar_surfaces(session, pid)
    # delete the top face before knitting: five faces knit into an open box
    top = next(i for i, f in enumerate(part.shape.Faces()) if abs(f.Center().z - 10) < 1e-6 and abs(f.normalAt().z) > 0.9)
    ref = {"kind": "face", "selector": face_reference(part.shape, top)}
    _ok(_add(session, pid, "delete_surface_faces", {"faces": [ref]}))
    assert len(sf.list_surface_bodies(part.shape)) == 5
    _ok(_add(session, pid, "knit_surface", {}))
    infos = sf.list_surface_bodies(part.shape)
    assert len(infos) == 1 and not infos[0].closed and infos[0].face_count == 5
    assert not part.shape.Solids()


def test_thicken_planar_surface_volume_and_sides():
    session, part, pid = _session()
    sk = Sketch(_plane())
    sk.add_rectangle(0, 0, 20, 10)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "planar_surface", {"sketch": sid}))
    fid = _ok(_add(session, pid, "thicken", {"thickness": 3}))
    assert not sf.has_surface_bodies(part.shape)  # the surface was consumed
    assert measure_volume(part.shape).value == pytest.approx(20 * 10 * 3, rel=1e-9)
    box1 = part.shape.BoundingBox()
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"side": "side2"}})
    box2 = part.shape.BoundingBox()
    assert (box1.zmin + box1.zmax) * (box2.zmin + box2.zmax) < 0  # opposite sides of the plane
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"side": "both"}})
    box3 = part.shape.BoundingBox()
    assert measure_volume(part.shape).value == pytest.approx(600.0, rel=1e-9)
    assert (box3.zmin, box3.zmax) == (pytest.approx(-1.5), pytest.approx(1.5))


def test_thicken_curved_surface_volume():
    session, part, pid = _session()
    sk = Sketch(_plane())
    sk.add_circle_xy(0, 0, 10)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "extruded_surface", {"sketch": sid, "depth": 20}))
    _ok(_add(session, pid, "thicken", {"thickness": 1, "side": "both"}))
    expected = math.pi * (10.5**2 - 9.5**2) * 20
    assert measure_volume(part.shape).value == pytest.approx(expected, rel=1e-4)


def test_thicken_merge_with_existing_solid():
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 20, 20)
    bid = _sketch(session, pid, base)
    _ok(_add(session, pid, "extrude", {"sketch": bid, "depth": 10}))
    top = Sketch(_plane(10))
    top.add_rectangle(5, 5, 15, 15)
    _ok(_add(session, pid, "planar_surface", {"sketch": _sketch(session, pid, top)}))
    up = "side1" if sf.surface_bodies(part.shape)[0].Faces()[0].normalAt().z > 0 else "side2"
    down = "side2" if up == "side1" else "side1"
    fid = _ok(_add(session, pid, "thicken", {"thickness": 4, "side": up, "merge": True}))
    assert len(part.shape.Solids()) == 1
    assert measure_volume(part.shape).value == pytest.approx(4000 + 10 * 10 * 4, rel=1e-9)
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"side": down}})
    assert measure_volume(part.shape).value == pytest.approx(4000, rel=1e-9)  # grown into the block: nothing added
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"side": up, "merge": False}})
    assert len(part.shape.Solids()) == 2  # a separate body that only touches the block


def test_surface_cut_removes_one_side_and_reverse():
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 20, 10)
    bid = _sketch(session, pid, base)
    _ok(_add(session, pid, "extrude", {"sketch": bid, "depth": 10}))
    # a planar surface at x = 8, bigger than the block
    sk = Sketch(SketchPlane(origin=(8, 0, 0), x_dir=(0, 1, 0), y_dir=(0, 0, 1)))
    sk.add_rectangle(-5, -5, 15, 15)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "planar_surface", {"sketch": sid}))
    surface_ref = _surface_ref(part)
    normal_x = sf.surface_bodies(part.shape)[0].Faces()[0].normalAt().x
    fid = _ok(_add(session, pid, "surface_cut", {"surface": surface_ref}))
    volume = measure_volume(part.shape).value
    # the side the normal points to is removed
    expected_left, expected_right = 8 * 100, 12 * 100
    assert volume == pytest.approx(expected_right if normal_x < 0 else expected_left, rel=1e-9)
    assert sf.has_surface_bodies(part.shape)  # the surface stays
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"reverse": True}})
    assert measure_volume(part.shape).value == pytest.approx(expected_left if normal_x < 0 else expected_right, rel=1e-9)


def test_surface_cut_must_pass_through():
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 20, 10)
    bid = _sketch(session, pid, base)
    _ok(_add(session, pid, "extrude", {"sketch": bid, "depth": 10}))
    sk = Sketch(SketchPlane(origin=(8, 0, 0), x_dir=(0, 1, 0), y_dir=(0, 0, 1)))
    sk.add_rectangle(2, 2, 6, 6)  # a small patch inside the block
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "planar_surface", {"sketch": sid}))
    assert "完全分開" in _err(_add(session, pid, "surface_cut", {"surface": _surface_ref(part)}))


def _wall(session, pid, x_from=0.0, x_to=10.0, y=0.0, h=10.0):
    sk = _polyline(_plane(), [(x_from, y), (x_to, y)])
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "extruded_surface", {"sketch": sid, "depth": h}))


def test_trim_with_plane_keeps_the_right_side():
    session, part, pid = _session()
    _wall(session, pid)  # a wall x 0..10, z 0..10 on y = 0
    fid = _ok(_add(session, pid, "trim_surface", {"tool": {"kind": "datum", "name": "right"}, "keep": "positive"}))
    # the right plane is x = 0 with +X normal: the whole wall is on the positive side
    assert _area(part.shape) == pytest.approx(100.0, rel=1e-9)
    # a plane at x = 4 via a datum plane feature
    session2, part2, pid2 = _session()
    _wall(session2, pid2)
    plane_id = _ok(_add(session2, pid2, "ref_plane", {"mode": "offset", "base": {"kind": "datum", "name": "right"}, "offset": 4}))
    tid = _ok(_add(session2, pid2, "trim_surface", {"tool": {"kind": "plane_feature", "feature": plane_id}, "keep": "positive"}))
    box = part2.shape.BoundingBox()
    assert box.xmin == pytest.approx(4.0, abs=1e-5) and box.xmax == pytest.approx(10.0, abs=1e-5)
    assert _area(part2.shape) == pytest.approx(60.0, rel=1e-9)
    session2.execute("feature_edit", {"part_id": pid2, "feature_id": tid, "params": {"keep": "negative"}})
    box = part2.shape.BoundingBox()
    assert box.xmax == pytest.approx(4.0, abs=1e-5) and box.xmin == pytest.approx(0.0, abs=1e-5)
    assert _area(part2.shape) == pytest.approx(40.0, rel=1e-9)
    assert fid


def test_trim_by_pieces_point_keeps_the_picked_piece():
    session, part, pid = _session()
    _wall(session, pid)
    plane_id = _ok(_add(session, pid, "ref_plane", {"mode": "offset", "base": {"kind": "datum", "name": "right"}, "offset": 4}))
    _ok(
        _add(
            session,
            pid,
            "trim_surface",
            {"tool": {"kind": "plane_feature", "feature": plane_id}, "pieces": [[2.0, 0.0, 5.0]], "pieces_mode": "keep"},
        )
    )
    assert _area(part.shape) == pytest.approx(40.0, rel=1e-9)
    assert part.shape.BoundingBox().xmax == pytest.approx(4.0, abs=1e-6)


def test_trim_with_sketch_and_with_surface_tool():
    session, part, pid = _session()
    _wall(session, pid)  # wall on y = 0, x 0..10, z 0..10
    # a sketch line on the top plane at x = 6, running along Y: extruded through everything it cuts the wall at x = 6
    cutter = _polyline(_plane(), [(6, -5), (6, 5)])
    cid = _sketch(session, pid, cutter)
    fid = _ok(_add(session, pid, "trim_surface", {"tool": {"kind": "sketch", "feature": cid}, "keep": "positive"}))
    first = part.shape.BoundingBox()
    area_a = _area(part.shape)
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"keep": "negative"}})
    second = part.shape.BoundingBox()
    area_b = _area(part.shape)
    assert sorted([round(area_a), round(area_b)]) == [40, 60]
    # the two keeps are the two sides of x = 6
    lows = sorted([first.xmin, second.xmin])
    assert lows[0] == pytest.approx(0.0, abs=1e-5) and lows[1] == pytest.approx(6.0, abs=1e-5)
    # a surface tool: a second wall across the first one; the tool itself stays whole
    session2, part2, pid2 = _session()
    _wall(session2, pid2)
    cross = _polyline(_plane(), [(5, -5), (5, 5)])
    xid = _sketch(session2, pid2, cross)
    _ok(_add(session2, pid2, "extruded_surface", {"sketch": xid, "depth": 10}))
    tool_ref = sf.surface_reference(part2.shape, 1)
    _ok(_add(session2, pid2, "trim_surface", {"tool": tool_ref, "surfaces": [sf.surface_reference(part2.shape, 0)]}))
    areas = sorted(i.area for i in sf.list_surface_bodies(part2.shape))
    assert areas[-1] == pytest.approx(100.0, rel=1e-9)  # the tool wall: 10 x 10
    assert areas[0] == pytest.approx(50.0, rel=1e-9)  # the trimmed wall: half of 10 x 10


def test_trim_mutual_two_crossing_walls():
    session, part, pid = _session()
    _wall(session, pid)  # y = 0, x 0..10
    cross = _polyline(_plane(), [(5, -5), (5, 5)])
    xid = _sketch(session, pid, cross)
    _ok(_add(session, pid, "extruded_surface", {"sketch": xid, "depth": 10}))
    refs = [sf.surface_reference(part.shape, i) for i in range(2)]
    _ok(_add(session, pid, "trim_surface", {"mode": "mutual", "surfaces": refs, "keep": "positive"}))
    areas = [round(i.area) for i in sf.list_surface_bodies(part.shape)]
    assert areas == [50, 50]  # each wall keeps the half on the positive side of the other
    assert "至少" in _err(_add(session, pid, "trim_surface", {"mode": "mutual", "surfaces": refs[:1]}))


def test_trim_removing_everything_is_an_error():
    session, part, pid = _session()
    _wall(session, pid)
    msg = _err(_add(session, pid, "trim_surface", {"tool": {"kind": "datum", "name": "right"}, "keep": "negative"}))
    assert "沒有留下" in msg


def test_offset_surface_of_a_solid_face_and_of_a_surface():
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 10, 10)
    bid = _sketch(session, pid, base)
    _ok(_add(session, pid, "extrude", {"sketch": bid, "depth": 5}))
    top = next(i for i in list_faces(part.shape) if i.normal is not None and i.normal[2] > 0.9)
    ref = {"kind": "face", "selector": face_reference(part.shape, top.index)}
    _ok(_add(session, pid, "offset_surface", {"faces": [ref], "distance": 3}))
    info = sf.list_surface_bodies(part.shape)[0]
    assert info.area == pytest.approx(100.0, rel=1e-9)
    assert info.center[2] == pytest.approx(8.0, abs=1e-6)  # 5 + 3, outward
    assert measure_volume(part.shape.Solids()[0]).value == pytest.approx(500.0, rel=1e-9)
    # offset of the surface body by 0 is a plain copy
    _ok(_add(session, pid, "offset_surface", {"surfaces": [sf.surface_reference(part.shape, 0)], "distance": 0}))
    assert len(sf.list_surface_bodies(part.shape)) == 2


def test_fill_surface_closes_a_boundary():
    session, part, pid = _session()
    # four wall strips make a square frame, and a fill closes the top of the frame
    for k, pts in enumerate([[(0, 0), (10, 0)], [(10, 0), (10, 10)], [(10, 10), (0, 10)], [(0, 10), (0, 0)]]):
        sid = _sketch(session, pid, _polyline(_plane(), pts))
        _ok(_add(session, pid, "extruded_surface", {"sketch": sid, "depth": 5}))
    _ok(_add(session, pid, "knit_surface", {"try_solid": False}))
    shape = part.shape
    edges = [e for e in shape.Edges() if abs(e.Center().z - 5) < 1e-6]
    from shincad.kernel.references import edge_reference

    refs = [{"kind": "edge", "selector": edge_reference(shape, i)} for i, e in enumerate(shape.Edges()) if abs(e.Center().z - 5) < 1e-6]
    assert len(edges) == 4
    _ok(_add(session, pid, "fill_surface", {"edges": refs}))
    assert any(i.area == pytest.approx(100.0, rel=1e-6) for i in sf.list_surface_bodies(part.shape))


def test_extend_surface_grows_the_surface():
    session, part, pid = _session()
    _wall(session, pid)
    from shincad.kernel.references import edge_reference

    shape = part.shape
    top = next(i for i, e in enumerate(shape.Edges()) if abs(e.Center().z - 10) < 1e-6)
    ref = {"kind": "edge", "selector": edge_reference(shape, top)}
    fid = _ok(_add(session, pid, "extend_surface", {"edges": [ref], "distance": 4}))
    infos = sf.list_surface_bodies(part.shape)
    assert len(infos) == 1 and infos[0].area == pytest.approx(10 * 14, rel=1e-6)
    assert part.shape.BoundingBox().zmax == pytest.approx(14.0, abs=1e-6)
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"mode": "same_surface"}})
    assert _area(part.shape) == pytest.approx(10 * 14, rel=1e-6)


def test_delete_faces_of_a_solid_leaves_a_surface_and_delete_surface():
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 10, 10)
    bid = _sketch(session, pid, base)
    _ok(_add(session, pid, "extrude", {"sketch": bid, "depth": 10}))
    top = next(i for i in list_faces(part.shape) if i.normal is not None and i.normal[2] > 0.9)
    ref = {"kind": "face", "selector": face_reference(part.shape, top.index)}
    _ok(_add(session, pid, "delete_surface_faces", {"faces": [ref]}))
    assert not part.shape.Solids()
    infos = sf.list_surface_bodies(part.shape)
    assert len(infos) == 1 and infos[0].face_count == 5 and not infos[0].closed
    assert infos[0].area == pytest.approx(500.0, rel=1e-9)
    only = {"surfaces": [sf.surface_reference(part.shape, 0)]}
    assert "沒有任何" in _err(_add(session, pid, "delete_surface", only))  # nothing would be left
    session.execute("undo", {})
    extra = _sketch(session, pid, _polyline(_plane(30), [(0, 0), (4, 0)]))
    _ok(_add(session, pid, "extruded_surface", {"sketch": extra, "depth": 3}))
    bodies = sf.list_surface_bodies(part.shape)
    small = next(i for i in bodies if i.area == pytest.approx(12.0))
    _ok(_add(session, pid, "delete_surface", {"surfaces": [sf.surface_reference(part.shape, small.index)]}))
    assert [round(i.area) for i in sf.list_surface_bodies(part.shape)] == [500]


def test_surface_part_saves_and_reloads(tmp_path):
    session, part, pid = _session()
    sid = _sketch(session, pid, _polyline(_plane(), [(0, 0), (10, 0), (10, 5)]))
    _ok(_add(session, pid, "extruded_surface", {"sketch": sid, "depth": 7}))
    path = tmp_path / "s.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    loaded_part = loaded.parts[0]
    loaded_part.rebuild()
    assert _area(loaded_part.shape) == pytest.approx(105.0, rel=1e-9)


def test_surface_types_registered_with_complete_schemas():
    from shincad.core.features import list_feature_types

    wanted = {
        "extruded_surface", "revolved_surface", "swept_surface", "lofted_surface", "planar_surface", "offset_surface",
        "fill_surface", "extend_surface", "trim_surface", "knit_surface", "thicken", "surface_cut",
        "delete_surface_faces", "delete_surface",
    }
    found = {ft.name: ft for ft in list_feature_types() if ft.name in wanted}
    assert set(found) == wanted
    for ft in found.values():
        assert ft.surface_aware and ft.description and ft.label
        for key, prop in ft.schema["properties"].items():
            assert prop.get("description"), f"{ft.name}.{key} has no description"


def test_bodies_ignore_surfaces():
    session, part, pid = _session()
    base = Sketch(_plane())
    base.add_rectangle(0, 0, 10, 10)
    _ok(_add(session, pid, "extrude", {"sketch": _sketch(session, pid, base), "depth": 10}))
    _ok(_add(session, pid, "extruded_surface", {"sketch": _sketch(session, pid, _polyline(_plane(30), [(0, 0), (4, 0)])), "depth": 3}))
    assert len(bd.list_bodies(part.shape)) == 1
    assert len(sf.list_surface_bodies(part.shape)) == 1
