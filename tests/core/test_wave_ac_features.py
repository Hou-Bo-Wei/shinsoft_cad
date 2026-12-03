"""Wave AC: weldment feature types (結構構件, 修剪/延伸, 頂蓋, 角板), the cut list and its commands."""

from __future__ import annotations

import math

import pytest

from shincad.core import cutlist
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel import bodies as bd
from shincad.kernel.references import face_reference
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch3d.model import Sketch3D


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "frame"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _add(session, part_id, type_name, params, name=""):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params, "name": name})


def _ok(result) -> str:
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _frame_sketch(width=1000, depth=600) -> Sketch3D:
    sk = Sketch3D()
    ids = [sk.add_point(*p).id for p in ((0, 0, 0), (width, 0, 0), (width, depth, 0), (0, depth, 0))]
    for i in range(4):
        sk.add_line(ids[i], ids[(i + 1) % 4])
    return sk


def _frame(session, part_id, **params):
    sketch = _ok(_add(session, part_id, "sketch3d", {"sketch": _frame_sketch().to_dict()}))
    body = {"profile_type": "square_tube", "size": "40x40x3", "groups": [{"sketch": sketch}], **params}
    return sketch, _ok(_add(session, part_id, "structural_member", body))


def test_frame_of_square_tubes_is_four_bodies_with_a_grouped_cut_list():
    session, part, part_id = _session()
    _, member = _frame(session, part_id)
    assert len(bd.solids_of(part.shape)) == 4
    rows = cutlist.cut_list(part)
    assert [(r.item, r.quantity, r.description) for r in rows] == [(1, 2, "方管 40x40x3"), (2, 2, "方管 40x40x3")]
    assert [r.length for r in rows] == [1040.0, 640.0]
    assert all((r.angle1, r.angle2) == (45.0, 45.0) for r in rows)
    assert rows[0].name == "除料清單項目1(2)"
    names = [m["name"] for m in cutlist.weldment_members(part)]
    assert names == [f"結構構件1[{i}]" for i in range(1, 5)]
    assert part.find(member).type == "structural_member"


def test_cut_list_groups_members_that_differ_only_in_direction():
    # a 1000 x 1000 square: all four members are the same piece
    session, part, part_id = _session()
    sketch = _ok(_add(session, part_id, "sketch3d", {"sketch": _frame_sketch(1000, 1000).to_dict()}))
    _ok(_add(session, part_id, "structural_member", {"groups": [{"sketch": sketch}]}))
    rows = cutlist.cut_list(part)
    assert len(rows) == 1 and rows[0].quantity == 4 and rows[0].length == 1040.0


def test_butt_corners_and_group_overrides():
    session, part, part_id = _session()
    sketch = _ok(_add(session, part_id, "sketch3d", {"sketch": _frame_sketch().to_dict()}))
    _ok(_add(session, part_id, "structural_member", {"groups": [{"sketch": sketch}], "corner": "butt1", "gap": 1.0}))
    lengths = sorted(r.length for r in cutlist.cut_list(part))
    assert lengths == [558.0, 599.0, 999.0, 1040.0]
    # a per-group override beats the global corner
    session2, part2, part_id2 = _session()
    sketch2 = _ok(_add(session2, part_id2, "sketch3d", {"sketch": _frame_sketch().to_dict()}))
    _ok(_add(session2, part_id2, "structural_member", {"corner": "butt1", "groups": [{"sketch": sketch2, "corner": "miter"}]}))
    assert {r.angle1 for r in cutlist.cut_list(part2)} == {45.0}


def test_members_on_a_plain_2d_sketch_with_entity_filter():
    session, part, part_id = _session()
    sk = Sketch(SketchPlane.named("top"))
    sk.add_line_xy(0, 0, 500, 0)
    sk.add_line_xy(500, 0, 500, 300)
    sk.add_line_xy(500, 300, 0, 300)
    sketch = _ok(_add(session, part_id, "sketch", {"sketch": sk.to_dict()}))
    _ok(_add(session, part_id, "structural_member", {"profile_type": "angle", "size": "50x50x6", "groups": [{"sketch": sketch}]}))
    assert len(bd.solids_of(part.shape)) == 3
    assert {r.description for r in cutlist.cut_list(part)} == {"角鋼 50x50x6"}
    only = Sketch.from_dict(part.find(sketch).params["sketch"]).lines[0].id
    session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": part.features[-1].id, "params": {"groups": [{"sketch": sketch, "entities": [only]}]}},
    )
    assert len(bd.solids_of(part.shape)) == 1


def test_arc_segments_become_swept_members():
    session, part, part_id = _session()
    sk = Sketch3D()
    a, m, b = (sk.add_point(*p).id for p in ((0, 0, 0), (100, 100, 0), (200, 0, 0)))
    sk.add_arc(a, m, b)
    sketch = _ok(_add(session, part_id, "sketch3d", {"sketch": sk.to_dict()}))
    _ok(_add(session, part_id, "structural_member", {"profile_type": "pipe", "size": "34x3.2", "groups": [{"sketch": sketch}]}))
    assert len(bd.solids_of(part.shape)) == 1
    row = cutlist.cut_list(part)[0]
    assert row.description == "圓管 34x3.2"
    assert row.length == pytest.approx(200, abs=40)


def test_errors_are_readable():
    session, part, part_id = _session()
    sketch = _ok(_add(session, part_id, "sketch3d", {"sketch": _frame_sketch().to_dict()}))
    bad_size = _add(session, part_id, "structural_member", {"size": "1x1x1", "groups": [{"sketch": sketch}]})
    assert bad_size.data["state"] == "error" and "方管" in bad_size.data["message"]
    bad_type = _add(session, part_id, "structural_member", {"profile_type": "wood", "groups": [{"sketch": sketch}]})
    assert bad_type.data["state"] == "error" and "wood" in bad_type.data["message"]
    missing = _add(session, part_id, "structural_member", {"groups": [{"sketch": "nope"}]})
    assert missing.data["state"] == "error"
    empty = Sketch3D()
    empty.add_point(0, 0, 0)
    sk_empty = _ok(_add(session, part_id, "sketch3d", {"sketch": empty.to_dict()}))
    none = _add(session, part_id, "structural_member", {"groups": [{"sketch": sk_empty}]})
    assert none.data["state"] == "error" and "線段" in none.data["message"]
    assert cutlist.cut_list(part) == []


def test_editing_the_sketch_updates_the_members_and_the_cut_list():
    session, part, part_id = _session()
    sketch, _ = _frame(session, part_id)
    session.execute(
        "feature_edit", {"part_id": part_id, "feature_id": sketch, "params": {"sketch": _frame_sketch(1500, 600).to_dict()}}
    )
    assert sorted({r.length for r in cutlist.cut_list(part)}) == [640.0, 1540.0]


def test_weld_trim_to_a_plane_and_to_a_body():
    session, part, part_id = _session()
    sketch = Sketch3D()
    ids = [sketch.add_point(*p).id for p in ((0, 0, 0), (1000, 0, 0), (0, 300, 0), (400, 300, 0))]
    sketch.add_line(ids[0], ids[1])
    sketch.add_line(ids[2], ids[3])
    sk_id = _ok(_add(session, part_id, "sketch3d", {"sketch": sketch.to_dict()}))
    _ok(_add(session, part_id, "structural_member", {"groups": [{"sketch": sk_id}], "corner": "none"}))
    plane = _ok(_add(session, part_id, "ref_plane", {"base": {"kind": "datum", "name": "right"}, "offset": 700}))
    short = min(range(2), key=lambda i: bd.list_bodies(part.shape)[i].volume)
    ref = bd.body_reference(part.shape, short)
    _ok(_add(session, part_id, "weld_trim", {"members": [ref], "plane": {"kind": "plane_feature", "feature": plane}, "end": "end"}))
    lengths = sorted(r.length for r in cutlist.cut_list(part))
    assert lengths == [700.0, 1000.0]  # the 400 mm member was extended to the plane x = 700


def test_weld_trim_extends_a_member_up_to_another_body():
    session, part, part_id = _session()
    sketch = Sketch3D()
    ids = [sketch.add_point(*p).id for p in ((0, 0, 0), (400, 0, 0), (700, -200, 0), (700, 200, 0))]
    sketch.add_line(ids[0], ids[1])
    sketch.add_line(ids[2], ids[3])
    sk_id = _ok(_add(session, part_id, "sketch3d", {"sketch": sketch.to_dict()}))
    _ok(_add(session, part_id, "structural_member", {"groups": [{"sketch": sk_id}], "corner": "none"}))
    volumes = [b.volume for b in bd.list_bodies(part.shape)]
    short = volumes.index(min(volumes))
    cross = 1 - short
    trim = _ok(
        _add(
            session, part_id, "weld_trim",
            {"members": [bd.body_reference(part.shape, short)], "bodies": [bd.body_reference(part.shape, cross)], "end": "end"},
        )
    )
    assert part.statuses[trim].state == "ok"
    assert sorted(r.length for r in cutlist.cut_list(part)) == [400.0, 680.0]  # 700 minus half the 40 mm tube
    member = next(m for m in cutlist.weldment_members(part) if m["length"] == 680.0)
    assert member["end2"] == "trim"


def test_weld_trim_needs_a_weldment_and_a_bound():
    session, part, part_id = _session()
    box = _add(session, part_id, "box", {"dx": 10, "dy": 10, "dz": 10})
    assert box.data["state"] == "ok"
    ref = bd.body_reference(part.shape, 0)
    nothing = _add(session, part_id, "weld_trim", {"members": [ref]})
    assert nothing.data["state"] == "error" and "熔接" in nothing.data["message"]


def test_end_caps_and_the_cut_list_rows_of_caps():
    session, part, part_id = _session()
    sk = Sketch3D()
    a, b = sk.add_point(0, 0, 0).id, sk.add_point(500, 0, 0).id
    sk.add_line(a, b)
    sk_id = _ok(_add(session, part_id, "sketch3d", {"sketch": sk.to_dict()}))
    _ok(_add(session, part_id, "structural_member", {"groups": [{"sketch": sk_id}]}))
    cap = _ok(_add(session, part_id, "end_cap", {"thickness": 4}))
    assert len(bd.solids_of(part.shape)) == 3
    rows = cutlist.cut_list(part)
    assert [(r.description, r.quantity, r.length, r.kind) for r in rows] == [
        ("方管 40x40x3", 1, 500.0, "member"),
        ("頂蓋 方管 40x40x3", 2, 4.0, "cap"),
    ]
    only_end = _ok(_add(session, part_id, "end_cap", {"ends": "end", "direction": "inward", "thickness": 2}))
    assert len(bd.solids_of(part.shape)) == 4
    assert part.find(cap).type == "end_cap" and part.statuses[only_end].state == "ok"


def test_end_cap_without_a_free_end_is_an_error():
    session, part, part_id = _session()
    sketch, _ = _frame(session, part_id)
    result = _add(session, part_id, "end_cap", {})
    assert result.data["state"] == "error" and "端點" in result.data["message"]


def test_gusset_between_two_faces_is_a_separate_body():
    session, part, part_id = _session()
    _ok(_add(session, part_id, "box", {"dx": 200, "dy": 100, "dz": 20}))
    _ok(_add(session, part_id, "box", {"dx": 20, "dy": 100, "dz": 200, "x": 0, "y": 0, "z": 20}))
    shape = part.shape
    faces = shape.Faces()

    def find(predicate):
        return next(i for i, f in enumerate(faces) if predicate(f.normalAt(), f.Center()))

    # the top of the base plate beyond the wall (normal +Z, x ~ 120) and the +X side of the wall (normal +X, z ~ 120)
    top = find(lambda n, c: abs(n.z - 1) < 1e-6 and abs(c.z - 20) < 1e-6 and c.x > 100)
    side = find(lambda n, c: abs(n.x - 1) < 1e-6 and abs(c.x - 20) < 1e-6 and c.z > 100)
    result = _add(
        session, part_id, "gusset",
        {"faces": [{"kind": "face", "selector": face_reference(shape, top)}, {"kind": "face", "selector": face_reference(shape, side)}],
         "leg1": 50, "leg2": 50, "thickness": 6},
    )
    _ok(result)
    bodies = bd.list_bodies(part.shape)
    assert len(bodies) == 2
    gusset = min(bodies, key=lambda b: b.volume)
    assert gusset.volume == pytest.approx(0.5 * 50 * 50 * 6, rel=1e-6)
    assert gusset.bbox_min[1] == pytest.approx(47, abs=1e-6) and gusset.bbox_max[1] == pytest.approx(53, abs=1e-6)  # mid way along Y
    row = cutlist.cut_list(part)
    assert row[-1].description == "角板 50x50 t6" and row[-1].kind == "gusset"


def test_gusset_rejects_parallel_faces():
    session, part, part_id = _session()
    _ok(_add(session, part_id, "box", {"dx": 50, "dy": 50, "dz": 50}))
    faces = part.shape.Faces()
    zs = [i for i, f in enumerate(faces) if abs(abs(f.normalAt().z) - 1) < 1e-6]
    result = _add(
        session, part_id, "gusset",
        {"faces": [{"kind": "face", "selector": face_reference(part.shape, i)} for i in zs]},
    )
    assert result.data["state"] == "error"


def test_commands_cutlist_get_export_and_profiles(tmp_path):
    session, part, part_id = _session()
    _frame(session, part_id)
    data = session.execute("cutlist_get", {"part_id": part_id}).data
    assert data["total_pieces"] == 4 and data["rows"][0]["description"] == "方管 40x40x3" and data["rows"][0]["quantity"] == 2
    path = tmp_path / "cut.csv"
    done = session.execute("cutlist_export_csv", {"part_id": part_id, "path": str(path)})
    assert done.ok and done.data["rows"] == 2
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig").splitlines()
    assert text[0] == "項次,數量,說明,長度 (mm),角度1 (°),角度2 (°)"
    assert text[1] == "1,2,方管 40x40x3,1040.00,45.00,45.00"
    listing = session.execute("weld_profile_list", {}).data
    assert {t["id"] for t in listing["types"]} >= {"square_tube", "pipe", "angle", "channel", "h_beam"}
    assert session.execute("weld_profile_list", {"type": "pipe"}).data["types"][0]["sizes"][0] == "21.7x2.8"
    assert not session.execute("weld_profile_list", {"type": "wood"}).ok
    empty_session, _, empty_id = _session()
    assert empty_session.execute("cutlist_get", {"part_id": empty_id}).data["rows"] == []
    assert not empty_session.execute("cutlist_export_csv", {"part_id": empty_id, "path": str(tmp_path / "x.csv")}).ok


def test_cut_list_survives_save_and_load(tmp_path):
    session, part, part_id = _session()
    _frame(session, part_id)
    path = tmp_path / "frame.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    loaded_part = loaded.parts[0]
    loaded_part.rebuild()
    assert [r.as_cells() for r in cutlist.cut_list(loaded_part)] == [r.as_cells() for r in cutlist.cut_list(part)]


def test_suppressing_the_members_empties_the_cut_list():
    session, part, part_id = _session()
    _, member = _frame(session, part_id)
    session.execute("feature_suppress", {"part_id": part_id, "feature_id": member, "suppressed": True})
    assert cutlist.cut_list(part) == []


def test_member_volume_is_area_times_centre_line_length_for_miters():
    session, part, part_id = _session()
    _frame(session, part_id)
    total = sum(b.volume for b in bd.list_bodies(part.shape))
    assert total == pytest.approx(444 * (1000 * 2 + 600 * 2), rel=1e-9)
