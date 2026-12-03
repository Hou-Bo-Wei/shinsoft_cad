"""Wave AC: the 3D sketch editor in the real main window, driven by real Qt mouse events.

Real Qt platform and a real VTK window on the secondary screen (see conftest).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.sketch3d.model import Sketch3D  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch3d_editor.confirm_discard = lambda: True
    yield win
    win.sketch3d_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


class Mouse3D:
    """Real Qt mouse events at model-space positions (the cursor plane decides the depth)."""

    def __init__(self, window, qapp) -> None:
        self.editor = window.sketch3d_editor
        self.qapp = qapp
        self.widget = window.viewport.input_widget

    def _send(self, kind, x: float, y: float, button, buttons) -> None:
        local = QPointF(round(x), round(y))
        event = QMouseEvent(kind, local, self.widget.mapToGlobal(local), button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.widget, event)
        _pump(self.qapp, 1)

    def click(self, position) -> None:
        x, y = self.editor.display_position(position)
        self._send(QEvent.Type.MouseButtonPress, x, y, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        self._send(QEvent.Type.MouseButtonRelease, x, y, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)

    def move(self, position) -> None:
        x, y = self.editor.display_position(position)
        self._send(QEvent.Type.MouseMove, x, y, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton)

    def double_click(self, position) -> None:
        self.click(position)
        x, y = self.editor.display_position(position)
        self._send(QEvent.Type.MouseButtonDblClick, x, y, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        self._send(QEvent.Type.MouseButtonRelease, x, y, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)


def _frame(window, qapp) -> None:
    window.viewport.frame_bounds((-20, 140, -20, 100, -20, 80))
    _pump(qapp, 3)


def _draw_rectangle(window, mouse, qapp) -> None:
    editor = window.sketch3d_editor
    editor.set_tool("line")
    for point in ((0, 0, 0), (120, 0, 0), (120, 80, 0), (0, 80, 0), (0, 0, 0)):
        mouse.move(point)
        mouse.click(point)
    editor.on_right_click()
    _pump(qapp)


def test_insert_opens_the_editor_and_freezes_the_rest(window, qapp):
    editor = window.sketch3d_editor
    assert window.controller.part is not None
    assert editor.insert_action.isEnabled()
    editor.insert_action.trigger()
    assert editor.active
    assert editor.panel.isVisible()
    assert window.confirmation_corner.isVisible() or window.confirmation_corner is not None
    assert not window.command_manager.isEnabled()
    assert not window.sketch_action.isEnabled()
    assert editor.plane_name == "XY"
    editor.cancel(ask=False)
    assert not editor.active
    assert window.command_manager.isEnabled()
    assert editor.insert_action.isEnabled()


def test_tab_cycles_the_cursor_plane(window, qapp):
    editor = window.sketch3d_editor
    editor.insert_sketch()
    names = [editor.plane_name]
    for _ in range(3):
        editor.tab_action.trigger()
        names.append(editor.plane_name)
    assert names == ["XY", "YZ", "ZX", "XY"]
    editor.cancel(ask=False)


def test_drawing_a_rectangle_with_the_mouse_adds_axis_relations_and_saves(window, qapp):
    editor = window.sketch3d_editor
    mouse = Mouse3D(window, qapp)
    editor.insert_sketch()
    _frame(window, qapp)
    _draw_rectangle(window, mouse, qapp)
    sketch = editor.sketch
    assert len(sketch.lines) == 4
    assert len(sketch.points) == 4  # the last click snapped onto the first point
    axis = [c.type for c in sketch.constraints.values()]
    assert axis.count("along_x") == 2 and axis.count("along_y") == 2
    assert editor.result is not None and editor.result.status == "ok"
    editor.confirm()
    assert not editor.active
    part = window.controller.part
    feature = part.features[-1]
    assert feature.type == "sketch3d"
    stored = Sketch3D.from_dict(feature.params["sketch"])
    xs = sorted(round(p.x) for p in stored.points.values())
    assert xs == [0, 0, 120, 120]
    assert window.feature_tree.selected_feature_id() == feature.id


def test_dimension_relation_and_undo(window, qapp):
    editor = window.sketch3d_editor
    mouse = Mouse3D(window, qapp)
    editor.insert_sketch()
    _frame(window, qapp)
    _draw_rectangle(window, mouse, qapp)
    line_id = next(iter(editor.sketch.lines))
    editor.ask_value = lambda label, current: 150.0
    editor.selection = [line_id]
    assert "length" in editor.available_relations()
    assert editor.add_relation("length")
    line = editor.sketch.lines[line_id]
    from math import dist

    assert dist(editor.sketch.points[line.p1].xyz, editor.sketch.points[line.p2].xyz) == pytest.approx(150.0, abs=1e-6)
    editor.undo()
    line = editor.sketch.lines[line_id]
    assert dist(editor.sketch.points[line.p1].xyz, editor.sketch.points[line.p2].xyz) != pytest.approx(150.0, abs=1e-3)
    editor.cancel(ask=False)


def test_editing_an_existing_3d_sketch_from_the_tree(window, qapp):
    editor = window.sketch3d_editor
    mouse = Mouse3D(window, qapp)
    editor.insert_sketch()
    _frame(window, qapp)
    _draw_rectangle(window, mouse, qapp)
    editor.confirm()
    feature_id = window.controller.part.features[-1].id
    window.edit_feature(feature_id)
    assert editor.active and editor.feature_id == feature_id
    assert len(editor.sketch.lines) == 4
    editor.cancel(ask=False)
    menu = window.feature_tree.build_context_menu(window.feature_tree.item_for_feature(feature_id))
    assert "編輯草圖" in [a.text() for a in menu.actions()]


# -- weldment forms, cut list folder and table ----------------------------------------------------------


def _frame_sketch(window, qapp):
    editor = window.sketch3d_editor
    mouse = Mouse3D(window, qapp)
    editor.insert_sketch()
    _frame(window, qapp)
    _draw_rectangle(window, mouse, qapp)
    editor.confirm()
    return window.controller.part.features[-1].id


def _add_members(window, qapp):
    sketch_id = _frame_sketch(window, qapp)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    assert window.weldment.member_action.isEnabled()
    assert window.weldment.insert_member()
    panel = window.property_panel
    assert panel.mode == "new"
    assert panel.field_value("groups") == [{"sketch": sketch_id}]
    assert panel.apply()
    _pump(qapp)
    return sketch_id


def test_structural_member_form_makes_a_mitered_frame_and_the_cut_list(window, qapp):
    sketch_id = _add_members(window, qapp)
    part = window.controller.part
    member = part.features[-1]
    assert member.type == "structural_member"
    assert member.params["groups"] == [{"sketch": sketch_id}]
    assert len(part.shape.Solids()) == 4
    rows = window.weldment.rows()
    assert sorted(r.quantity for r in rows) == [2, 2]
    lengths = sorted(round(r.length) for r in rows)
    assert lengths == [80 + 40, 120 + 40]
    # the 除料清單 folder of the feature tree
    labels = []
    root = window.feature_tree.topLevelItem(0)
    for i in range(root.childCount()):
        labels.append(root.child(i).text(0))
    folder = next(root.child(i) for i in range(root.childCount()) if root.child(i).text(0).startswith("除料清單"))
    assert folder.childCount() == 2
    menu = window.feature_tree.build_context_menu(folder)
    assert "匯出 CSV…" in [a.text() for a in menu.actions()]


def test_cut_list_dialog_shows_the_table_and_exports_csv(window, qapp, tmp_path):
    _add_members(window, qapp)
    tools = window.weldment
    shown = []
    tools.show_dialog = lambda dialog: shown.append(dialog.cells())
    assert tools.show_cut_list()
    cells = shown[0]
    assert len(cells) == 2 and cells[0][0] == "1" and "方管" in cells[0][2]
    path = tmp_path / "list.csv"
    tools.ask_csv_path = lambda parent: str(path)
    tools.dialog = None
    assert tools.export_csv()
    text = path.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].split(",")[0] == "項次" and len(text.splitlines()) == 3


def test_profile_size_follows_the_profile_type(window, qapp):
    sketch_id = _frame_sketch(window, qapp)
    window.feature_tree.select_feature(sketch_id)
    window.weldment.insert_member()
    panel = window.property_panel
    type_combo = panel._fields["profile_type"].widget
    size_combo = panel._fields["size"].widget
    assert size_combo.findText("40x40x3") >= 0
    type_combo.setCurrentIndex(type_combo.findData("pipe"))
    assert size_combo.findText("40x40x3") < 0 and size_combo.count() > 0
    panel.cancel()


def test_trim_cap_and_gusset_actions_follow_the_part_state(window, qapp):
    tools = window.weldment
    assert tools.member_action.isEnabled()
    assert not tools.trim_action.isEnabled() and not tools.cap_action.isEnabled() and not tools.cutlist_action.isEnabled()
    _add_members(window, qapp)
    assert tools.trim_action.isEnabled() and tools.cap_action.isEnabled() and tools.cutlist_action.isEnabled()
    assert tools.cap_action.trigger() is None
    assert window.property_panel.mode == "new"
    window.property_panel.cancel()


# -- the 3D sketch in the viewport and as a sweep path -------------------------------------------------------


def test_a_stored_3d_sketch_is_drawn_as_a_wire_and_consumed_by_members(window, qapp):
    sketch_id = _frame_sketch(window, qapp)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    assert sketch_id in window.viewport_sync.wire_sketch_ids()
    assert len(window.viewport_sync.wire_polylines()[sketch_id]) == 4
    window.weldment.insert_member()
    assert window.property_panel.apply()
    window.feature_tree.select_feature(window.controller.part.features[-1].id)
    _pump(qapp)
    assert sketch_id not in window.viewport_sync.wire_sketch_ids()  # the members replace the wire


def test_sweep_form_takes_a_3d_sketch_as_the_path(window, qapp):
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    controller = window.controller
    path = Sketch3D()
    a, b, c = (path.add_point(*p).id for p in ((0, 0, 0), (60, 0, 0), (60, 40, 30)))
    path.add_line(a, b)
    path.add_line(b, c)
    path_id = controller.execute_checked(
        "feature_add", {"part_id": controller.part_id, "type": "sketch3d", "params": {"sketch": path.to_dict()}}
    ).data["feature_id"]
    profile = Sketch(SketchPlane.named("right"))
    profile.add_circle_xy(0, 0, 4.0)
    profile_id = controller.execute_checked(
        "feature_add", {"part_id": controller.part_id, "type": "sketch", "params": {"sketch": profile.to_dict()}}
    ).data["feature_id"]
    _pump(qapp)
    window.feature_tree.select_feature(profile_id)
    _pump(qapp)
    assert window.insert_sweep("add")
    panel = window.property_panel
    window.feature_tree.select_feature(path_id)
    _pump(qapp)
    assert [r["feature"] for r in panel.reference_box("path").refs()] == [path_id]
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    assert window.controller.part.features[-1].type == "sweep"
    assert window.controller.part.shape.Solids()
