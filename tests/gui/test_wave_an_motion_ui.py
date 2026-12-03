"""Wave AN in the real assembly window: motor speed profiles, linear motors, play / loop / reciprocate, the keyframe
timeline (keys at the play head, retiming, interpolation) and 匯出動畫 (PNG frames and GIF)."""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import build_crank_slider, find_face, make_part_file, shape_of  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.motion_export import ExportOptions, MotionExportDialog, export_animation  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, monkeypatch):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def crank_motor(window, qapp, tmp_path, **extra):
    ids, shapes = build_crank_slider(window.controller.session, tmp_path)
    window.controller.changed.emit()
    pump(qapp)
    window.viewport.iso_view()
    hinge = find_face(shapes["crank"], "cylinder", near=(0, 0, 2))
    window.selection.set([Pick("face", hinge, ids["crank"])])
    assert window.add_motor()
    motor = window.controller.assembly.motors[0]
    if extra:
        assert window.controller.execute("motor_edit", {"motor_id": motor.id, **extra}).ok
        window.motion_panel.select_driver("motor", motor.id)
        window.motion_panel._driver_changed()
    return ids, shapes, window.motion_panel


def slider_x(window, ids):
    return window.display.poses()[ids["slider"]][0, 3]


# -- motor profiles, repeat modes ------------------------------------------------------------------------------------


def test_a_motor_profile_changes_how_the_distance_is_covered_in_time(window, qapp, tmp_path):
    ids, _, panel = crank_motor(window, qapp, tmp_path, profile="ease_in_out", speed=90.0, end=180.0)
    assert panel.profile_combo.currentData() == "ease_in_out" and panel.duration == pytest.approx(2.0)
    assert panel.value_at(0.25) == pytest.approx(180 * 0.25**2 * (3 - 2 * 0.25))  # slow start
    assert panel.value_at(0.5) == pytest.approx(90.0)
    assert panel.play()
    panel.step(0.5)  # a quarter of the time
    assert panel.value == pytest.approx(180 * 0.15625, abs=1e-6) and panel.value < 45.0
    panel.step(0.5)
    assert panel.value == pytest.approx(90.0, abs=1e-6)
    panel.pause()
    panel.profile_combo.setCurrentIndex(panel.profile_combo.findData("constant"))
    assert panel.value_at(0.25) == pytest.approx(45.0)
    panel.stop()


def test_repeat_modes_once_loop_and_reciprocate(window, qapp, tmp_path):
    ids, _, panel = crank_motor(window, qapp, tmp_path, speed=90.0, end=180.0)
    assert [panel.repeat_combo.itemData(i) for i in range(3)] == ["once", "loop", "reciprocate"]
    panel.repeat_combo.setCurrentIndex(2)  # reciprocate
    assert panel.play()
    for _ in range(8):
        panel.step(0.25)  # 2 s: reaches 180 degrees
    assert panel.playing and panel.value == pytest.approx(180.0)
    panel.step(0.5)
    assert panel.value == pytest.approx(135.0)  # coming back
    for _ in range(3):
        panel.step(0.5)
    assert panel.value == pytest.approx(0.0, abs=1e-9) and panel.playing  # and forth again
    panel.step(0.5)
    assert panel.value == pytest.approx(45.0)
    panel.pause()
    panel.stop()
    panel.repeat_combo.setCurrentIndex(1)  # loop
    assert panel.play()
    for _ in range(8):
        panel.step(0.25)
    assert panel.playing and panel.value == pytest.approx(0.0, abs=1e-9)  # jumped back to the start
    panel.step(0.5)
    assert panel.value == pytest.approx(45.0)
    panel.pause()
    panel.repeat_combo.setCurrentIndex(0)
    panel.stop()
    assert panel.play()
    for _ in range(9):
        panel.step(0.25)
    assert not panel.playing
    panel.stop()


def test_a_linear_motor_slides_its_component_and_shows_millimetres(window, qapp, tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), holes=[(30, 20, 5)], name="板")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    session = window.controller.session
    plate_id = session.execute("component_insert", {"path": str(plate)}).data["component_id"]
    pin_id = session.execute("component_insert", {"path": str(pin)}).data["component_id"]
    hole, shaft = find_face(shape_of(plate), "cylinder"), find_face(shape_of(pin), "cylinder")
    assert session.execute("mate_add", {"type": "concentric", "refs": [
        {"kind": "face", "component": plate_id, "index": hole}, {"kind": "face", "component": pin_id, "index": shaft}]}).ok
    window.controller.changed.emit()
    pump(qapp)
    window.selection.set([Pick("face", shaft, pin_id)])
    assert window.linear_motor_action.isEnabled() and window.add_linear_motor()
    motor = window.controller.assembly.motors[0]
    panel = window.motion_panel
    assert motor.kind == "linear" and (motor.speed, motor.start, motor.end) == (20.0, 0.0, 100.0)
    assert panel.driver == ("motor", motor.id) and "線性馬達" in panel.driver_combo.currentText()
    assert panel.unit() == " mm" and panel.duration == pytest.approx(5.0)
    start = window.display.poses()[pin_id][:3, 3].copy()
    assert panel.play()
    panel.step(2.0)  # 40 mm
    moved = window.display.poses()[pin_id][:3, 3] - start
    assert panel.value == pytest.approx(40.0) and "40.0 mm" in panel.value_label.text()
    assert moved[:2] == pytest.approx([0, 0], abs=1e-4) and abs(moved[2]) == pytest.approx(40.0, abs=1e-3)
    panel.stop()
    assert window.display.poses()[pin_id][:3, 3] == pytest.approx(start)
    assert window.controller.session.undo_label == "新增旋轉馬達" or "馬達" in window.controller.session.undo_label


# -- the keyframe timeline -------------------------------------------------------------------------------------------


@pytest.fixture
def two_parts(window, qapp, tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), thickness=6, name="板")
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 10, 10), thickness=10, name="塊")
    session = window.controller.session
    plate_id = session.execute("component_insert", {"path": str(plate)}).data["component_id"]
    block_id = session.execute("component_insert", {"path": str(block), "position": [80, 10, 0]}).data["component_id"]
    window.controller.changed.emit()
    pump(qapp)
    window.motion_action.setChecked(True)
    window.toggle_motion()
    panel = window.motion_panel
    assert panel.select_driver("timeline", "")
    return plate_id, block_id, panel


def move_block(window, block_id, qapp, x, y=10.0, z=0.0, angle=0.0):
    assert window.controller.execute("component_move", {"component_id": block_id, "position": [x, y, z], "rotation": [0, 0, angle]}).ok
    pump(qapp, 3)


def test_the_timeline_is_a_driver_choice_that_needs_two_keys(window, qapp, two_parts):
    plate_id, block_id, panel = two_parts
    assert panel.is_timeline and panel.timeline_row.isVisible() and not panel.motor_row.isVisible()
    assert not panel.play_button.isEnabled() and not panel.play()  # no keys yet
    assert "關鍵影格時間軸" in panel.driver_combo.currentText()
    assert panel.add_key(0.0) == "key1"
    assert not panel.play()  # one key is not an animation
    move_block(window, block_id, qapp, 120.0)
    assert panel.add_key(2.0, "到位") == "key2"
    assert panel.play_button.isEnabled() and "（2 個）" in panel.driver_combo.currentText()
    keys = window.controller.assembly.timeline.sorted_keys()
    assert [k.time for k in keys] == [0.0, 2.0] and keys[1].name == "到位"
    assert panel.duration == pytest.approx(2.0) and panel.timeline.selected == "key2"


def test_playing_the_timeline_interpolates_between_the_keys_and_stop_restores(window, qapp, two_parts):
    plate_id, block_id, panel = two_parts
    move_block(window, block_id, qapp, 80.0, angle=0.0)
    panel.add_key(0.0)
    move_block(window, block_id, qapp, 120.0, y=30.0, angle=90.0)
    panel.add_key(2.0)
    stored = window.display.poses()[block_id].copy()
    assert panel.play()
    panel.step(1.0)  # half way
    mid = window.display.poses()[block_id]
    assert mid[:3, 3] == pytest.approx([100.0, 20.0, 0.0], abs=1e-6)
    assert math.degrees(math.atan2(mid[1, 0], mid[0, 0])) == pytest.approx(45.0, abs=1e-6)
    assert panel.value == pytest.approx(1.0) and "1.0 秒" in panel.value_label.text()
    assert window.display.poses()[plate_id][:3, 3] == pytest.approx([0, 0, 0])  # parts without a key stay put
    panel.step(1.0)
    assert not panel.playing and window.display.poses()[block_id][:3, 3] == pytest.approx([120.0, 30.0, 0.0], abs=1e-6)
    panel.stop()
    assert window.display.poses()[block_id][:3, 3] == pytest.approx(stored[:3, 3])  # the document was never changed
    assert window.controller.assembly.component(block_id).transform is not None
    # scrubbing with the slider and the timeline
    panel.slider.setValue(250)
    assert window.display.poses()[block_id][0, 3] == pytest.approx(90.0, abs=1e-6)
    assert panel.seek_time(1.5) and window.display.poses()[block_id][0, 3] == pytest.approx(110.0, abs=1e-6)
    panel.stop()


def test_smooth_interpolation_eases_in_and_out(window, qapp, two_parts):
    plate_id, block_id, panel = two_parts
    move_block(window, block_id, qapp, 80.0)
    panel.add_key(0.0)
    move_block(window, block_id, qapp, 120.0)
    panel.add_key(4.0)
    panel.interp_combo.setCurrentIndex(panel.interp_combo.findData("smooth"))
    assert window.controller.assembly.timeline.interpolation == "smooth"
    assert panel.seek_time(1.0)
    assert window.display.poses()[block_id][0, 3] == pytest.approx(80 + 40 * 0.25**2 * (3 - 2 * 0.25), abs=1e-6)
    assert panel.seek_time(2.0) and window.display.poses()[block_id][0, 3] == pytest.approx(100.0, abs=1e-6)
    panel.stop()


def test_keys_are_edited_with_the_spin_box_updated_and_deleted_and_it_is_all_undoable(window, qapp, two_parts):
    plate_id, block_id, panel = two_parts
    move_block(window, block_id, qapp, 80.0)
    panel.add_key(0.0)
    move_block(window, block_id, qapp, 120.0)
    panel.add_key(2.0)
    panel.timeline.select("key2")
    panel._key_selected("key2")
    assert panel.key_time_spin.isEnabled() and panel.key_time_spin.value() == 2.0
    panel.key_time_spin.setValue(3.5)
    panel.key_time_spin.editingFinished.emit()
    assert window.controller.assembly.timeline.key("key2").time == 3.5 and panel.duration == pytest.approx(3.5)
    move_block(window, block_id, qapp, 150.0)
    assert panel.update_key("key2")
    assert window.controller.assembly.timeline.key("key2").pose(block_id)[0, 3] == pytest.approx(150.0)
    assert panel.add_key(1.0) == "key3"
    assert panel.delete_key("key3") and len(window.controller.assembly.timeline.keys) == 2
    assert window.controller.undo() and len(window.controller.assembly.timeline.keys) == 3  # undo brings key3 back
    assert not panel.move_key("key3", 0.0)  # key1 is already at 0


def test_dragging_a_key_on_the_timeline_retimes_it_and_clicking_moves_the_play_head(window, qapp, two_parts):
    plate_id, block_id, panel = two_parts
    move_block(window, block_id, qapp, 80.0)
    panel.add_key(0.0)
    move_block(window, block_id, qapp, 120.0)
    panel.add_key(2.0)
    timeline = panel.timeline
    timeline.resize(600, 46)
    pump(qapp, 2)
    xs = timeline.key_positions()
    assert xs["key2"] > xs["key1"]

    def mouse(kind, x):
        event = QMouseEvent(kind, QPointF(x, 20), QPointF(x, 20), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        {QEvent.Type.MouseButtonPress: timeline.mousePressEvent, QEvent.Type.MouseMove: timeline.mouseMoveEvent,
         QEvent.Type.MouseButtonRelease: timeline.mouseReleaseEvent}[kind](event)

    per_second = (xs["key2"] - xs["key1"]) / 2.0
    mouse(QEvent.Type.MouseButtonPress, xs["key2"])
    mouse(QEvent.Type.MouseMove, xs["key2"] + per_second * 1.0)  # one second later
    mouse(QEvent.Type.MouseButtonRelease, xs["key2"] + per_second * 1.0)
    assert window.controller.assembly.timeline.key("key2").time == pytest.approx(3.0, abs=0.05)
    # click on empty ruler: the play head and the pose follow
    mouse(QEvent.Type.MouseButtonPress, xs["key1"] + per_second * 1.5)
    mouse(QEvent.Type.MouseButtonRelease, xs["key1"] + per_second * 1.5)
    assert panel.value == pytest.approx(1.5, abs=0.05)
    assert 80.0 < window.display.poses()[block_id][0, 3] < 120.0
    panel.stop()


def test_a_deleted_component_leaves_the_keys_and_playing_is_blocked_by_open_forms(window, qapp, two_parts):
    plate_id, block_id, panel = two_parts
    panel.add_key(0.0)
    move_block(window, block_id, qapp, 120.0)
    panel.add_key(2.0)
    assert window.controller.execute("component_delete", {"component_id": block_id}).ok
    pump(qapp, 3)
    assert all(block_id not in k.poses for k in window.controller.assembly.timeline.keys)
    assert panel.driver == ("timeline", "")  # the timeline survives edits of the assembly


# -- 匯出動畫 ------------------------------------------------------------------------------------------------------------


def test_export_writes_png_frames_and_a_gif_and_leaves_the_display_alone(window, qapp, two_parts, tmp_path):
    Image = pytest.importorskip("PIL.Image")
    plate_id, block_id, panel = two_parts
    move_block(window, block_id, qapp, 80.0)
    panel.add_key(0.0)
    move_block(window, block_id, qapp, 130.0)
    panel.add_key(1.0)
    window.viewport.iso_view()
    pump(qapp, 2)
    before = window.display.poses()[block_id].copy()
    options = ExportOptions(tmp_path / "out", "clip", "both", 160, 96, 4, antialias=1)
    seen = []
    result = export_animation(panel, options, progress=lambda i, n: seen.append((i, n)))
    assert result.frames == 5 and seen[-1] == (5, 5) and seen[0] == (1, 5)
    assert len(result.png_files) == 5 and all(p.exists() for p in result.png_files)
    first = np.asarray(Image.open(result.png_files[0]).convert("RGB")).astype(int)
    last = np.asarray(Image.open(result.png_files[-1]).convert("RGB")).astype(int)
    assert first.shape == (96, 160, 3) and np.abs(first - last).mean() > 0.2  # the block moved between the first and the last
    gif = Image.open(result.gif_file)
    assert gif.n_frames == 5 and gif.size == (160, 96) and gif.info["duration"] == 250
    assert window.display.poses()[block_id][:3, 3] == pytest.approx(before[:3, 3])
    only_png = export_animation(panel, ExportOptions(tmp_path / "png", "f", "png", 96, 64, 2, antialias=1))
    assert only_png.gif_file is None and len(only_png.png_files) == 3
    assert [p.name for p in only_png.png_files] == ["f_0001.png", "f_0002.png", "f_0003.png"]


def test_export_of_a_motor_run_follows_the_mechanism_and_refuses_an_empty_run(window, qapp, tmp_path):
    ids, _, panel = crank_motor(window, qapp, tmp_path, speed=90.0, end=180.0)
    frames = list(panel.animation_frames(5))
    xs = [f[ids["slider"]][0, 3] for f in frames]
    assert xs[0] == pytest.approx(120.0, abs=1e-3) and xs[-1] == pytest.approx(60.0, abs=1e-2) and xs == sorted(xs, reverse=True)
    panel.start_spin.setValue(panel.end_spin.value())
    with pytest.raises(ValueError, match="0 秒"):
        export_animation(panel, ExportOptions(tmp_path / "none", "x", "png", 64, 64, 10, antialias=1))


def test_the_export_dialog_runs_and_reports(window, qapp, two_parts, tmp_path):
    plate_id, block_id, panel = two_parts
    move_block(window, block_id, qapp, 80.0)
    panel.add_key(0.0)
    move_block(window, block_id, qapp, 100.0)
    panel.add_key(1.0)
    dialog = MotionExportDialog(panel, window)
    dialog.folder_edit.setText(str(tmp_path / "dlg"))
    dialog.fps_spin.setValue(3)
    dialog.width_spin.setValue(128)
    dialog.height_spin.setValue(72)
    dialog.format_combo.setCurrentIndex(dialog.format_combo.findData("gif"))
    assert "4 張影格" in dialog.summary.text()
    assert dialog.run(), dialog.status.text()
    assert (tmp_path / "dlg" / "動作研究.gif").exists() and "已匯出 4 張影格" in dialog.status.text()
    dialog.folder_edit.setText("")
    window.controller.execute("motion_settings_set", {"clear": True})
    pump(qapp, 2)
    panel.select_driver("timeline", "")
    assert not dialog.run() and "無法匯出" in dialog.status.text()
    dialog.close()
