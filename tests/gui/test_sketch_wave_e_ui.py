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
from shincad.gui.main_window import (  # noqa: E402
    PROPS_DOCK_WIDTH,
    PROPS_MIN_WIDTH,
    TREE_DOCK_WIDTH,
    TREE_MIN_WIDTH,
    MainWindow,
)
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


# -- layout: docks ----------------------------------------------------------------------------------


def test_docks_have_sensible_default_and_minimum_widths(window):
    assert window.feature_tree.minimumWidth() == TREE_MIN_WIDTH
    assert window.props_tabs.minimumWidth() == PROPS_MIN_WIDTH
    assert window.tree_dock.width() >= TREE_MIN_WIDTH
    assert window.props_dock.width() >= PROPS_MIN_WIDTH
    # the defaults were applied (the layout may give or take a few pixels)
    assert window.tree_dock.width() == pytest.approx(TREE_DOCK_WIDTH, abs=40)
    assert window.props_dock.width() == pytest.approx(PROPS_DOCK_WIDTH, abs=40)


def test_dock_layout_is_remembered_between_runs(qapp, monkeypatch, settings_path):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    first = MainWindow(_settings(settings_path))
    first.show()
    _pump(qapp, 5)
    first.resizeDocks([first.props_dock], [PROPS_DOCK_WIDTH + 120], Qt.Orientation.Horizontal)
    _pump(qapp, 5)
    width = first.props_dock.width()
    assert width > PROPS_DOCK_WIDTH + 60
    first.sketch_editor.shutdown()
    first.close()
    _pump(qapp)
    assert _settings(settings_path).value("window/state") is not None

    second = MainWindow(_settings(settings_path))
    second.show()
    _pump(qapp, 8)
    try:
        assert second.props_dock.width() == pytest.approx(width, abs=30)
    finally:
        second.sketch_editor.shutdown()
        second.close()
        _pump(qapp)


def test_a_damaged_layout_setting_does_not_stop_the_window(qapp, monkeypatch, settings_path):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    settings = _settings(settings_path)
    settings.setValue("window/state", "not a layout")
    settings.setValue("window/geometry", "nor this")
    settings.sync()
    win = MainWindow(_settings(settings_path))
    win.show()
    _pump(qapp, 4)
    try:
        assert win.tree_dock.isVisible() and win.props_dock.isVisible()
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


def test_feature_tab_groups_boss_and_cut_and_the_patterns(window):
    manager = window.command_manager
    for first, second in (
        (window.extrude_boss_action, window.extrude_cut_action),
        (window.revolve_boss_action, window.revolve_cut_action),
        (window.sweep_boss_action, window.sweep_cut_action),
        (window.loft_boss_action, window.loft_cut_action),
        (window.fillet_action, window.chamfer_action),
    ):
        group = manager.group_of(first)
        assert group is not None and group.actions == (first, second)
        assert manager.button_for(second) is manager.button_for(first)
    pattern = manager.group_of(window.linear_pattern_action)
    assert pattern.actions == (window.linear_pattern_action, window.circular_pattern_action, window.mirror_action)
    # a command that is alone has a plain button
    assert manager.group_of(window.hole_action) is None
    assert manager.button_for(window.hole_action).defaultAction() is window.hole_action
    texts = [a.text() for a in manager.actions_in("特徵")]
    assert len(texts) == len(set(texts)) and "伸長除料" in texts and "鏡射…" in texts


def test_group_button_has_a_menu_and_remembers_the_last_choice(window, qapp):
    manager = window.command_manager
    button = manager.button_for(window.extrude_boss_action)
    assert button.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    assert button.defaultAction() is window.extrude_boss_action
    menu = button.menu()
    assert [a for a in menu.actions()] == [window.extrude_boss_action, window.extrude_cut_action]
    menu.triggered.emit(window.extrude_cut_action)
    assert button.defaultAction() is window.extrude_cut_action
    assert button.toolTip()  # the member's tooltip, not empty


def test_sketch_tab_has_drop_downs_for_the_tool_families(window, mouse):
    _start(window)
    editor = window.sketch_editor
    manager = window.command_manager
    families = (
        ("line", "centerline"),
        ("rectangle", "center_rectangle", "rect_3pt", "parallelogram"),
        ("arc", "arc_3pt", "arc_tangent"),
        ("trim", "extend"),
        ("fillet_sketch", "chamfer_sketch"),
        ("move_entities", "copy_entities", "rotate_entities", "scale_entities"),
    )
    for names in families:
        group = manager.group_of(editor.tool_actions[names[0]])
        assert group is not None, names
        assert tuple(group.actions) == tuple(editor.tool_actions[n] for n in names)
        assert manager.button_for(editor.tool_actions[names[-1]]) is manager.button_for(editor.tool_actions[names[0]])
    in_tab = manager.actions_in("草圖")
    for name, action in editor.tool_actions.items():
        assert action in in_tab, name
    for single in ("slot", "polygon", "point", "offset", "mirror_sketch", "convert_entities"):
        assert manager.group_of(editor.tool_actions[single]) is None
    # grid and snap share a drop-down, relations has its own button
    assert manager.group_of(editor.grid_action).actions == (editor.grid_action, editor.grid_snap_action)
    assert manager.button_for(editor.relations_action).defaultAction() is editor.relations_action


def test_every_group_button_shows_name_and_description(window):
    manager = window.command_manager
    for tab in ("特徵",):
        for button in manager.buttons(tab):
            tip = button.defaultAction().toolTip()
            assert tip and not button.defaultAction().icon().isNull()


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


def test_a_wide_command_page_scrolls_instead_of_widening_the_window(window, qapp):
    from PySide6.QtGui import QWheelEvent

    window.resize(1000, 700)
    _pump(qapp, 6)
    assert window.width() == 1000
    _start(window)
    _pump(qapp, 4)
    assert window.width() == 1000
    page = window.command_manager.tabs.currentWidget()
    bar = page.horizontalScrollBar()
    assert bar.maximum() > 0 and bar.value() == 0
    local = QPointF(20, 20)
    event = QWheelEvent(
        local, page.viewport().mapToGlobal(local.toPoint()), QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
    )
    QApplication.sendEvent(page.viewport(), event)  # what a wheel over the page delivers
    assert bar.value() > 0
