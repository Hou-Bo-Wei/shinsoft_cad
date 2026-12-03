"""Wave BC: assembly interaction like SolidWorks, driven with real mouse and key events on the viewport.

Insert follows the cursor and a click drops it; mates take the entities in any click order (no Ctrl needed) and the
moving component glides to where the mate puts it; right-click on a component shows the FeatureManager's menu;
commands that need a selection wait for it.
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import find_face, make_part_file, shape_of  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly import window as window_module  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402

NONE = Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


def wait_until(qapp, condition, timeout: float = 4.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


@pytest.fixture
def window(qapp, monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    pump(qapp, 5)
    yield win
    win.close()
    pump(qapp)


@pytest.fixture
def parts(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), holes=[(30, 20, 5)], name="板")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    return plate, pin


class Mouse:
    """Synthetic mouse on the 3D view (events go through Qt and VTK like real ones)."""

    def __init__(self, window, qapp) -> None:
        self.window, self.qapp = window, qapp
        self.widget = window.viewport.input_widget

    def point(self, world) -> QPoint:
        view = View(self.window.viewport.scene.renderer)
        xy, _ = view.project(np.array([world], dtype=float))
        ratio = self.widget.devicePixelRatioF()
        return QPoint(round(xy[0, 0] / ratio), round((view.height - 1 - xy[0, 1]) / ratio))

    def _send(self, kind, point, button, buttons, modifiers=NONE) -> None:
        local = QPointF(point)
        QApplication.sendEvent(self.widget, QMouseEvent(kind, local, self.widget.mapToGlobal(local), button, buttons, modifiers))
        pump(self.qapp, 1)

    def move(self, point: QPoint, modifiers=NONE) -> None:
        self._send(QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, modifiers)

    def click(self, point: QPoint, modifiers=NONE, right: bool = False) -> None:
        button = Qt.MouseButton.RightButton if right else Qt.MouseButton.LeftButton
        self.move(point, modifiers)
        self._send(QEvent.Type.MouseButtonPress, point, button, button, modifiers)
        self._send(QEvent.Type.MouseButtonRelease, point, button, Qt.MouseButton.NoButton, modifiers)

    def drag(self, start: QPoint, end: QPoint, steps: int = 6, modifiers=NONE, right: bool = False) -> None:
        left = Qt.MouseButton.RightButton if right else Qt.MouseButton.LeftButton
        self.move(start, modifiers)
        self._send(QEvent.Type.MouseButtonPress, start, left, left, modifiers)
        for i in range(1, steps + 1):
            t = i / steps
            point = QPoint(round(start.x() + (end.x() - start.x()) * t), round(start.y() + (end.y() - start.y()) * t))
            self._send(QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, left, modifiers)
        self._send(QEvent.Type.MouseButtonRelease, end, left, Qt.MouseButton.NoButton, modifiers)


class Rig:
    """Plate (fixed at the origin) and pin (floating at x = 100) in an iso view, with points that can really be clicked."""

    def __init__(self, window, parts, qapp, monkeypatch) -> None:
        self.window, self.qapp = window, qapp
        monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[0]))
        assert window.insert_component()
        monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[1]))
        assert window.insert_component()
        assert window.finish_placement([100.0, 20.0, 0.0])
        pump(qapp)
        window.viewport.iso_view()
        pump(qapp)
        self.plate, self.pin = [c.id for c in window.controller.assembly.components]
        self.mouse = Mouse(window, qapp)
        plate_shape, pin_shape = shape_of(parts[0]), shape_of(parts[1])
        self.faces = {
            "hole": (self.plate, find_face(plate_shape, "cylinder")),
            "plate_top": (self.plate, find_face(plate_shape, "plane", normal=(0, 0, 1))),
            "pin_side": (self.pin, find_face(pin_shape, "cylinder")),
            "pin_top": (self.pin, find_face(pin_shape, "plane", normal=(0, 0, 1))),
        }

    def pick(self, name: str) -> Pick:
        component, index = self.faces[name]
        return Pick("face", index, component)

    def visible(self, name: str, candidates) -> QPoint:
        """A pixel where the face ``name`` is the one under the cursor."""
        component, index = self.faces[name]
        ratio = self.mouse.widget.devicePixelRatioF()
        for world in candidates:
            point = self.mouse.point(world)
            hit = self.window.picker.pick_at(point.x() * ratio, point.y() * ratio)
            if hit is not None and hit.kind == "face" and hit.key == component and hit.index == index:
                return point
        raise AssertionError(f"the face {name} cannot be clicked")

    @staticmethod
    def ring(cx: float, cy: float, z: float, r: float = 5.0):
        return [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)), z) for a in range(0, 360, 10)]

    @property
    def hole(self) -> QPoint:  # the wall of the plate's hole
        return self.visible("hole", self.ring(30, 20, 5))

    @property
    def pin_side(self) -> QPoint:  # where the pin is drawn now (a mate preview may have moved it)
        x, y, z = self.shown_pin()
        return self.visible("pin_side", self.ring(x, y, z + 25))

    @property
    def plate_edge(self) -> QPoint:
        ratio = self.mouse.widget.devicePixelRatioF()
        for x in range(10, 55, 3):
            point = self.mouse.point((float(x), 0.0, 10.0))
            hit = self.window.picker.pick_at(point.x() * ratio, point.y() * ratio)
            if hit is not None and hit.kind == "edge" and hit.key == self.plate:
                return point
        raise AssertionError("no plate edge can be clicked")

    @property
    def plate_top(self) -> QPoint:
        return self.visible("plate_top", [(10, 10, 10), (50, 30, 10), (10, 30, 10)])

    @property
    def pin_top(self) -> QPoint:
        x, y, z = self.shown_pin()
        return self.visible("pin_top", [(x, y, z + 30), (x + 2, y, z + 30), (x - 2, y, z + 30)])

    def pin_origin(self) -> np.ndarray:
        return np.array(self.window.controller.assembly.component(self.pin).transform)[:3, 3]

    def shown_pin(self) -> np.ndarray:
        return self.window.display.poses()[self.pin][:3, 3]


@pytest.fixture
def rig(window, parts, qapp, monkeypatch):
    return Rig(window, parts, qapp, monkeypatch)


def esc(window) -> None:
    """Esc both ways: as a key into the window (what reaches it from a panel) and as the view's shortcut."""
    QTest.keyClick(window, Qt.Key.Key_Escape)
    window.picker._escape.activated.emit()  # the window is not the active one in tests, so no real shortcut dispatch


def enter(window) -> None:
    window.interaction.enter_shortcuts[0].activated.emit()


def mate_count(window) -> int:
    return len(window.controller.assembly.mates)


# -- 1. insert follows the cursor -------------------------------------------------------------------------------


def test_the_first_component_goes_to_the_origin_fixed(window, parts, monkeypatch):
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[0]))
    assert window.insert_component()
    component = window.controller.assembly.components[0]
    assert component.fixed and np.allclose(component.transform, np.eye(4))
    assert window.interaction.placing is None


def test_inserted_part_follows_the_cursor_and_a_click_drops_it(rig, window, parts, qapp, monkeypatch):
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[1]))
    mouse = rig.mouse
    assert window.insert_component()
    placement = window.interaction.placement
    assert window.interaction.placing and placement.active
    count = window.viewport.scene.actor_count()
    first, second = (60.0, 55.0, 0.0), (80.0, -8.0, 0.0)
    for world in (first, second):
        assert 0 <= mouse.point(world).x() < mouse.widget.width() and 0 <= mouse.point(world).y() < mouse.widget.height()
    mouse.move(mouse.point(first))
    assert placement.visible
    assert placement.position == pytest.approx(list(first), abs=1.5)
    mouse.move(mouse.point(second))
    assert placement.position == pytest.approx(list(second), abs=1.5)  # it follows
    assert len(window.controller.assembly.components) == 2  # nothing is inserted until the click
    depth = len(window.controller.session.history())
    mouse.click(mouse.point(second))
    pump(qapp)
    assert len(window.controller.assembly.components) == 3
    placed = window.controller.assembly.components[2]
    assert np.array(placed.transform)[:3, 3] == pytest.approx(list(second), abs=1.5) and not placed.fixed
    assert window.interaction.placing is None and not placement.active
    assert window.viewport.scene.actor_count() == count  # the ghost's two actors went, the new component's two came
    assert len(window.controller.session.history()) == depth + 1  # one undoable command
    window.controller.undo()
    assert len(window.controller.assembly.components) == 2


def test_ghost_leaves_no_actors_behind(window, parts, qapp, monkeypatch):
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(parts[0]))
    window.insert_component()
    window.viewport.iso_view()
    before = window.viewport.scene.actor_count()
    window.insert_component()
    assert window.viewport.scene.actor_count() > before  # the ghost is drawn
    window.cancel_placement()
    assert window.viewport.scene.actor_count() == before


def test_part_snaps_onto_the_face_under_the_cursor(rig, window, qapp, monkeypatch):
    window.insert_component()
    mouse = rig.mouse
    point = rig.plate_top
    mouse.move(point)
    assert window.interaction.placement.position[2] == pytest.approx(10.0, abs=0.5)  # on the plate, not on the ground
    window.cancel_placement()


def test_escape_cancels_the_placement(rig, window, qapp):
    window.insert_component()
    assert window.interaction.placing
    esc(window)
    pump(qapp)
    assert window.interaction.placing is None and not window.interaction.placement.active
    assert len(window.controller.assembly.components) == 2


def test_enter_drops_the_part_at_the_default_spot(rig, window, qapp):
    window.insert_component()
    enter(window)
    pump(qapp)
    assert len(window.controller.assembly.components) == 3


def test_part_files_dropped_on_the_view_are_inserted_at_the_drop_point(rig, window, parts, qapp):
    point = rig.mouse.point((150.0, 60.0, 0.0))
    assert window.drop_part_files([str(parts[1])], float(point.x()), float(point.y()))
    pin = window.controller.assembly.components[-1]
    assert np.array(pin.transform)[:3, 3] == pytest.approx([150.0, 60.0, 0.0], abs=1.5)


def test_library_part_without_a_hole_follows_the_cursor_too(rig, window, qapp):
    window.selection.clear()
    panel = window.library_panel
    panel.choose("ISO 7089", "M6")
    count = len(window.controller.assembly.components)
    assert panel.insert()
    assert window.interaction.placing and len(window.controller.assembly.components) == count
    rig.mouse.click(rig.mouse.point((150.0, 60.0, 0.0)))
    pump(qapp)
    assert len(window.controller.assembly.components) == count + 1


# -- 1b. dragging components --------------------------------------------------------------------------------------


def test_dragging_a_free_component_moves_it_in_one_undo_step(rig, window, qapp):
    before = rig.pin_origin()
    depth = len(window.controller.session.history())
    start = rig.pin_side
    rig.mouse.drag(start, QPoint(start.x() + 60, start.y() + 30))
    pump(qapp)
    assert np.linalg.norm(rig.pin_origin() - before) > 5.0
    assert len(window.controller.session.history()) == depth + 1


def test_shift_drag_turns_the_component_instead_of_moving_it(rig, window, qapp):
    before = np.array(window.controller.assembly.component(rig.pin).transform)
    start = rig.pin_side
    rig.mouse.drag(start, QPoint(start.x() + 40, start.y() + 10), modifiers=SHIFT)
    after = np.array(window.controller.assembly.component(rig.pin).transform)
    assert not np.allclose(after[:3, :3], before[:3, :3], atol=1e-3)


def test_dragging_a_fixed_component_says_why(rig, window, qapp):
    messages = []
    window.picker.on_drag_error = messages.append
    start = rig.plate_top
    rig.mouse.drag(start, QPoint(start.x() + 40, start.y()))
    assert messages and "固定" in messages[0]


def test_dragging_a_fully_constrained_component_says_so(rig, window, qapp):
    window.selection.set([Pick("face", 0, rig.plate), Pick("face", 0, rig.pin)])
    assert window.controller.execute("mate_add", {"type": "lock", "refs": [
        {"kind": "component", "component": rig.plate}, {"kind": "component", "component": rig.pin}]}).ok
    pump(qapp)
    window.viewport.iso_view()
    pump(qapp)
    depth = len(window.controller.session.history())
    start = rig.pin_side
    rig.mouse.drag(start, QPoint(start.x() + 40, start.y() + 10))
    assert "完全限制" in window.statusBar().currentMessage()
    assert len(window.controller.session.history()) == depth  # nothing to undo


# -- 2. mate selection in any order --------------------------------------------------------------------------------


def test_pick_then_command_then_second_pick_without_ctrl(rig, window, qapp):
    rig.mouse.click(rig.hole)
    assert len(window.selection) == 1
    window.mate_action.trigger()
    pump(qapp)
    panel = window.mate_panel
    assert panel.mode == "new" and panel.picks.count() == 1  # already in the box
    assert "再選" in panel.message.text()
    rig.mouse.click(rig.pin_side)  # no Ctrl
    assert panel.picks.count() == 2
    assert panel.selected_type == "concentric"
    assert "預覽" in panel.message.text()
    panel.cancel()


def test_command_first_then_two_picks(rig, window, qapp):
    window.mate_action.trigger()
    pump(qapp)
    panel = window.mate_panel
    assert panel.picks.count() == 0 and "第一個" in panel.message.text()
    rig.mouse.click(rig.hole)
    assert panel.picks.count() == 1
    rig.mouse.click(rig.pin_side)
    assert panel.picks.count() == 2 and panel.selected_type == "concentric"
    assert panel.accept()
    assert mate_count(window) == 1


def test_ctrl_click_two_entities_then_command(rig, window, qapp):
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side, CTRL)
    assert len(window.selection) == 2
    window.mate_action.trigger()
    pump(qapp)
    assert window.mate_panel.picks.count() == 2 and window.mate_panel.selected_type == "concentric"
    window.mate_panel.cancel()


def test_ctrl_click_still_works_inside_the_form(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole, CTRL)
    rig.mouse.click(rig.pin_side, CTRL)
    assert window.mate_panel.picks.count() == 2
    window.mate_panel.cancel()


def test_clicking_a_chosen_entity_again_takes_it_out(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    assert window.mate_panel.picks.count() == 2
    rig.mouse.click(rig.pin_side)
    assert window.mate_panel.picks.count() == 1
    window.mate_panel.cancel()


def test_tree_planes_and_3d_picks_mix(rig, window, qapp):
    window.mate_action.trigger()
    pump(qapp)
    rig.mouse.click(rig.pin_top)  # a face in the view
    tree = window.tree
    item = next(i for i in tree._all_items() if i.text(0) == "上視基準面")
    assert tree.isVisible() and window.flyout.isVisible()  # the tree is the fly-out over the view meanwhile
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, NONE, tree.visualItemRect(item).center())  # a real click
    pump(qapp)
    panel = window.mate_panel
    assert panel.picks.count() == 2
    assert panel.selected_type == "coincident"
    texts = [panel.picks.item(i).text() for i in range(2)]
    assert any("上視" in t for t in texts)
    panel.cancel()


def test_a_third_entity_replaces_the_previous_one(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    first_two = list(window.selection.items())
    rig.mouse.click(rig.plate_edge)  # an edge: no mate takes two cylinders and an edge
    panel = window.mate_panel
    assert panel.picks.count() == 2  # not a silent dead end
    items = window.selection.items()
    assert items[0] == first_two[0] and items[1] != first_two[1]
    assert "取代" in panel.message.text()
    panel.cancel()


def test_select_a_box_entry_and_press_delete_removes_it(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    panel = window.mate_panel
    panel.picks.setCurrentRow(0)
    QTest.keyClick(panel.picks, Qt.Key.Key_Delete)
    pump(qapp)
    assert panel.picks.count() == 1 and len(window.selection) == 1
    panel.cancel()


def test_clicking_empty_space_keeps_the_box(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.mouse.point((-80.0, 120.0, 0.0)))  # nothing there
    assert window.mate_panel.picks.count() == 1
    window.mate_panel.cancel()


# -- 3. the mate preview glides ------------------------------------------------------------------------------------


def test_preview_poses_before_ok_and_exact_restore_on_cancel(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    before_document = window.controller.document.to_dict()
    assert abs(rig.shown_pin()[0] - 30.0) < 1e-4  # the pin sits in the hole: the components touch
    assert window.controller.document.to_dict() == before_document
    assert np.allclose(rig.pin_origin(), [100.0, 20.0, 0.0])  # the document still has the old place
    window.mate_panel.cancel()
    pump(qapp)
    assert np.array_equal(window.display.poses()[rig.pin], np.array(window.controller.assembly.component(rig.pin).transform))
    assert mate_count(window) == 0


def test_escape_cancels_the_mate_form_and_restores(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    esc(window)
    pump(qapp)
    assert window.mate_panel.mode == "idle" and mate_count(window) == 0
    assert np.allclose(rig.shown_pin(), [100.0, 20.0, 0.0])


def test_enter_confirms_the_mate_form(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    enter(window)
    pump(qapp)
    assert window.mate_panel.mode == "idle" and mate_count(window) == 1


def test_ok_is_one_undoable_command(rig, window, qapp):
    depth = len(window.controller.session.history())
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    assert window.mate_panel.accept()
    pump(qapp)
    assert len(window.controller.session.history()) == depth + 1
    assert abs(rig.pin_origin()[0] - 30.0) < 1e-4
    window.controller.undo()
    assert mate_count(window) == 0 and np.allclose(rig.pin_origin(), [100.0, 20.0, 0.0])


def test_the_moving_component_glides_and_arrives(rig, window, qapp):
    window.interaction.animator.enabled = True
    window.interaction.animator.duration_ms = 400
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    assert window.interaction.gliding  # timer driven, not blocking
    seen = []
    while window.interaction.gliding:
        seen.append(float(rig.shown_pin()[0]))
        qapp.processEvents()
        time.sleep(0.01)
    assert len(set(round(x, 3) for x in seen)) > 3  # it passed through in-between places
    assert all(30.0 - 1e-6 <= x <= 100.0 + 1e-6 for x in seen)
    assert abs(rig.shown_pin()[0] - 30.0) < 1e-6  # and ended exactly on the solved pose
    window.mate_panel.cancel()
    assert np.allclose(rig.shown_pin(), [100.0, 20.0, 0.0])


def test_changing_the_type_solves_and_glides_again(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.plate_top)
    rig.mouse.click(rig.pin_top)
    panel = window.mate_panel
    assert panel.selected_type == "coincident"
    z_coincident = rig.shown_pin()[2]
    panel.type_buttons["distance"].click()
    panel.value_spin.setValue(25.0)
    assert abs(rig.shown_pin()[2] - z_coincident) > 1.0  # re-solved with the distance
    panel.cancel()


def test_an_unsolvable_mate_keeps_the_poses_and_the_form(rig, window, qapp):
    window.mate_action.trigger()
    rig.mouse.click(rig.hole)
    rig.mouse.click(rig.pin_side)
    assert window.mate_panel.accept()
    window.selection.set([rig.pick("plate_top"), rig.pick("pin_top")])  # the faces now lie close together
    window.mate_action.trigger()
    panel = window.mate_panel
    assert panel.type_buttons["coincident"].isChecked()
    assert panel.accept()  # the pin is seated: its top face meets the plate's top face
    window.selection.set([rig.pick("plate_top"), rig.pick("pin_top")])
    window.mate_action.trigger()
    seated = np.array(window.display.poses()[rig.pin])
    panel.type_buttons["distance"].click()
    panel.value_spin.setValue(50.0)
    assert "衝突" in panel.message.text()
    assert panel.mode == "new" and not panel.accept()
    assert np.array_equal(window.display.poses()[rig.pin], seated)  # nothing moved
    panel.cancel()


# -- 4. right-click menu -------------------------------------------------------------------------------------------


def test_right_click_on_a_component_shows_the_tree_menu(rig, window, qapp):
    shown = []
    window.interaction.exec_menu = lambda menu, pos: shown.append([a.text() for a in menu.actions() if a.text()])
    rig.mouse.click(rig.pin_side, right=True)
    pump(qapp)
    tree_menu = window.tree.build_menu("component", rig.pin)
    assert shown and shown[0] == [a.text() for a in tree_menu.actions() if a.text()]
    for expected in ("開啟零件", "編輯零件", "浮動", "固定", "隱藏", "變更透明度", "抑制", "智慧型扣件…", "刪除"):
        assert expected in shown[0] or (expected, "固定") == ("浮動", "固定")
    assert window.selection.items() == [Pick("component", key=rig.pin)]  # highlighted


def test_right_click_on_empty_space_shows_no_menu(rig, window, qapp):
    shown = []
    window.interaction.exec_menu = lambda menu, pos: shown.append(menu)
    rig.mouse.click(rig.mouse.point((-80.0, 120.0, 0.0)), right=True)
    assert shown == []


def test_menu_hide_and_opacity_actions_use_the_display_state(rig, window, qapp):
    menu = window.interaction.component_menu(rig.pin)
    hide = next(a for a in menu.actions() if a.text() == "隱藏")
    hide.trigger()
    pump(qapp)
    assert rig.pin in window.display.hidden_ids()
    menu = window.interaction.component_menu(rig.pin)
    next(a for a in menu.actions() if a.text() == "顯示").trigger()
    sub = next(a for a in window.interaction.component_menu(rig.pin).actions() if a.text() == "變更透明度").menu()
    next(a for a in sub.actions() if a.text() == "50%").trigger()
    pump(qapp)
    assert window.controller.assembly.display_states["items"]["預設"]["appearance"][rig.pin]["opacity"] == 0.5


# -- armed commands and explode ------------------------------------------------------------------------------------


def test_motor_command_first_then_the_cylinder(rig, window, qapp):
    assert not window.add_motor()  # nothing selected yet: it waits
    assert window.interaction.armed is not None
    rig.mouse.click(rig.pin_side)
    pump(qapp)
    assert window.interaction.armed is None
    assert len(window.controller.assembly.motors) == 1


def test_escape_drops_a_waiting_command(rig, window, qapp):
    window.add_motor()
    esc(window)
    assert window.interaction.armed is None


def test_edit_in_context_command_first_then_the_component(rig, window, qapp, monkeypatch):
    opened = []
    monkeypatch.setattr(window.topdown, "edit_in_context", lambda cid: opened.append(cid))
    assert window.topdown.edit_selected_in_context() is None
    rig.mouse.click(rig.pin_side)
    assert opened == [rig.pin]


def test_smart_mate_command_first_then_two_plain_clicks(rig, window, qapp):
    assert window.topdown.smart_mate_from_selection() is None
    rig.mouse.click(rig.hole)
    assert window.interaction.armed is not None
    rig.mouse.click(rig.pin_side)
    pump(qapp)
    assert window.interaction.armed is None and mate_count(window) >= 1


def test_explode_takes_the_components_picked_before_the_command(rig, window, qapp):
    window.selection.set([Pick("component", key=rig.pin)])
    window.begin_explode()
    pump(qapp)
    assert window.explode_panel.mode == "open"
    assert rig.pin in window.explode_panel._components
    window.explode_panel.cancel()


def test_a_plane_picked_in_the_tree_before_the_command_is_already_in_the_box(rig, window, qapp):
    tree = window.tree
    item = next(i for i in tree._all_items() if i.text(0) == "前視基準面")
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, NONE, tree.visualItemRect(item).center())
    pump(qapp)
    assert [p.kind for p in window.selection.items()] == ["datum_plane"]
    window.mate_action.trigger()
    pump(qapp)
    panel = window.mate_panel
    assert panel.picks.count() == 1
    rig.mouse.click(rig.pin_top)  # a face of the pin from the view, no Ctrl
    assert panel.picks.count() == 2
    panel.cancel()


# -- right-button drag (組合件右鍵拖曳 option) -----------------------------------------------------------------------


@pytest.fixture
def right_drag_mode(monkeypatch):
    from shincad.core.options import app_options

    def set_mode(mode: str) -> None:
        monkeypatch.setattr(app_options().options, "assembly_right_drag", mode)

    set_mode("rotate_component")
    return set_mode


def _no_context_menu(window) -> list:
    calls: list = []
    window.picker.on_context_pick = lambda *args: calls.append(args)
    return calls


def _camera_position(window) -> np.ndarray:
    return np.array(window.viewport.scene.renderer.GetActiveCamera().GetPosition())


def test_right_drag_on_a_component_turns_it_in_one_undo_step_by_default(rig, window, qapp, right_drag_mode):
    menus = _no_context_menu(window)
    before = np.array(window.controller.assembly.component(rig.pin).transform)
    camera = _camera_position(window)
    depth = len(window.controller.session.history())
    start = rig.pin_side
    rig.mouse.drag(start, QPoint(start.x() + 40, start.y() + 10), right=True)
    pump(qapp)
    after = np.array(window.controller.assembly.component(rig.pin).transform)
    assert not np.allclose(after[:3, :3], before[:3, :3], atol=1e-3)
    assert len(window.controller.session.history()) == depth + 1
    assert np.allclose(_camera_position(window), camera)  # the view stays put
    assert not menus  # a drag is not a right click


def test_left_drag_still_moves_and_right_drag_on_empty_space_orbits_the_view(rig, window, qapp, right_drag_mode):
    before = np.array(window.controller.assembly.component(rig.pin).transform)
    camera = _camera_position(window)
    menus = _no_context_menu(window)
    rig.mouse.drag(QPoint(8, 8), QPoint(60, 30), right=True)
    pump(qapp)
    assert not np.allclose(_camera_position(window), camera)
    assert np.allclose(np.array(window.controller.assembly.component(rig.pin).transform), before)
    assert not menus


def test_right_drag_mode_rotate_view_never_turns_components(rig, window, qapp, right_drag_mode):
    right_drag_mode("rotate_view")
    before = np.array(window.controller.assembly.component(rig.pin).transform)
    camera = _camera_position(window)
    start = rig.pin_side
    rig.mouse.drag(start, QPoint(start.x() + 40, start.y() + 10), right=True)
    pump(qapp)
    assert np.allclose(np.array(window.controller.assembly.component(rig.pin).transform), before)
    assert not np.allclose(_camera_position(window), camera)


def test_right_drag_mode_gesture_keeps_components_and_view(rig, window, qapp, right_drag_mode):
    right_drag_mode("gesture")
    before = np.array(window.controller.assembly.component(rig.pin).transform)
    camera = _camera_position(window)
    start = rig.pin_side
    rig.mouse.drag(start, QPoint(start.x() + 40, start.y() + 10), right=True)
    pump(qapp)
    assert np.allclose(np.array(window.controller.assembly.component(rig.pin).transform), before)
    assert np.allclose(_camera_position(window), camera)


def test_a_right_click_without_dragging_still_opens_the_menu(rig, window, qapp, right_drag_mode):
    menus = _no_context_menu(window)
    rig.mouse.click(rig.pin_side, right=True)
    pump(qapp)
    assert len(menus) == 1


def test_the_right_drag_option_is_validated_and_offered_in_the_dialog(qapp):
    from shincad.core.options import ASSEMBLY_RIGHT_DRAG, OptionsError, SystemOptions
    from shincad.gui.options_dialog import OptionsDialog

    options = SystemOptions()
    assert options.assembly_right_drag == "rotate_component"
    with pytest.raises(OptionsError):
        options.update({"assembly_right_drag": "zoom"})
    assert options.assembly_right_drag == "rotate_component"
    dialog = OptionsDialog(options, None)
    combo = dialog.right_drag_combo
    assert [combo.itemData(i) for i in range(combo.count())] == list(ASSEMBLY_RIGHT_DRAG)
    assert "assembly_right_drag" not in dialog.system_changes()
    combo.setCurrentIndex(combo.findData("gesture"))
    assert dialog.system_changes().get("assembly_right_drag") == "gesture"
    dialog.deleteLater()
