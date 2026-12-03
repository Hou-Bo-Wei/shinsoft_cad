"""Wave E in the real main window: drop-down command groups, dock layout, the sketch tool panel,
the right-click menu, grid/relations toggles and a mouse-driven pass over the new tools.

Real Qt platform and a real VTK window on the secondary screen (see conftest).
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QToolButton  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.command_manager import CommandGroup  # noqa: E402
from shincad.gui.main_window import LEFT_PANE_MIN_WIDTH, LEFT_PANE_WIDTH, MainWindow  # noqa: E402
from shincad.gui.property_panel import REFERENCE_FIELDS, ReferenceBox  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.sketch import ops  # noqa: E402
from shincad.sketch.profiles import find_profiles  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402

CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings_path(tmp_path):
    return str(tmp_path / "shincad.ini")


def _settings(path: str) -> QSettings:
    return QSettings(path, QSettings.Format.IniFormat)


@pytest.fixture
def window(qapp, monkeypatch, settings_path):
    win = MainWindow(_settings(settings_path))
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


@pytest.fixture
def mouse(window, qapp):
    return Mouse(window, qapp)


def _type_count(editor, name: str) -> int:
    return sum(1 for c in editor.ws.sketch.constraints if c.type == name)


# -- layout: panes -----------------------------------------------------------------------------------


def test_left_pane_has_a_sensible_default_and_minimum_width(window):
    assert window.left_pane.minimumWidth() == LEFT_PANE_MIN_WIDTH
    assert window.left_pane.width() >= LEFT_PANE_MIN_WIDTH
    assert window.left_pane.width() == pytest.approx(LEFT_PANE_WIDTH, abs=40)
    # the task pane starts collapsed: only its thin tab strip takes room
    assert not window.task_pane.expanded
    assert window.task_pane.width() == window.task_pane.collapsed_width()


def test_pane_layout_is_remembered_between_runs(qapp, monkeypatch, settings_path):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    first = MainWindow(_settings(settings_path))
    first.show()
    _pump(qapp, 5)
    sizes = first.splitter.sizes()
    first.splitter.setSizes([LEFT_PANE_WIDTH + 120, sizes[1] - 120, sizes[2]])
    _pump(qapp, 5)
    width = first.left_pane.width()
    assert width > LEFT_PANE_WIDTH + 60
    first.sketch_editor.shutdown()
    first.close()
    _pump(qapp)
    assert _settings(settings_path).value("window/splitter") is not None

    second = MainWindow(_settings(settings_path))
    second.show()
    _pump(qapp, 8)
    try:
        assert second.left_pane.width() == pytest.approx(width, abs=30)
        assert not second.task_pane.expanded and second.task_pane.width() == second.task_pane.collapsed_width()
    finally:
        second.sketch_editor.shutdown()
        second.close()
        _pump(qapp)


def test_a_damaged_layout_setting_does_not_stop_the_window(qapp, monkeypatch, settings_path):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    settings = _settings(settings_path)
    settings.setValue("window/splitter", "not a layout")
    settings.setValue("window/geometry", "nor this")
    settings.sync()
    win = MainWindow(_settings(settings_path))
    win.show()
    _pump(qapp, 4)
    try:
        assert win.left_pane.isVisible() and win.viewport.isVisible()
    finally:
        win.sketch_editor.shutdown()
        win.close()
        _pump(qapp)


def test_reference_box_shows_a_long_text_wrapped_with_a_tooltip(window, qapp):
    box = ReferenceBox(REFERENCE_FIELDS[("ref_plane", "base")], lambda ref: ref["name"])
    box.resize(220, 40)
    box.show()
    _pump(qapp)
    box.set_value({"kind": "face", "name": "伸長填料 1 的上表面（很長很長的名稱，一行放不下）"})
    _pump(qapp)
    assert box.edit.toolTip() == box.detail.text() and box.detail.text().startswith("伸長填料 1")
    assert box.detail.isVisible() and box.detail.wordWrap()
    box.set_value({"kind": "face", "name": "面"})
    _pump(qapp)
    assert not box.detail.isVisible()
    box.set_value(None)
    assert box.edit.text() == "" and not box.detail.isVisible()
    box.close()


# -- command manager drop-downs -----------------------------------------------------------------------


def test_feature_tab_follows_the_solidworks_order_with_drop_downs(window):
    manager = window.command_manager
    fillet = manager.group_of(window.fillet_action)
    assert fillet is not None and fillet.actions == (window.fillet_action, window.chamfer_action)
    assert manager.button_for(window.chamfer_action) is manager.button_for(window.fillet_action)
    pattern = manager.group_of(window.linear_pattern_action)
    assert pattern.actions == (
        window.linear_pattern_action, window.circular_pattern_action, window.curve_pattern_action,
        window.sketch_pattern_action, window.mirror_action,
    )
    # 參考幾何 is a button of its own with a drop-down of 基準面 and 基準軸
    reference = manager.button_for(window.ref_plane_action)
    assert reference.text() == "參考幾何" and reference.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
    assert manager.button_for(window.ref_axis_action) is reference
    assert [a.text() for a in reference.menu().actions()] == ["基準面", "基準軸"]
    # boss and cut commands each have their own button (large or stacked small ones)
    for action in (
        window.extrude_boss_action, window.revolve_boss_action, window.sweep_boss_action, window.loft_boss_action,
        window.extrude_cut_action, window.hole_action, window.revolve_cut_action, window.sweep_cut_action,
        window.loft_cut_action, window.draft_action, window.shell_action,
    ):
        assert manager.group_of(action) is None
        assert manager.button_for(action).defaultAction() is action
    texts = [a.text() for a in manager.actions_in("特徵")]
    assert len(texts) == len(set(texts))
    expected = [
        "伸長填料/基材", "旋轉填料/基材", "掃出填料/基材", "疊層拉伸填料/基材", "伸長除料", "異型孔精靈",
        "旋轉除料", "掃出除料", "疊層拉伸除料", "圓角", "倒角", "直線複製排列", "環狀複製排列", "曲線導出複製排列", "草圖導出複製排列", "鏡射", "拔模", "薄殼",
        "肋", "圓頂", "包覆", "分割線", "比例縮放", "彎曲", "組合", "分割", "移動/複製本體", "刪除/保留本體", "基準面", "基準軸",
    ]
    assert texts == expected


def test_group_button_has_a_menu_and_remembers_the_last_choice(window, qapp):
    manager = window.command_manager
    button = manager.button_for(window.fillet_action)
    assert button.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    assert button.defaultAction() is window.fillet_action
    menu = button.menu()
    assert [a for a in menu.actions()] == [window.fillet_action, window.chamfer_action]
    menu.triggered.emit(window.chamfer_action)
    assert button.defaultAction() is window.chamfer_action
    assert button.toolTip()  # the member's tooltip, not empty


def test_sketch_tab_has_the_solidworks_buttons_and_drop_downs(window, mouse):
    _start(window)
    editor = window.sketch_editor
    manager = window.command_manager
    families = (
        ("line", "centerline"),
        ("rectangle", "center_rectangle", "rect_3pt", "parallelogram"),
        ("circle", "circle_3pt", "arc", "arc_3pt", "arc_tangent"),
        ("ellipse", "ellipse_partial", "polygon"),
        ("trim", "extend", "split_entity"),
        ("slot", "slot_center", "slot_arc3", "slot_arc_center"),
        ("spline", "equation_curve"),
        ("convert_entities", "intersection_curve", "offset", "mirror_sketch"),
        ("make_block", "insert_block", "edit_block", "explode_block", "sketch_picture"),
        ("fillet_sketch", "chamfer_sketch"),
        ("move_entities", "copy_entities", "rotate_entities", "scale_entities", "pattern_linear_sketch", "pattern_circular_sketch"),
    )
    for names in families:
        group = manager.group_of(editor.tool_actions[names[0]])
        assert group is not None, names
        assert tuple(group.actions) == tuple(editor.tool_actions[n] for n in names)
        assert manager.button_for(editor.tool_actions[names[-1]]) is manager.button_for(editor.tool_actions[names[0]])
    in_tab = manager.actions_in("草圖")
    for name, action in editor.tool_actions.items():
        if name != "select":  # 選取 is Esc or the right-click menu, as in SolidWorks
            assert action in in_tab, name
    for single in ("dimension", "point", "text"):  # 點／文字 are small stacked buttons
        assert manager.group_of(editor.tool_actions[single]) is None
    # SolidWorks' order: 草圖, 智慧型尺寸, 直線, 矩形, 直槽口, 圓, 弧, 多邊形, 草圖圓角, 點 | 修剪圖元, 轉換圖元, ...
    texts = [a.text() for a in in_tab]
    assert texts[:3] == ["結束草圖", "智慧型尺寸", "直線"]
    assert texts.index("矩形") < texts.index("直槽口") < texts.index("圓") < texts.index("圓弧") < texts.index("多邊形")
    assert texts.index("點") < texts.index("修剪圖元") < texts.index("轉換圖元") < texts.index("移動圖元")
    # grid, snap and the relation commands share one drop-down (the 草圖 tab must fit 1280 px with its names)
    assert manager.group_of(editor.grid_action).actions == (
        editor.grid_action, editor.grid_snap_action, editor.relations_action, editor.add_constraint_action
    )
    assert manager.group_of(editor.relations_action) is manager.group_of(editor.grid_action)


def test_every_button_shows_name_and_description(window):
    manager = window.command_manager
    for tab in manager.tab_names():
        for button in manager.buttons(tab):
            tip = button.toolTip()
            assert tip and "\n" in tip and not button.icon().isNull()


# -- the tool panel -------------------------------------------------------------------------------------


def test_panel_shows_the_options_of_the_tool_and_edits_reach_the_tool(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["polygon"].trigger()
    panel = editor.panel
    assert panel.tool_box.isVisible() or not panel.tool_box.isHidden()
    assert panel.tool_box.title() == editor.tool.label
    assert set(panel.option_widgets) >= {"sides", "circle"}
    panel.option_widgets["sides"].setValue(8)  # what the user does
    assert editor.tool.options["sides"] == 8
    editor.set_tool_option("sides", 6)
    assert panel.option_widgets["sides"].value() == 6 and editor.tool.options["sides"] == 6
    # an invalid value is ignored, the tool keeps working
    editor.set_tool_option("circle", "nonsense")
    assert editor.tool.options["circle"] in ("outer", "inner")
    # the choice is remembered when the tool is picked again
    editor.tool_actions["select"].trigger()
    editor.tool_actions["polygon"].trigger()
    assert editor.tool.options["sides"] == 6
    assert panel.option_widgets["sides"].value() == 6
    # a tool without any settings or guidance hides the box
    editor.tool_actions["select"].trigger()
    assert not panel.tool_box.isVisible()


def test_panel_buttons_invoke_the_tool_actions(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.ws.add_line((5, 0), (15, 0))
    editor.ws.add_line((15, 0), (5, 10))
    editor.tool_actions["mirror_sketch"].trigger()
    assert editor.tool.prompt and editor.panel.prompt_label.text() == editor.tool.prompt
    assert not editor.panel.action_buttons
    mouse.click(10, 0)
    assert "next" in editor.panel.action_buttons
    editor.panel.action_buttons["next"].click()
    assert editor.tool.phase == "axis"


def test_tool_options_are_per_tool_and_survive_a_new_sketch(window):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["offset"].trigger()
    editor.set_tool_option("distance", 3.0)
    editor.cancel(ask=False)
    _start(window, "top")
    editor.tool_actions["offset"].trigger()
    assert editor.tool.options["distance"] == pytest.approx(3.0)


# -- grid, relations, context menu ----------------------------------------------------------------------


def test_grid_and_relation_toggles_reach_the_workspace(window, mouse):
    _start(window)
    editor = window.sketch_editor
    ws = editor.ws
    assert ws.show_relations and not ws.grid_visible and not ws.grid_snap
    editor.grid_action.trigger()
    assert ws.grid_visible and editor.grid_action.isChecked()
    editor.grid_snap_action.trigger()
    assert ws.grid_snap
    editor.relations_action.trigger()
    assert not ws.show_relations
    editor.relations_action.trigger()
    assert ws.show_relations
    # a fresh session starts from the toggles' state
    editor.cancel(ask=False)
    window.sketch_editor.relations_action.setChecked(False)
    _start(window, "top")
    assert not window.sketch_editor.ws.show_relations
    window.sketch_editor.relations_action.setChecked(True)


def test_grid_snap_rounds_the_clicked_point_in_the_real_view(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.grid_action.trigger()
    editor.grid_snap_action.trigger()
    spacing = editor.ws.grid_spacing
    assert spacing > 0
    editor.tool_actions["line"].trigger()
    mouse.click(spacing * 2.1, spacing * 1.2)
    mouse.click(spacing * 5.2, spacing * 1.2)
    line = editor.ws.sketch.lines[0]
    for pid in (line.p1, line.p2):
        x, y = ops.xy(editor.ws.sketch, pid)
        assert x / spacing == pytest.approx(round(x / spacing), abs=1e-6)
        assert y / spacing == pytest.approx(round(y / spacing), abs=1e-6)


def test_right_click_menu_lists_tools_and_the_constraints_of_the_selection(window, mouse):
    _start(window)
    editor = window.sketch_editor
    menu = editor.build_context_menu()
    texts = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert "所有草圖工具" in texts and editor.confirm_action.text() in texts and editor.cancel_action.text() in texts
    assert "加入限制條件" not in texts  # nothing selected
    all_tools = next(a for a in menu.actions() if a.text() == "所有草圖工具").menu()
    assert {a for a in all_tools.actions()} >= set(editor.tool_actions.values())
    menu.deleteLater()

    a = editor.ws.add_line((0, 0), (10, 0))
    b = editor.ws.add_line((0, 5), (10, 8))
    editor.ws.selection = [a, b]
    editor.refresh()
    menu = editor.build_context_menu()
    sub = next(x for x in menu.actions() if x.text() == "加入限制條件")
    labels = [x.text() for x in sub.menu().actions()]
    assert sub.isEnabled() and "平行" in labels and "相等" in labels
    assert editor.construction_action in menu.actions() and editor.delete_action in menu.actions()
    next(x for x in sub.menu().actions() if x.text() == "平行").trigger()
    assert _type_count(editor, "parallel") == 1
    menu.deleteLater()


def test_right_click_selects_the_item_and_opens_the_menu(window, mouse):
    _start(window)
    editor = window.sketch_editor
    line = editor.ws.add_line((-20, 10), (20, 10))
    editor.refresh()
    opened: list[QMenu] = []
    editor.exec_menu = lambda menu, pos: opened.append([a.text() for a in menu.actions() if not a.isSeparator()])
    widget = mouse.widget
    point = mouse.pos(0, 10)
    for kind, buttons in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.RightButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        local = QPointF(point)
        event = QMouseEvent(kind, local, widget.mapToGlobal(local), Qt.MouseButton.RightButton, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)
        _pump(qapp_of(window), 1)
    assert editor.ws.selection == [line]
    assert opened and "加入限制條件" in opened[0] and "刪除" in " ".join(opened[0])


def qapp_of(window):
    return QApplication.instance()


def test_context_menu_is_none_without_a_session(window):
    assert window.sketch_editor.build_context_menu() is None


# -- mouse-driven drawing and editing --------------------------------------------------------------------


def _profiles(editor) -> int:
    return len(list(find_profiles(editor.ws.sketch).profiles))


def test_draw_a_slot_and_a_hexagon_with_the_mouse(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["slot"].trigger()
    mouse.click(-35, 32)
    mouse.click(-20, 32)
    mouse.move(-20, 36)
    assert editor.tool.preview()
    mouse.click(-20, 36)
    assert len(editor.ws.sketch.arcs) == 2 and _profiles(editor) == 1
    assert editor.tool_name == "slot"  # drawing tools stay active for the next slot
    editor.tool_actions["polygon"].trigger()
    editor.set_tool_option("sides", 6)
    mouse.click(-12, 16)
    mouse.click(-7, 16)
    assert _profiles(editor) == 2
    assert editor.dof_label.text()  # the status bar is alive


def test_trim_a_rectangle_and_a_circle_into_one_profile(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(-38, -8)
    mouse.click(-14, -28)
    editor.tool_actions["circle"].trigger()
    mouse.click(-16, -18)
    mouse.click(-9, -18)
    editor.tool_actions["trim"].trigger()
    mouse.click(-14, -18)  # the part of the right edge inside the circle
    mouse.click(-23, -18)  # the part of the circle inside the rectangle
    sketch = editor.ws.sketch
    assert len(sketch.arcs) == 1 and len(sketch.circles) == 0 and len(sketch.lines) == 5
    assert _profiles(editor) == 1
    editor.undo()
    assert len(editor.ws.sketch.circles) == 1 and not editor.ws.sketch.arcs  # one step back: the circle is whole again


def test_offset_the_hexagon_three_millimetres_inside(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["polygon"].trigger()
    editor.set_tool_option("sides", 6)
    mouse.click(-12, 16)
    mouse.click(-6, 16)  # a vertex on the +u axis, radius 6
    sketch = editor.ws.sketch
    old_ids = {line.id for line in sketch.lines}
    centre = (-12.0, 16.0)
    editor.tool_actions["offset"].trigger()
    editor.set_tool_option("distance", 3.0)
    first = sketch.lines[0]
    (x1, y1), (x2, y2) = ops.xy(sketch, first.p1), ops.xy(sketch, first.p2)
    mouse.click((x1 + x2) / 2, (y1 + y2) / 2)  # an edge: the whole chain is taken
    mouse.click(*centre)  # the side: inside
    assert len(sketch.lines) == 12
    inner = [line for line in sketch.lines if line.id not in old_ids]
    assert len(inner) == 6
    outer = {pid for line in sketch.lines if line.id in old_ids for pid in (line.p1, line.p2)}
    centre = (
        sum(ops.xy(sketch, p)[0] for p in outer) / len(outer),
        sum(ops.xy(sketch, p)[1] for p in outer) / len(outer),
    )
    radius = math.dist(centre, ops.xy(sketch, sketch.lines[0].p1))  # the drawn hexagon, pixel-quantised
    for line in inner:
        for pid in (line.p1, line.p2):
            assert math.dist(centre, ops.xy(sketch, pid)) == pytest.approx(radius - 3 / math.cos(math.radians(30)), abs=0.02)
    assert _type_count(editor, "distance") == 1 and _type_count(editor, "parallel") >= 6


def test_fillet_two_corners_with_the_mouse(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(14, -8)
    mouse.click(38, -28)
    editor.tool_actions["fillet_sketch"].trigger()
    editor.set_tool_option("radius", 4.0)
    mouse.click(14, -8)
    mouse.click(38, -8)
    assert len(editor.ws.sketch.arcs) == 2 and _profiles(editor) == 1
    assert _type_count(editor, "tangent") == 4 and _type_count(editor, "radius") >= 1


def test_mirror_a_selection_about_a_centerline_and_pattern_a_circle(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["slot"].trigger()
    mouse.click(-35, 32)
    mouse.click(-20, 32)
    mouse.click(-20, 36)
    editor.tool_actions["centerline"].trigger()
    mouse.click(0, -40)
    mouse.click(0, 40)
    center_line = next(
        line for line in editor.ws.sketch.lines
        if line.construction and ops.xy(editor.ws.sketch, line.p1)[0] == pytest.approx(0, abs=0.2)
    )
    editor.tool_actions["select"].trigger()
    mouse.drag((-40, 24), (-12, 40))  # window select: the slot only
    assert editor.ws.selected_entities() and center_line.id not in editor.ws.selection
    mouse.click(0, 10, CTRL)  # add the centerline
    assert center_line.id in editor.ws.selection
    # the slot brought its own construction line; only one axis may be preselected
    for line in editor.ws.sketch.lines:
        if line.construction and line.id != center_line.id:
            editor.ws.selection.remove(line.id)
    before = len(editor.ws.sketch.arcs)
    editor.tool_actions["mirror_sketch"].trigger()  # preselected: applied at once
    assert len(editor.ws.sketch.arcs) == before * 2
    assert _type_count(editor, "symmetric") >= 1
    assert editor.tool_name == "select"
    # a circle patterned five times about the origin
    editor.tool_actions["circle"].trigger()
    mouse.click(10, 0)
    mouse.click(11.5, 0)
    circles = len(editor.ws.sketch.circles)
    editor.tool_actions["pattern_circular_sketch"].trigger()
    mouse.click(11.5, 0)
    editor.set_tool_option("count", 5)
    editor.panel.action_buttons["apply"].click()
    assert len(editor.ws.sketch.circles) == circles + 4


def test_convert_face_edges_then_extrude(window, qapp):
    sketch_id = add_sketch(window.controller)
    add_extrude(window.controller, sketch_id, 10)
    _pump(qapp)
    face = next(f for f in list_faces(window.controller.part.shape) if f.normal and abs(f.normal[2] - 1) < 1e-6)
    window.picker.click(Pick("face", face.index))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active
    editor.tool_actions["convert_entities"].trigger()
    assert "face" in editor.panel.action_buttons
    editor.panel.action_buttons["face"].click()
    editor.panel.action_buttons["apply"].click()
    assert len(editor.ws.sketch.lines) == 4
    assert _profiles(editor) == 1
    editor.confirm_action.trigger()
    assert not editor.active
    new_sketch = window.controller.part.features[-1]
    assert new_sketch.type == "sketch"
    volume_before = _volume(window)
    add_extrude(window.controller, new_sketch.id, 5)
    assert _volume(window) == pytest.approx(volume_before + 40 * 30 * 5, rel=1e-6)


def _volume(window) -> float:
    from shincad.kernel.volume import measure_volume

    return measure_volume(window.controller.part.shape).value


def test_a_narrow_window_drops_the_text_and_shrinks_icons_instead_of_scrolling(window, qapp):
    from PySide6.QtWidgets import QScrollArea

    manager = window.command_manager
    assert not manager.findChildren(QScrollArea)  # never a horizontal scroll bar
    window.resize(1920, 900)
    _pump(qapp, 6)
    assert all(manager.mode_of(tab) == (True, 32) for tab in manager.tab_names())  # text under big icons
    for width in (1280, 1000, 800):
        window.resize(width, 700)
        _pump(qapp, 6)
        assert window.width() == width
        for tab in manager.tab_names():
            manager.set_current_tab(tab)
            _pump(qapp, 2)
            buttons = manager.buttons(tab)
            assert buttons
            right = max(b.mapTo(manager, b.rect().bottomRight()).x() for b in buttons if b.isVisible())
            assert right <= manager.width(), (width, tab, right)
    window.resize(1280, 800)
    _pump(qapp, 6)
    text, size = manager.mode_of("草圖")
    assert size >= 26 or not text  # all 草圖 buttons fit at 1280: the text went first
    window.resize(800, 700)
    _pump(qapp, 6)
    assert manager.mode_of("草圖")[1] < 32  # then the icons get smaller
