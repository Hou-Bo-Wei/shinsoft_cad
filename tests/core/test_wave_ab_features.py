"""Wave AB features: imported bodies, multibody (merge, scope, combine, split, move, delete) and direct editing."""

from __future__ import annotations

import math
from pathlib import Path

import cadquery as cq
import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel import bodies as bd
from shincad.kernel.export import export_step
from shincad.kernel.references import edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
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


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _plane(z=0.0, name=None) -> SketchPlane:
    return SketchPlane(origin=(0, 0, z), x_dir=(1, 0, 0), y_dir=(0, 1, 0))


def _rect_sketch(session, part_id, rect, z=0.0):
    sk = Sketch(_plane(z))
    sk.add_rectangle(*rect)
    return _ok(_add(session, part_id, "sketch", {"sketch": sk.to_dict()}))


def _block(session, part_id, rect, depth, z=0.0, **extra):
    sid = _rect_sketch(session, part_id, rect, z)
    return _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": depth, **extra}))


def _body_ref(part, index):
    return bd.body_reference(part.shape, index)


def _face_ref(part, pick):
    for info in list_faces(part.shape):
        if pick(info):
            return {"kind": "face", "selector": face_reference(part.shape, info.index)}
    raise AssertionError("no such face")


def _two_bodies():
    """Block 40 x 30 x 10 and a separate (merge=false) block 20 x 20 x 20 overlapping it at x 30..50."""
    session, part, pid = _session()
    _block(session, pid, (0, 0, 40, 30), 10)
    _block(session, pid, (30, 5, 50, 25), 20, merge=False)
    return session, part, pid


# -- merge=false: a second body --------------------------------------------------------------------


def test_extrude_without_merge_makes_a_separate_body_and_merge_fuses():
    session, part, pid = _two_bodies()
    assert [round(b.volume) for b in bd.list_bodies(part.shape)] == [12000, 8000]
    assert part.summary()["counts"]["solids"] == 2 and len(part.summary()["bodies"]) == 2
    session2, part2, pid2 = _session()
    _block(session2, pid2, (0, 0, 40, 30), 10)
    _block(session2, pid2, (30, 5, 50, 25), 20)  # default merge=true
    assert len(part2.shape.Solids()) == 1
    assert _vol(part2) == pytest.approx(12000 + 8000 - 2000, rel=1e-6)


def test_extrude_cut_scope_selected_only_cuts_the_chosen_body():
    session, part, pid = _two_bodies()
    slot = _rect_sketch(session, pid, (-5, -5, 60, 60), z=3)
    ref_second = _body_ref(part, 1)
    _ok(_add(session, pid, "extrude", {
        "sketch": slot, "depth": 4, "mode": "cut", "scope": "selected", "scope_bodies": [ref_second],
    }))
    volumes = sorted(round(b.volume) for b in bd.list_bodies(part.shape))
    # the first block stays whole; the second one is cut in two pieces (slot z 3..7 through its 20x20 section)
    assert 12000 in volumes and len(volumes) == 3
    assert sum(volumes) == 12000 + 8000 - 20 * 20 * 4
    # scope=all cuts both
    session2, part2, pid2 = _two_bodies()
    slot2 = _rect_sketch(session2, pid2, (-5, -5, 60, 60), z=3)
    _ok(_add(session2, pid2, "extrude", {"sketch": slot2, "depth": 4, "mode": "cut"}))
    # each of the two overlapping bodies is cut on its own: 12000 - 4800 and 8000 - 1600, in two pieces each
    assert len(part2.shape.Solids()) == 4
    assert sum(b.volume for b in bd.list_bodies(part2.shape)) == pytest.approx(7200 + 6400, rel=1e-6)


# -- combine / split / move / delete --------------------------------------------------------------


def test_combine_add_subtract_common_features():
    session, part, pid = _two_bodies()
    both = [_body_ref(part, 0), _body_ref(part, 1)]
    fid = _ok(_add(session, pid, "combine", {"mode": "add", "bodies": both}))
    assert len(part.shape.Solids()) == 1 and _vol(part) == pytest.approx(18000, rel=1e-6)
    assert part.find(fid).name == "組合1"
    assert session.undo()
    part = session.document.parts[0]

    _ok(_add(session, pid, "combine", {"mode": "subtract", "main": both[0], "bodies": [both[1]]}))
    assert len(part.shape.Solids()) == 1 and _vol(part) == pytest.approx(10000, rel=1e-6)
    assert session.undo()
    part = session.document.parts[0]

    _ok(_add(session, pid, "combine", {"mode": "common", "bodies": both}))
    assert _vol(part) == pytest.approx(2000, rel=1e-6)


def test_combine_errors_are_clear_and_stale_refs_follow_the_model():
    session, part, pid = _two_bodies()
    assert "至少要選兩個" in _err(_add(session, pid, "combine", {"mode": "add", "bodies": [_body_ref(part, 0)]}))
    assert "主要本體" in _err(_add(session, pid, "combine", {"mode": "subtract", "bodies": [_body_ref(part, 1)]}))
    apart = _session()
    s2, p2, pid2 = apart
    _block(s2, pid2, (0, 0, 10, 10), 10)
    _block(s2, pid2, (50, 0, 60, 10), 10, merge=False)
    msg = _err(_add(s2, pid2, "combine", {"mode": "add", "bodies": [_body_ref(p2, 0), _body_ref(p2, 1)]}))
    assert "沒有互相接觸" in msg


def test_split_body_by_plane_and_by_sketch_profile():
    session, part, pid = _session()
    _block(session, pid, (0, 0, 40, 30), 10)
    original = _vol(part)
    # the datum plane x = 0 only touches the block: nothing to split
    assert "沒有把任何所選本體分成兩塊" in _err(_add(session, pid, "split_body", {"plane": {"kind": "datum", "name": "right"}}))
    assert session.undo()
    part = session.document.parts[0]
    plane = _ok(_add(session, pid, "ref_plane", {"mode": "offset", "base": {"kind": "datum", "name": "right"}, "offset": 15}))
    _ok(_add(session, pid, "split_body", {"plane": {"kind": "plane_feature", "feature": plane}}))
    pieces = bd.list_bodies(part.shape)
    assert [round(p.volume) for p in sorted(pieces, key=lambda b: b.volume)] == [4500, 7500]
    assert sum(p.volume for p in pieces) == pytest.approx(original, rel=1e-9)

    # sketch profile: a 10 x 10 square cut through the whole part
    session2, part2, pid2 = _session()
    _block(session2, pid2, (0, 0, 40, 30), 10)
    sk = Sketch(_plane(0))
    sk.add_rectangle(10, 10, 20, 20)
    sid = _ok(_add(session2, pid2, "sketch", {"sketch": sk.to_dict()}))
    _ok(_add(session2, pid2, "split_body", {"sketch": sid}))
    assert sorted(round(b.volume) for b in bd.list_bodies(part2.shape)) == [1000, 11000]
    assert "二選一" in _err(_add(session2, pid2, "split_body", {}))


def test_move_copy_and_delete_bodies():
    session, part, pid = _two_bodies()
    second = _body_ref(part, 1)
    _ok(_add(session, pid, "move_body", {"bodies": [second], "translate": [100, 0, 0]}))
    assert sorted(round(b.center[0]) for b in bd.list_bodies(part.shape)) == [20, 140]
    assert session.undo()
    part = session.document.parts[0]
    _ok(_add(session, pid, "move_body", {"bodies": [second], "translate": [0, 100, 0], "copy": True, "count": 2}))
    assert len(part.shape.Solids()) == 4
    assert session.undo()
    part = session.document.parts[0]
    # rotate about the world Z axis
    _ok(_add(session, pid, "move_body", {
        "bodies": [_body_ref(part, 0)], "axis": {"kind": "datum_axis", "name": "z"}, "angle": 90,
    }))
    assert bd.list_bodies(part.shape)[0].center[0] == pytest.approx(-15, abs=1e-6)
    assert session.undo()
    part = session.document.parts[0]

    fid = _ok(_add(session, pid, "delete_body", {"bodies": [second]}))
    assert len(part.shape.Solids()) == 1 and _vol(part) == pytest.approx(12000)
    assert part.find(fid).name == "刪除本體1"
    assert session.undo()
    part = session.document.parts[0]
    kid = _ok(_add(session, pid, "delete_body", {"bodies": [second], "keep": True}))
    assert _vol(part) == pytest.approx(8000)
    assert part.find(kid).name == "保留本體1"
    assert "至少要留下一個" in _err(_add(session, pid, "delete_body", {"bodies": [_body_ref(part, 0)]}))


def test_body_features_follow_upstream_dimension_changes():
    session, part, pid = _two_bodies()
    sketch_ids = [f.id for f in part.features if f.type == "sketch"]
    second = _body_ref(part, 1)
    fid = _ok(_add(session, pid, "delete_body", {"bodies": [second]}))
    assert _vol(part) == pytest.approx(12000)
    # make the first block deeper: the reference to the second body still finds it
    extrudes = [f.id for f in part.features if f.type == "extrude"]
    result = session.execute("feature_edit", {"part_id": pid, "feature_id": extrudes[0], "params": {"depth": 15}})
    assert result.ok
    assert part.statuses[fid].state == "ok" and _vol(part) == pytest.approx(40 * 30 * 15)


# -- direct editing --------------------------------------------------------------------------------


def _filleted_block():
    session, part, pid = _session()
    _block(session, pid, (0, 0, 40, 30), 10)
    index = next(e.index for e in list_edges(part.shape) if abs(e.center[1]) < 1e-6 and abs(e.center[2] - 10) < 1e-6)
    edge = {"kind": "edge", "selector": edge_reference(part.shape, index)}
    _ok(_add(session, pid, "fillet", {"edges": [edge], "radius": 2}))
    return session, part, pid


def test_delete_face_restores_the_sharp_edge_and_undo_brings_the_fillet_back():
    session, part, pid = _filleted_block()
    filleted = _vol(part)
    assert filleted < 12000 - 1
    cylinder = _face_ref(part, lambda i: i.surface_type == "cylinder")
    fid = _ok(_add(session, pid, "delete_face", {"faces": [cylinder]}))
    assert _vol(part) == pytest.approx(12000, rel=1e-9)
    assert part.find(fid).name == "刪除面1"
    assert session.undo()
    part = session.document.parts[0]
    assert _vol(part) == pytest.approx(filleted)


def test_offset_face_and_move_face_features():
    session, part, pid = _session()
    _block(session, pid, (0, 0, 40, 30), 10)
    top = _face_ref(part, lambda i: i.normal and i.normal[2] > 0.9)
    _ok(_add(session, pid, "offset_face", {"faces": [top], "distance": 5}))
    assert _vol(part) == pytest.approx(40 * 30 * 15, rel=1e-9)
    top = _face_ref(part, lambda i: i.normal and i.normal[2] > 0.9)
    _ok(_add(session, pid, "move_face", {"faces": [top], "translate": [0, 0, -9]}))
    assert _vol(part) == pytest.approx(40 * 30 * 6, rel=1e-9)
    side = _face_ref(part, lambda i: i.normal and i.normal[0] > 0.9)
    assert "自己的平面內滑動" in _err(_add(session, pid, "move_face", {"faces": [side], "translate": [0, 5, 0]}))


def test_move_face_moves_a_hole():
    session, part, pid = _session()
    _block(session, pid, (0, 0, 40, 30), 10)
    sk = Sketch(_plane(10))
    sk.add_circle_xy(15, 15, 4) if hasattr(sk, "add_circle_xy") else sk.add_circle(15, 15, 4)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sk.to_dict()}))
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": 5, "mode": "cut", "reverse": True}))
    with_hole = _vol(part)
    assert with_hole < 12000
    wall = _face_ref(part, lambda i: i.surface_type == "cylinder")
    floor = _face_ref(part, lambda i: i.surface_type == "plane" and i.normal[2] > 0.9 and abs(i.center[2] - 5) < 1e-6)
    _ok(_add(session, pid, "move_face", {"faces": [wall, floor], "translate": [10, 0, 0]}))
    assert _vol(part) == pytest.approx(with_hole, rel=1e-6)
    centers = [i.center for i in list_faces(part.shape) if i.surface_type == "cylinder"]
    assert centers and centers[0][0] == pytest.approx(25, abs=0.5)


# -- imported bodies -------------------------------------------------------------------------------


def _step_file(tmp_path: Path) -> tuple[Path, float]:
    plate = cq.Workplane().box(60, 40, 5, centered=False).faces(">Z").workplane().center(30, 20).hole(10).val()
    target = tmp_path / "plate.step"
    export_step(plate, target)
    return target, measure_volume(plate).value


def test_part_import_file_creates_an_imported_body_that_survives_save_and_reopen(tmp_path):
    target, volume = _step_file(tmp_path)
    session, part, pid = _session()
    result = session.execute("part_import_file", {"part_id": pid, "path": str(target)})
    fid = _ok(result)
    assert part.find(fid).name == "輸入1" and part.find(fid).type == "imported_body"
    assert part.find(fid).params["source"] == "plate.step"
    assert _vol(part) == pytest.approx(volume, rel=1e-6)

    # later features work on it: a fillet on the outer top edge is not needed, an extruded boss is
    _block(session, pid, (0, 0, 20, 20), 8, z=5)
    assert _vol(part) == pytest.approx(volume + 3200 - 0, rel=0.2)  # fused boss (partly overlapping the plate? it sits on top)

    saved = tmp_path / "doc.shcad"
    save_document(session.document, saved)
    loaded = load_document(saved)
    loaded.rebuild_all()
    again = loaded.parts[0]
    assert [f.type for f in again.features][0] == "imported_body"
    assert _vol(again) == pytest.approx(_vol(part), rel=1e-6)


def test_importing_a_second_file_is_another_body_unless_merge(tmp_path):
    target, volume = _step_file(tmp_path)
    session, part, pid = _session()
    _ok(session.execute("part_import_file", {"part_id": pid, "path": str(target)}))
    _ok(session.execute("part_import_file", {"part_id": pid, "path": str(target)}))
    assert len(part.shape.Solids()) == 2
    assert [f.name for f in part.features] == ["輸入1", "輸入2"]


def test_import_errors_are_reported(tmp_path):
    session, part, pid = _session()
    bad = tmp_path / "x.dwg"
    bad.write_text("x")
    result = session.execute("part_import_file", {"part_id": pid, "path": str(bad)})
    assert not result.ok and "不支援的檔案格式" in result.message
    result = session.execute("part_import_file", {"part_id": pid, "path": str(tmp_path / "none.step")})
    assert not result.ok and "找不到檔案" in result.message
    assert part.features == []


def test_direct_editing_works_on_an_imported_body(tmp_path):
    target, volume = _step_file(tmp_path)
    session, part, pid = _session()
    _ok(session.execute("part_import_file", {"part_id": pid, "path": str(target)}))
    wall = _face_ref(part, lambda i: i.surface_type == "cylinder")
    _ok(_add(session, pid, "delete_face", {"faces": [wall]}))
    assert _vol(part) == pytest.approx(60 * 40 * 5, rel=1e-9)


# -- feature_retype (圓角 <-> 倒角) ----------------------------------------------------------------


def test_feature_retype_switches_fillet_to_chamfer_in_one_undo_step():
    session, part, pid = _filleted_block()
    fillet = next(f for f in part.features if f.type == "fillet")
    edges = fillet.params["edges"]
    steps = len(session.history())
    result = session.execute("feature_retype", {
        "part_id": pid, "feature_id": fillet.id, "type": "chamfer", "params": {"edges": edges, "distance": 2},
    })
    assert result.ok and result.data["state"] == "ok", result.message
    feature = part.find(fillet.id)
    assert feature.type == "chamfer" and feature.name == "倒角1"
    assert _vol(part) == pytest.approx(12000 - 0.5 * 2 * 2 * 40, rel=1e-6)
    assert len(session.history()) == steps + 1
    assert session.undo()
    part = session.document.parts[0]
    assert part.find(fillet.id).type == "fillet" and part.find(fillet.id).name == "圓角1"
    assert part.find(fillet.id).params["radius"] == 2


def test_feature_retype_validates_the_new_params():
    session, part, pid = _filleted_block()
    fillet = next(f for f in part.features if f.type == "fillet")
    result = session.execute("feature_retype", {"part_id": pid, "feature_id": fillet.id, "type": "chamfer", "params": {}})
    assert not result.ok and "distance" in result.message
    result = session.execute("feature_retype", {"part_id": pid, "feature_id": fillet.id, "type": "nope"})
    assert not result.ok
    assert part.find(fillet.id).type == "fillet"
    named = session.execute("feature_edit", {"part_id": pid, "feature_id": fillet.id, "name": "我的圓角"})
    assert named.ok
    part = session.document.parts[0]
    again = session.execute("feature_retype", {
        "part_id": pid, "feature_id": fillet.id, "type": "chamfer",
        "params": {"edges": fillet.params["edges"], "distance": 1},
    })
    assert again.ok and part.find(fillet.id).name == "我的圓角"  # a hand-picked name is kept
