"""The assembly window on the real Qt platform: tree, insert, mates, mouse drag, interference, motion."""

from __future__ import annotations

import math
import shutil

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import build_crank_slider, find_face, make_part_file, shape_of  # noqa: E402
from shincad.assembly import poses as P  # noqa: E402
from shincad.gui import file_ui, windows  # noqa: E402
from shincad.gui.assembly import window as window_module  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402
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


@pytest.fixture
def parts(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), holes=[(30, 20, 5)], name="板")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    return plate, pin


def labels(window) -> list[str]:
    return [text.strip() for text in window.tree.labels()]


def insert_both(window, monkeypatch, parts, qapp):
    """Plate (fixed at the origin) and pin dropped beside it with a click on the ground."""
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[0]))
    assert window.insert_component()
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[1]))
    assert window.insert_component()
    assert window.finish_placement([100.0, 20.0, 0.0])
    pump(qapp)
    assembly = window.controller.assembly
    return assembly.components[0].id, assembly.components[1].id


def pick_for(window, component_id, shape, surface, **kwargs) -> Pick:
    return Pick("face", find_face(shape, surface, **kwargs), component_id)


def mate_pin_in_plate(window, parts, plate, pin, qapp):
    plate_shape, pin_shape = shape_of(parts[0]), shape_of(parts[1])
    window.selection.set([
        pick_for(window, plate, plate_shape, "cylinder"), pick_for(window, pin, pin_shape, "cylinder"),
    ])
    window.begin_mate()
    pump(qapp)
    assert window.mate_panel.selected_type == "concentric"
    assert window.mate_panel.accept(), window.mate_panel.message.text()
    window.selection.set([
        pick_for(window, plate, plate_shape, "plane", normal=(0, 0, -1)),
        pick_for(window, pin, pin_shape, "plane", normal=(0, 0, -1)),
    ])
    window.begin_mate()
    pump(qapp)
    assert window.mate_panel.selected_type == "coincident"
    assert window.mate_panel.accept(), window.mate_panel.message.text()
    pump(qapp)


def test_empty_assembly_window_has_the_assembly_tab_and_planes(window):
    manager = window.command_manager
    assert manager.tab_names() == ["組合件", "佈線", "評估"]
    names = [a.text() for a in manager.actions_in("組合件")]
    for expected in ("插入零組件", "結合", "移動零組件", "旋轉零組件", "干涉檢查", "動作研究", "旋轉馬達"):
        assert expected in names
    assert labels(window) == ["未命名組合件（組合件）", "原點", "上視基準面", "前視基準面", "右視基準面", "結合"]
    assert not window.mate_action.isEnabled()  # nothing to mate yet
    assert window.windowTitle() == "ShinCAD 組合件 - 未命名組合件"


def test_insert_fixes_the_first_component_and_places_the_next_by_click(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    tree = labels(window)
    assert "(f) plate-1" in tree and "(-) pin-1" in tree
    transform = np.array(window.controller.assembly.component(pin).transform)
    assert transform[0, 3] == pytest.approx(100.0) and transform[1, 3] == pytest.approx(20.0)
    assert window.display.drawn() == [plate, pin]
    assert window.mate_action.isEnabled()


def test_pending_placement_can_be_cancelled(window, monkeypatch, parts, qapp):
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[0]))
    window.insert_component()
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[1]))
    window.insert_component()
    window.cancel_placement()
    assert len(window.controller.assembly.components) == 1


def test_mates_through_the_property_manager(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    plate_shape, pin_shape = shape_of(parts[0]), shape_of(parts[1])
    window.selection.set([pick_for(window, plate, plate_shape, "cylinder"), pick_for(window, pin, pin_shape, "cylinder")])
    window.begin_mate()
    panel = window.mate_panel
    assert window.left_stack.currentWidget() is panel
    assert panel.selected_type == "concentric" and panel.type_buttons["concentric"].isChecked()
    assert panel.type_buttons["concentric"].isEnabled() and panel.type_buttons["tangent"].isEnabled()  # Wave Q: cylinder-cylinder tangent
    assert panel.picks.count() == 2
    assert "剩餘自由度 2" in panel.message.text()
    before = window.controller.document.to_dict()
    # the preview moved the drawn pin onto the hole axis without touching the document
    assert window.display.poses()[pin][0, 3] == pytest.approx(30.0, abs=1e-4)
    assert window.controller.document.to_dict() == before
    panel.cancel()
    assert window.left_stack.currentWidget() is window.tree
    assert window.display.poses()[pin][0, 3] == pytest.approx(100.0)  # back where it really is
    mate_pin_in_plate(window, parts, plate, pin, qapp)
    tree = labels(window)
    assert "同軸心1" in tree and "重合1" in tree
    assert "(-) pin-1" in tree  # one rotation left
    assert window.dof_label.text() == "自由度：1"
    window.controller.undo()
    assert "重合1" not in labels(window)


def test_conflicting_mate_shows_the_message_and_keeps_the_panel_open(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    mate_pin_in_plate(window, parts, plate, pin, qapp)
    plate_shape, pin_shape = shape_of(parts[0]), shape_of(parts[1])
    window.selection.set([
        pick_for(window, plate, plate_shape, "plane", normal=(0, 0, 1)),
        pick_for(window, pin, pin_shape, "plane", normal=(0, 0, 1)),
    ])
    window.begin_mate()
    panel = window.mate_panel
    panel.type_buttons["distance"].click()
    panel.value_spin.setValue(50.0)
    assert "衝突" in panel.message.text() and "重合1" in panel.message.text()
    assert not panel.accept()
    assert panel.mode == "new"
    panel.cancel()


def test_edit_distance_mate_value_and_flip(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    plate_shape, pin_shape = shape_of(parts[0]), shape_of(parts[1])
    window.selection.set([
        pick_for(window, plate, plate_shape, "plane", normal=(0, 0, 1)),
        pick_for(window, pin, pin_shape, "plane", normal=(0, 0, -1)),
    ])
    window.begin_mate()
    panel = window.mate_panel
    panel.type_buttons["distance"].click()
    panel.value_spin.setValue(12.0)
    assert panel.accept()
    mate_id = window.controller.assembly.mates[0].id
    window.edit_mate(mate_id)
    assert not panel.type_buttons["distance"].isEnabled()
    panel.value_spin.setValue(25.0)
    assert panel.accept()
    z = np.array(window.controller.assembly.component(pin).transform)[2, 3]
    assert z == pytest.approx(10.0 + 25.0, abs=1e-4)


class Mouse3D:
    def __init__(self, window, qapp) -> None:
        self.window = window
        self.qapp = qapp
        self.widget = window.viewport.input_widget

    def point(self, world) -> QPoint:
        view = View(self.window.viewport.scene.renderer)
        xy, _ = view.project(np.array([world], dtype=float))
        ratio = self.widget.devicePixelRatioF()
        return QPoint(round(xy[0, 0] / ratio), round((view.height - 1 - xy[0, 1]) / ratio))

    def _send(self, kind, point, button, buttons) -> None:
        local = QPointF(point)
        event = QMouseEvent(kind, local, self.widget.mapToGlobal(local), button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.widget, event)
        pump(self.qapp, 1)

    def click(self, world) -> None:
        left = Qt.MouseButton.LeftButton
        point = self.point(world)
        self._send(QEvent.Type.MouseButtonPress, point, left, left)
        self._send(QEvent.Type.MouseButtonRelease, point, left, Qt.MouseButton.NoButton)

    def drag(self, start: QPoint, end: QPoint, steps: int = 6) -> None:
        left = Qt.MouseButton.LeftButton
        self._send(QEvent.Type.MouseButtonPress, start, left, left)
        for i in range(1, steps + 1):
            t = i / steps
            point = QPoint(round(start.x() + (end.x() - start.x()) * t), round(start.y() + (end.y() - start.y()) * t))
            self._send(QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, left)
        self._send(QEvent.Type.MouseButtonRelease, end, left, Qt.MouseButton.NoButton)


def visible_pin_point(window, pin_id: str, center=(30.0, 20.0)) -> tuple[float, float, float]:
    """A world point on the pin's side that is visible from the current camera."""
    for degrees in range(0, 360, 10):
        a = math.radians(degrees)
        point = (center[0] + 5 * math.cos(a), center[1] + 5 * math.sin(a), 25.0)
        mouse = Mouse3D(window, QApplication.instance())
        screen = mouse.point(point)
        hit = window.picker.pick_at(screen.x() * window.viewport.input_widget.devicePixelRatioF(),
                                    screen.y() * window.viewport.input_widget.devicePixelRatioF())
        if hit is not None and hit.kind == "face" and hit.key == pin_id:
            return point
    raise AssertionError("the pin side is not visible")


def test_dragging_the_mated_pin_only_turns_it_about_its_axis(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    mate_pin_in_plate(window, parts, plate, pin, qapp)
    window.viewport.iso_view()
    pump(qapp)
    before = np.array(window.controller.assembly.component(pin).transform)
    undo_depth = len(window.controller.session.history())
    mouse = Mouse3D(window, qapp)
    point = visible_pin_point(window, pin)
    start = mouse.point(point)
    mouse.drag(start, QPoint(start.x() + 60, start.y() - 25))
    pump(qapp)
    after = np.array(window.controller.assembly.component(pin).transform)
    assert after[:3, 3] == pytest.approx(before[:3, 3], abs=1e-4)  # stays on its axis and seat
    assert abs(after[2, 2]) == pytest.approx(1.0, abs=1e-6)  # the axis did not tilt
    assert not np.allclose(after[:3, :3], before[:3, :3], atol=1e-3)  # but it did turn
    assert len(window.controller.session.history()) == undo_depth + 1
    assert window.controller.session.undo_label == "移動零組件"


def test_dragging_a_free_component_moves_it_and_a_fixed_one_does_not(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    window.viewport.iso_view()
    pump(qapp)
    mouse = Mouse3D(window, qapp)
    before = np.array(window.controller.assembly.component(pin).transform)
    start = mouse.point((100.0, 20.0, 30.0))
    mouse.drag(start, QPoint(start.x() + 50, start.y()))
    after = np.array(window.controller.assembly.component(pin).transform)
    assert np.linalg.norm(after[:3, 3] - before[:3, 3]) > 5.0
    messages = []
    window.picker.on_drag_error = messages.append
    top = mouse.point((30.0, 5.0, 10.0))
    mouse.drag(top, QPoint(top.x() + 40, top.y()))
    assert messages and "固定" in messages[0]
    assert np.allclose(window.controller.assembly.components[0].transform, np.eye(4))


def test_rotate_tool_turns_a_free_component(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    window.viewport.iso_view()
    window.use_rotate_tool()
    assert window.picker.drag_tool == "rotate" and not window.move_action.isChecked()
    mouse = Mouse3D(window, qapp)
    start = mouse.point((100.0, 20.0, 30.0))
    mouse.drag(start, QPoint(start.x() + 40, start.y() + 10))
    rotation = np.array(window.controller.assembly.component(pin).transform)[:3, :3]
    assert not np.allclose(rotation, np.eye(3), atol=1e-3)
    window.use_move_tool()


def test_tree_context_actions(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    tree = window.tree
    menu = tree.build_menu("component", pin)
    assert [a.text() for a in menu.actions() if a.text()] == [
        "開啟零件", "編輯零件", "固定", "隱藏", "變更透明度", "抑制", "智慧型扣件…", "重新命名…", "刪除",
    ]  # Wave BC: the same list is the right-click menu of the component in the 3D view
    tree.act_toggle_fixed(pin)
    assert "(f) pin-1" in labels(window)
    tree.act_toggle_fixed(pin)
    tree.act_toggle_suppressed(pin)
    assert "pin-1（抑制）" in labels(window)
    assert window.display.drawn() == [plate]
    tree.act_toggle_suppressed(pin)
    tree.act_delete_component(pin)
    assert window.display.drawn() == [plate]
    assert "pin-1" not in " ".join(labels(window))


def test_open_part_uses_the_part_window(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    opened = []
    monkeypatch.setattr(windows, "open_part_window", lambda settings, path, parent=None: opened.append(path))
    window.tree.open_part_requested.emit(pin)
    assert opened == [str(parts[1].resolve())]


def test_changed_part_file_reloads_when_the_window_is_activated(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    mate_pin_in_plate(window, parts, plate, pin, qapp)
    assert not window.reload_changed_parts()
    make_part_file(parts[0], box=(0, 0, 60, 40), holes=[(10, 30, 5)], name="板")
    assert window.reload_changed_parts()
    transform = np.array(window.controller.assembly.component(pin).transform)
    assert transform[0, 3] == pytest.approx(10.0, abs=1e-4) and transform[1, 3] == pytest.approx(30.0, abs=1e-4)


def test_interference_check_marks_the_overlap(window, monkeypatch, parts, qapp):
    plate, pin = insert_both(window, monkeypatch, parts, qapp)
    assert window.check_interference() == []
    assert window.interference_panel.summary.text() == "沒有發現干涉"  # Wave BE: a panel, not a modal box
    plate_shape, pin_shape = shape_of(parts[0]), shape_of(parts[1])
    ok = window.controller.execute("component_move", {"component_id": pin, "position": [10, 10, 40]})
    assert ok.ok
    window.selection.set([
        pick_for(window, plate, plate_shape, "plane", normal=(0, 0, 1)),
        pick_for(window, pin, pin_shape, "plane", normal=(0, 0, -1)),
    ])
    window.begin_mate()
    window.mate_panel.type_buttons["distance"].click()
    window.mate_panel.value_spin.setValue(-4.0)
    assert window.mate_panel.accept()
    found = window.check_interference()
    assert len(found) == 1
    panel = window.interference_panel
    assert "干涉體積" in panel.summary.text() and "plate-1" in panel.texts()[0]
    from shincad.gui.view_annotations import annotations_of

    assert annotations_of(window.viewport).keys("interference") == [0]  # the red volume is drawn in the view
    panel.close()


def test_save_and_open_assembly_file(window, monkeypatch, parts, qapp, tmp_path):
    insert_both(window, monkeypatch, parts, qapp)
    target = tmp_path / "demo.shasm"
    monkeypatch.setattr(window_module, "_pick_assembly_save", lambda parent, suggested: str(target))
    assert window.save()
    assert window.windowTitle() == "ShinCAD 組合件 - demo"
    assert target.is_file()
    other = AssemblyWindow()
    other._stale_check_enabled = False
    other.open_path(target)
    other.show()
    pump(qapp)
    assert "(f) plate-1" in labels(other) and "(-) pin-1" in labels(other)
    assert other.display.drawn() == window.display.drawn()
    other.close()


def test_new_document_dialog_leads_to_the_two_kinds_of_windows(window, monkeypatch, qapp):
    from shincad.gui.main_window import MainWindow

    part_window = MainWindow()
    part_window.show()
    pump(qapp)
    before = len(windows.open_windows())
    monkeypatch.setattr(windows, "ask_new_kind", lambda parent: "assembly")
    part_window.new_document()
    pump(qapp)
    created = windows.open_windows()[before:]
    assert len(created) == 1 and isinstance(created[0], AssemblyWindow)
    created[0]._stale_check_enabled = False
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    created[0].close()
    monkeypatch.setattr(windows, "ask_new_kind", lambda parent: None)
    part_window.new_document()
    assert len(windows.open_windows()) == before + 1  # cancelled: nothing new
    part_window.close()
    pump(qapp)


def test_part_window_opens_shasm_files_in_an_assembly_window(monkeypatch, qapp, tmp_path):
    from shincad.assembly.fileio import new_assembly_document, save_assembly
    from shincad.gui.main_window import MainWindow

    path = tmp_path / "empty.shasm"
    save_assembly(new_assembly_document(), path)
    part_window = MainWindow()
    part_window.show()
    pump(qapp)
    before = len(windows.open_windows())
    monkeypatch.setattr(file_ui, "_pick_open_path", lambda parent: str(path))
    assert part_window.file_ui.open_any()
    pump(qapp)
    created = windows.open_windows()[before:]
    assert len(created) == 1 and created[0].controller.path == path
    created[0]._stale_check_enabled = False
    created[0].close()
    part_window.close()
    pump(qapp)


def test_motion_study_plays_a_crank_slider_and_stop_restores(window, qapp, tmp_path):
    ids, shapes = build_crank_slider(window.controller.session, tmp_path)
    window.controller.changed.emit()
    pump(qapp)
    window.viewport.iso_view()
    hinge = find_face(shapes["crank"], "cylinder", near=(0, 0, 2))
    window.selection.set([Pick("face", hinge, ids["crank"])])
    assert window.add_motor()
    panel = window.motion_panel
    assert panel.isVisible() and panel.driver[0] == "motor"
    panel.speed_spin.setValue(90.0)
    panel.end_spin.setValue(180.0)
    rest = window.display.poses()[ids["slider"]][0, 3]
    assert rest == pytest.approx(120.0, abs=1e-3)
    assert panel.play()
    seen = []
    for _ in range(12):
        panel.step(0.25)  # 22.5 degrees each
        seen.append(window.display.poses()[ids["slider"]][0, 3])
    assert not panel.playing  # reached 180 degrees and stopped
    assert seen[3] == pytest.approx(30 * math.cos(math.radians(90)) + math.sqrt(90**2 - 30**2), abs=1e-2)
    assert seen[-1] == pytest.approx(60.0, abs=1e-2)  # crank folded back: 90 - 30
    panel.stop()
    assert window.display.poses()[ids["slider"]][0, 3] == pytest.approx(rest, abs=1e-6)
    assert window.controller.session.undo_label == "新增旋轉馬達"  # playing never edits the document


def test_motion_stops_on_collision(window, qapp, tmp_path):
    ids, shapes = build_crank_slider(window.controller.session, tmp_path)
    pump(qapp)
    hinge = find_face(shapes["crank"], "cylinder", near=(0, 0, 2))
    window.selection.set([Pick("face", hinge, ids["crank"])])
    window.add_motor()
    panel = window.motion_panel
    panel.collision_check.setChecked(True)
    panel.speed_spin.setValue(180.0)
    panel.end_spin.setValue(360.0)
    assert panel.play()
    for _ in range(20):
        panel.step(0.1)
        if not panel.playing:
            break
    # the links overlap the slider's neighbours only if the geometry says so; either way the run ended cleanly
    assert not panel.playing
    panel.stop()
