"""Wave AQ in the windows (real Qt platform): the tree's over-defined marks, 結合診斷, 間隙驗證, 孔對正, SpeedPak,
面的外部參考, and the part window edited in context (side by side, synced cameras, live updates)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import find_face, make_part_file, shape_of  # noqa: E402
from shincad.assembly import nested  # noqa: E402
from shincad.assembly.fileio import save_assembly  # noqa: E402
from shincad.assembly.library import SPEEDPAK, library  # noqa: E402
from shincad.assembly.model import get_assembly, set_assembly  # noqa: E402
from shincad.core.fileio import load_document  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from wave_v_helpers import face, insert, new_session  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture(autouse=True)
def _discard_on_close(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    monkeypatch.setattr(file_ui, "_show_info", lambda *a, **k: None)


@pytest.fixture
def window(qapp):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.resize(1100, 760)
    win.show()
    pump(qapp, 5)
    yield win
    for context in list(win.topdown.contexts.values()):
        context.window.close()
    win.close()
    pump(qapp)


@pytest.fixture
def rig(window, tmp_path, qapp):
    a = make_part_file(tmp_path / "a.shcad", box=(0, 0, 40, 30), thickness=10, holes=[(10, 10, 3)], name="a")
    b = make_part_file(tmp_path / "b.shcad", box=(0, 0, 20, 20), thickness=5, holes=[(10.5, 10, 3)], name="b")
    ca = window.controller.execute("component_insert", {"path": str(a), "name": "底板"}).data["component_id"]
    cb = window.controller.execute("component_insert", {"path": str(b), "name": "蓋板", "position": [100, 0, 0]}).data["component_id"]
    pump(qapp)
    return window, ca, cb, a, b


def distance_mates(window, ca, cb, a, b):
    top = find_face(shape_of(a), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(b), "plane", normal=(0, 0, -1))
    ids = []
    for _ in range(2):
        r = window.controller.execute("mate_add", {"type": "distance", "value": 5, "refs": [face(ca, top), face(cb, under)]})
        assert r.ok, r.message
        ids.append(r.data["mate_id"])
    return ids


# -- the tree and 結合診斷 --------------------------------------------------------------------------------------


def test_the_tree_marks_over_defined_components_and_repeated_mates(rig, qapp):
    window, ca, cb, a, b = rig
    m1, m2 = distance_mates(window, ca, cb, a, b)
    pump(qapp)
    labels = window.tree.labels()
    assert any(text.strip().startswith("(+) 蓋板") for text in labels), labels
    assert not any(text.strip().startswith("(+) 底板") for text in labels)
    mate_items = [i for i in window.tree._all_items() if i.data(0, 256 + 1) in (m1, m2)]
    assert len(mate_items) == 2 and all("重複" in i.toolTip(0) for i in mate_items)


def test_matexpert_lists_the_conflict_points_it_out_and_suppresses_the_suggestion(rig, qapp):
    window, ca, cb, a, b = rig
    m1, m2 = distance_mates(window, ca, cb, a, b)
    assembly = get_assembly(window.controller.document)
    assembly.mate(m2).value = 9
    set_assembly(window.controller.document, assembly)
    window.controller.document.rebuild_all()
    window.controller.document.notify()
    pump(qapp)
    dialog = window.aq.show_matexpert()
    pump(qapp)
    assert dialog.issue_list.count() == 1 and "衝突" in dialog.issue_list.item(0).text()
    text = dialog.detail.toPlainText()
    assert "5 mm" in text and "9 mm" in text and "建議" in text
    assert window.display.highlighted == {ca, cb}  # the components the conflict ties are tinted red
    assert dialog.suppress_button.isEnabled()
    assert dialog.suppress_suggested()
    pump(qapp)
    assert dialog.issue_list.count() == 0 or "重複" not in dialog.summary.text()
    assert get_assembly(window.controller.document).mate(m2).suppressed
    assert window.controller.status.solved
    dialog.close()


# -- 間隙驗證 and 孔對正 -----------------------------------------------------------------------------------------


def test_the_clearance_dialog_checks_and_marks_the_closest_points(rig, qapp):
    window, ca, cb, a, b = rig
    window.selection.set([Pick("component", key=ca), Pick("component", key=cb)])
    dialog = window.aq.show_clearance()
    pump(qapp)
    assert set(dialog.chosen()) == {ca, cb}
    dialog.minimum.setValue(80.0)
    data = dialog.run_clearance()
    pump(qapp)
    assert data is not None and not data["passed"]
    assert dialog.clearance_table.rowCount() == 1 and dialog.clearance_table.item(0, 3).text() == "間隙過小"
    assert dialog.clearance_table.item(0, 2).text() == "60.000"  # the plate ends at x=40, the cover starts at x=100
    assert "不合格" in dialog.clearance_label.text()
    assert window.display.mark_count == 1 and window.display.highlighted == {ca, cb}
    dialog.minimum.setValue(10.0)
    assert dialog.run_clearance()["passed"] and "全部通過" in dialog.clearance_label.text()
    dialog.close()
    assert window.display.mark_count == 0


def test_the_hole_alignment_tab_lists_the_offset_holes(rig, qapp):
    window, ca, cb, a, b = rig
    assert window.controller.execute("component_move", {"component_id": cb, "position": [0, 0, 10]}).ok  # the cover sits on the plate
    pump(qapp)
    dialog = window.aq.show_clearance(tab=1)
    data = dialog.run_holes()
    pump(qapp)
    assert data is not None and data["count"] == 1
    assert dialog.hole_table.rowCount() == 1 and dialog.hole_table.item(0, 4).text() == "0.500"
    assert dialog.hole_table.item(0, 5).text() == "未對正" and "沒有對正" in dialog.hole_label.text()
    assert window.display.mark_count == 1
    dialog.close()


# -- SpeedPak ------------------------------------------------------------------------------------------------------


@pytest.fixture
def stack_window(window, tmp_path, qapp):
    low = make_part_file(tmp_path / "low.shcad", box=(0, 0, 40, 30), thickness=10, name="low")
    high = make_part_file(tmp_path / "high.shcad", box=(0, 0, 40, 30), thickness=10, name="high")
    document, session = new_session()
    insert(session, low)
    insert(session, high, position=[0, 0, 10])
    sub = tmp_path / "stack.shasm"
    save_assembly(document, sub)
    cs = window.controller.execute("component_insert", {"path": str(sub), "name": "疊板"}).data["component_id"]
    pump(qapp)
    return window, cs, sub


def test_speedpak_from_the_tree_menu_shows_only_the_kept_faces(stack_window, qapp):
    window, cs, sub = stack_window
    texts = [a.text() for a in window.tree.build_menu("component", cs).actions()]
    assert "建立 SpeedPak（簡化外表面）" in texts and "使用 SpeedPak" in texts
    assert window.aq.on_speedpak("build", cs)
    pump(qapp)
    assert get_assembly(window.controller.document).component(cs).config == SPEEDPAK
    drawn = window.display._items[cs][0]
    assert len(drawn.Faces()) == 10 and not drawn.Solids()
    assert any("<SpeedPak>" in text for text in window.tree.labels())
    texts = [a.text() for a in window.tree.build_menu("component", cs).actions()]
    assert "改用完整模型" in texts and "使用 SpeedPak" not in texts
    assert window.aq.on_speedpak("full", cs)
    pump(qapp)
    assert len(window.display._items[cs][0].Faces()) == 12


# -- 面的外部參考 --------------------------------------------------------------------------------------------------


def test_the_face_reference_dialog_makes_a_sketch_on_the_other_components_face(rig, qapp):
    window, ca, cb, a, b = rig
    top_b = find_face(shape_of(b), "plane", normal=(0, 0, 1))
    window.selection.set([Pick("face", top_b, cb)])
    dialog = window.aq.show_face_reference()
    pump(qapp)
    assert dialog.source == (cb, top_b) and dialog.owner.count() == 1 and dialog.owner.currentData() == ca
    data = dialog.create()
    assert data is not None and data["type"] == "sketch"
    part = load_document(a).parts[0]
    feature = next(f for f in part.features if f.id == data["feature_id"])
    assert feature.params["face_ref"]["component"] == cb
    # as a plane offset from the face, through the dialog's button
    dialog.plane_radio.setChecked(True)
    dialog.offset.setValue(4.0)
    plane = dialog.create()
    assert plane is not None and plane["type"] == "ref_plane"
    listing = window.topdown.show_external_references()
    pump(qapp)
    assert listing.table.rowCount() == 2 and {listing.table.item(i, 3).text() for i in range(2)} == {"面（草圖平面）", "面（基準面）"}
    listing.close()
    dialog.close()


# -- in context --------------------------------------------------------------------------------------------------------


def test_the_part_window_sits_beside_the_assembly_and_the_others_turn_translucent(rig, qapp):
    window, ca, cb, a, b = rig
    context = window.topdown.edit_in_context(ca)
    pump(qapp, 6)
    part_window = context.window
    left, right = window.frameGeometry(), part_window.frameGeometry()
    assert left.right() <= right.left() + 2 and abs(left.top() - right.top()) < 40  # side by side on one screen
    # the other components are translucent in the assembly, the edited one is solid
    assert window.display._items[cb][1].GetProperty().GetOpacity() < 0.5
    assert window.display._items[ca][1].GetProperty().GetOpacity() == pytest.approx(1.0)
    # its features are listed under the component in the FeatureManager
    labels = window.tree.labels()
    assert any("底板" in text and "編輯中" in text for text in labels)
    part = part_window.controller.part
    for feature in part.features:
        assert any(feature.name == text.strip() for text in labels), feature.name
    context.return_to_assembly()
    pump(qapp, 6)
    assert window.display._items[cb][1].GetProperty().GetOpacity() == pytest.approx(1.0)
    assert not any("編輯中" in text for text in window.tree.labels())


def test_the_two_cameras_follow_each_other(rig, qapp):
    window, ca, cb, a, b = rig
    assert window.controller.execute("component_move", {"component_id": cb, "position": [50, 20, 0], "rotation": [0, 0, 30]}).ok
    context = window.topdown.edit_in_context(cb)
    pump(qapp, 6)
    asm_cam, part_cam = context._assembly_camera(), context._part_camera()
    to_part = context._to_part()
    # the part looks at the same thing as the assembly: the assembly's focal point seen from the part
    focal = to_part[:3, :3] @ np.array(asm_cam.GetFocalPoint()) + to_part[:3, 3]
    assert np.allclose(part_cam.GetFocalPoint(), focal, atol=1e-6)
    # turn the part's view: the assembly follows (the opposite transform)
    part_cam.SetPosition(*(np.array(part_cam.GetFocalPoint()) + np.array([0.0, 0.0, 300.0])))
    part_cam.SetViewUp(0, 1, 0)
    assert context.sync_cameras() == "part"
    world_dir = np.array(asm_cam.GetDirectionOfProjection())
    local_dir = np.array(part_cam.GetDirectionOfProjection())
    pose = nested.world_pose(window.controller.assembly, cb)
    assert np.allclose(world_dir, pose[:3, :3] @ local_dir, atol=1e-6)
    # and the other way round
    asm_cam.Azimuth(40)
    assert context.sync_cameras() == "assembly"
    assert np.allclose(np.array(asm_cam.GetDirectionOfProjection()), pose[:3, :3] @ np.array(part_cam.GetDirectionOfProjection()), atol=1e-6)
    context.sync_check.setChecked(False)
    asm_cam.Azimuth(40)
    assert context.sync_cameras() is None
    context.return_to_assembly()


def test_the_assembly_follows_every_rebuild_of_the_part_before_it_is_saved(rig, qapp):
    window, ca, cb, a, b = rig
    context = window.topdown.edit_in_context(ca)
    pump(qapp, 6)
    part_window = context.window
    part = part_window.controller.part
    extrude = next(f for f in part.features if f.type == "extrude")
    assert window.display._items[ca][0].BoundingBox().zmax == pytest.approx(10.0, abs=0.01)
    assert part_window.controller.execute("feature_edit", {"part_id": part.id, "feature_id": extrude.id, "params": {"depth": 25}}).ok
    assert context.live_update()  # the timer would do this after LIVE_DELAY_MS
    pump(qapp, 4)
    assert window.display._items[ca][0].BoundingBox().zmax == pytest.approx(25.0, abs=0.01)  # the assembly shows it, nothing saved
    assert load_document(a).parts[0].shape.BoundingBox().zmax == pytest.approx(10.0, abs=0.01)
    assert library.is_live(a)
    # closing without saving brings the assembly back to the file
    part_window.close()
    pump(qapp, 6)
    assert not library.is_live(a)
    assert window.display._items[ca][0].BoundingBox().zmax == pytest.approx(10.0, abs=0.01)
    assert window.topdown.contexts == {}


def test_a_face_reference_goes_into_the_part_window_that_is_open(rig, qapp):
    window, ca, cb, a, b = rig
    context = window.topdown.edit_in_context(ca)
    pump(qapp, 6)
    part_window = context.window
    top_b = find_face(shape_of(b), "plane", normal=(0, 0, 1))
    data = window.aq.add_face_reference(ca, cb, top_b, "sketch")
    pump(qapp, 6)
    assert data is not None
    part = part_window.controller.part
    feature = next(f for f in part.features if f.id == data["feature_id"])
    assert feature.params["face_ref"]["component"] == cb and part.statuses[feature.id].state == "ok"
    assert part_window.controller.is_dirty  # in the open window, not yet saved
    assert not any(f.id == data["feature_id"] for f in load_document(a).parts[0].features)  # the file is untouched
    # the assembly's FeatureManager lists it under the component being edited
    assert any(text.strip() == "面上的草圖" for text in window.tree.labels())
    # moving the block moves the plane: the part window follows by itself
    before = feature.params["face_ref"]["frame"]["origin"]
    assert window.controller.execute("component_move", {"component_id": cb, "position": [130, 10, 0]}).ok
    pump(qapp, 6)
    feature = next(f for f in part.features if f.id == data["feature_id"])
    after = feature.params["face_ref"]["frame"]["origin"]
    assert after[0] - before[0] == pytest.approx(30.0) and after[1] - before[1] == pytest.approx(10.0)
    context.return_to_assembly()
    pump(qapp, 4)
    assert any(f.id == data["feature_id"] for f in load_document(a).parts[0].features)
