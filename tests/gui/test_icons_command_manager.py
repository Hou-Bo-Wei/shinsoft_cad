"""Wave B: icon set, command manager, confirmation corner, in-view glyphs, inline value box."""

from __future__ import annotations

import sys
import xml.dom.minidom
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui, icons  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.sketch import dimensioning  # noqa: E402
from shincad.gui.sketch.editor import TOOL_INFO  # noqa: E402
from shincad.gui.sketch.inline_edit import InlineValueBox  # noqa: E402
from shincad.sketch.model import CONSTRAINT_SPECS  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "shincad.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def window(qapp, monkeypatch, settings):
    win = MainWindow(settings)
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


# -- the icon set -------------------------------------------------------------------------------------


REQUIRED = (
    set(TOOL_INFO)
    | set(CONSTRAINT_SPECS)
    | {
        "construction", "delete", "undo", "redo", "confirm", "cancel", "sketch", "sketch_exit",
        "extrude_boss", "extrude_cut", "ref_plane", "ref_axis", "plane_top", "plane_front", "plane_right",
        "origin", "part", "status_error", "status_suppressed", "concentric",
        "new", "open", "save", "save_as", "export", "fit_all", "iso_view",
        "rebuild", "options", "zoom_box", "previous_view", "view_orientation", "normal_to", "display_style",
        "style_shaded_edges", "style_shaded", "style_hidden_removed", "style_hidden_visible", "style_wireframe",
        "hide_show", "measure", "mass_props", "edit_sketch", "edit_feature", "add_constraint", "task_pane",
    }
)


def test_every_needed_icon_exists_and_is_valid_svg():
    shipped = set(icons.available_icons())
    assert REQUIRED <= shipped, sorted(REQUIRED - shipped)
    for name in shipped:
        path = icons.icon_path(name)
        xml.dom.minidom.parse(str(path))  # well-formed
        assert not icons.icon(name).isNull(), name


def test_icons_are_cached_and_have_a_greyed_disabled_look(qapp):
    assert icons.icon("line") is icons.icon("line")
    normal = icons.icon("line").pixmap(32, QIcon.Mode.Normal).toImage()
    disabled = icons.icon("line").pixmap(32, QIcon.Mode.Disabled).toImage()
    assert normal != disabled
    # no colour left: every opaque disabled pixel is grey
    for x in range(0, 32, 3):
        for y in range(0, 32, 3):
            colour = disabled.pixelColor(x, y)
            if colour.alpha() > 0:
                assert colour.red() == colour.green() == colour.blue()
    assert icons.icon("no_such_icon").isNull()


def test_the_loader_also_finds_a_frozen_bundle_path(tmp_path, monkeypatch):
    bundle = tmp_path / "shincad" / "gui" / "icons"
    bundle.mkdir(parents=True)
    (bundle / "only_in_bundle.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32"/></svg>',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert icons.icon_path("only_in_bundle") == bundle / "only_in_bundle.svg"
    assert icons.icon_path("line") is not None  # the source tree still works


def test_the_pyinstaller_spec_ships_the_icons_and_qtsvg():
    spec = (ROOT / "packaging" / "shincad.spec").read_text(encoding="utf-8")
    assert "gui" in spec and "icons" in spec and "*.svg" in spec and "shincad/gui/icons" in spec
    assert "PySide6.QtSvg" in spec


# -- command manager ----------------------------------------------------------------------------------


def test_tabs_hold_big_buttons_with_the_name_under_the_icon_and_descriptive_tooltips(window):
    manager = window.command_manager
    names = manager.tab_names()
    assert [t for t in names if t in ("特徵", "草圖", "鈑金", "評估", "直接編輯")] == ["特徵", "草圖", "鈑金", "評估", "直接編輯"]
    assert "曲面" in names  # Wave AD
    assert manager.current_tab() == "特徵"
    assert manager.tabs.tabPosition() == manager.tabs.TabPosition.South  # tabs below the button row
    window.resize(1920, 900)
    _pump(QApplication.instance(), 6)
    for tab in manager.tab_names():
        text, size = manager.mode_of(tab)
        assert text and size == 32  # SolidWorks' default: large buttons with text
        buttons = manager.buttons(tab)
        assert buttons
        for button in buttons:
            assert not button.icon().isNull() and button.text()
            assert button.toolButtonStyle() in (
                Qt.ToolButtonStyle.ToolButtonTextUnderIcon, Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            )
            assert "\n" in button.toolTip()  # name + description
            action = button.defaultAction()
            if action is not None:
                assert action.text() in button.toolTip()
    assert window.command_manager.button_for(window.undo_action) is None  # 復原 lives in the quick-access bar
    assert "Ctrl+Z" in window.quick_access.widgetForAction(window.undo_action).toolTip()


def test_entering_a_sketch_switches_to_the_sketch_tab_and_back(window):
    _start(window, "top")
    manager = window.command_manager
    assert manager.current_tab() == "草圖"
    assert manager.button_for(window.sketch_editor.tool_actions["line"]).isEnabled()
    window.sketch_editor.cancel(ask=False)
    assert manager.current_tab() == "特徵"
    assert not manager.button_for(window.sketch_editor.tool_actions["line"]).isEnabled()


def test_disabled_buttons_use_the_grey_icon(window):
    action = window.sketch_editor.tool_actions["circle"]
    assert not action.isEnabled()
    button = window.command_manager.button_for(action)
    assert button.icon().pixmap(32, QIcon.Mode.Disabled).toImage() != button.icon().pixmap(32, QIcon.Mode.Normal).toImage()


def test_show_text_is_a_context_menu_option_that_is_remembered(window, settings, qapp):
    manager = window.command_manager
    assert manager.show_text  # the default is large buttons with text
    manager.show_text_action.trigger()  # turn the text off
    assert not manager.show_text
    for tab in manager.tab_names():
        assert not manager.mode_of(tab)[0]
        for button in manager.buttons(tab):
            assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    settings.sync()
    second = MainWindow(settings)
    try:
        assert not second.command_manager.show_text
        assert second.command_manager.buttons("特徵")[0].toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    finally:
        second.close()
    manager.show_text_action.trigger()
    assert manager.show_text and manager.mode_of("特徵")[0]


def test_menus_carry_icons(window):
    for action in (
        window.new_action, window.open_action, window.save_action, window.undo_action, window.redo_action,
        window.sketch_action, window.extrude_boss_action, window.extrude_cut_action,
        window.ref_plane_action, window.ref_axis_action, window.ai_settings_action,
    ):
        assert not action.icon().isNull(), action.text()


# -- tree and panels ----------------------------------------------------------------------------------


def test_feature_tree_items_have_type_icons_and_error_overlays(window):
    controller = window.controller
    sketch_id = add_sketch(controller)
    extrude_id = add_extrude(controller, sketch_id)
    cut_id = add_extrude(controller, sketch_id, mode="cut")
    tree = window.feature_tree
    root = tree.topLevelItem(0)
    assert not root.icon(0).isNull()
    for index in range(root.childCount()):
        assert not root.child(index).icon(0).isNull(), root.child(index).text(0)
    names = {tree.item_for_feature(f).icon(0).cacheKey() for f in (sketch_id, extrude_id, cut_id)}
    assert len(names) == 3  # sketch, 伸長填料 and 伸長除料 look different
    controller.execute("feature_edit", {"part_id": controller.part_id, "feature_id": extrude_id, "params": {"depth": -5}})
    _pump(QApplication.instance(), 3)
    failed = [f for f in (extrude_id, cut_id) if controller.part.statuses[f].state == "error"]
    assert failed
    assert tree.item_for_feature(failed[0]).icon(0).cacheKey() != icons.icon("extrude_boss").cacheKey()


def test_property_panel_header_has_the_feature_icon_and_confirm_buttons(window):
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    panel = window.property_panel
    assert panel.icon_label.isHidden()
    window.extrude_boss_action.trigger()
    assert not panel.icon_label.isHidden() and not panel.icon_label.pixmap().isNull()
    assert not panel.apply_button.icon().isNull() and not panel.cancel_button.icon().isNull()
    panel.cancel_button.click()
    assert panel.icon_label.isHidden()


def test_constraint_list_items_have_icons(window, qapp):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    ws.add_line((0, 0), (20, 10))
    ws.selection = [ws.sketch.lines[0].id]
    editor.refresh()
    items = [editor.panel.list.item(i) for i in range(editor.panel.list.count())]
    assert items and all(not item.icon().isNull() for item in items)


# -- confirmation corner ----------------------------------------------------------------------------------


def test_confirmation_corner_confirms_and_cancels_a_sketch(window, qapp):
    corner = window.confirmation_corner
    assert not corner.isVisible()
    _start(window, "top")
    _pump(qapp)
    assert corner.isVisible()
    viewport = window.viewport
    assert corner.geometry().right() <= viewport.width() and corner.geometry().top() < 40  # top-right
    ws = window.sketch_editor.ws
    ws.add_rectangle((0, 0), (30, 20))
    corner.confirm_button.click()
    _pump(qapp)
    assert not window.sketch_editor.active and not corner.isVisible()
    assert [f.type for f in window.controller.part.features] == ["sketch"]
    _start(window, "front")
    window.sketch_editor.ws.add_rectangle((0, 0), (5, 5))
    corner.cancel_button.click()  # the discard question is answered yes by the fixture
    _pump(qapp)
    assert not window.sketch_editor.active and len(window.controller.part.features) == 1


def test_confirmation_corner_follows_the_feature_form(window, qapp):
    corner = window.confirmation_corner
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    window.extrude_boss_action.trigger()
    _pump(qapp)
    assert corner.isVisible()
    corner.confirm_button.click()
    _pump(qapp)
    assert [f.type for f in window.controller.part.features] == ["sketch", "extrude"]
    assert not corner.isVisible()
    window.extrude_cut_action.trigger()  # no sketch selected now: nothing opens
    window.feature_tree.select_feature(sketch_id)
    window.extrude_cut_action.trigger()
    _pump(qapp)
    assert corner.isVisible()
    corner.cancel_button.click()
    _pump(qapp)
    assert not corner.isVisible() and len(window.controller.part.features) == 2


# -- in-view glyphs ---------------------------------------------------------------------------------------------


def test_constraints_are_drawn_as_icon_sprites_not_letters(window, qapp):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    a = ws.add_line((0, 0), (30, 5))
    b = ws.add_line((5, 20), (35, 26))
    ws.add_constraint("parallel", (a, b))
    ws.add_constraint("horizontal", (ws.sketch.get(a).p1, ws.sketch.get(a).p2))
    ws.selection = []
    editor.refresh()
    sprites = [s for s in editor.renderer._sprites if s.actor.GetVisibility()]
    assert len(sprites) == 2
    assert {s._shown[0] for s in sprites} == {"parallel", "horizontal"}
    assert all(s.actor.GetTexture() is not None for s in sprites)
    texture = sprites[0].actor.GetTexture()
    image = texture.GetInput()
    assert image.GetDimensions()[:2] == (48, 48) and image.GetNumberOfScalarComponents() == 4
    # a selected glyph gets the highlighted plate (a different texture)
    cid = ws.sketch.constraints[0].id
    ws.selection = [cid]
    editor.refresh()
    assert any(s._shown[1] == "selected" for s in editor.renderer._sprites if s.actor.GetVisibility())
    for text in editor.renderer._labels:  # no ASCII constraint labels
        assert not text.GetVisibility() or text.GetInput() not in ("H", "//", "V", "C", "F")
    assert editor.window.statusBar() is not None


def test_a_conflicting_constraint_glyph_is_drawn_red(window):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    line = ws.add_line((0, 0), (30, 5))
    p1, p2 = ws.sketch.get(line).p1, ws.sketch.get(line).p2
    ws.sketch.add_constraint("horizontal", [p1, p2])
    ws.sketch.add_constraint("fixed", [p1])
    ws.sketch.add_constraint("fixed", [p2])
    ws.solve(apply=False)
    editor.refresh()
    assert not ws.solve_ok
    assert any(s._shown[1] == "conflict" for s in editor.renderer._sprites if s.actor.GetVisibility())
    assert p1 and p2


# -- the inline value box ------------------------------------------------------------------------------------------


def _box(value=25.0, dim_type="distance", evaluate=None, existing=False):
    spec = dimensioning.DimensionSpec(dim_type, ("a", "b"), value, (0.0, 0.0))
    return InlineValueBox(spec, existing, evaluate or float)


def test_inline_box_prefills_selects_and_applies_with_enter(qapp):
    box = _box(25.5)
    box.show()
    assert box.edit.text() == "25.5" and box.edit.selectedText() == "25.5"
    assert box.title.text() == "修改尺寸"
    box.edit.setText("40")
    box.edit.returnPressed.emit()
    assert box.answer() == 40.0
    box.deleteLater()


def test_inline_box_cancel_and_bad_input(qapp):
    box = _box(10)
    box.edit.setText("abc")
    box.apply()
    assert box.answer() is None and not box.error_label.isHidden() or box.error_label.text()
    box.reject()
    assert box.answer() is None
    box.deleteLater()


def test_inline_box_uses_the_editors_expression_evaluator(window):
    editor = window.sketch_editor
    window.controller.execute(
        "param_set", {"part_id": window.controller.part_id, "name": "width", "value": 30}
    )
    assert editor._evaluate_number("width*2") == 60.0
    assert editor._evaluate_number(" 12.5 ") == 12.5
    with pytest.raises(ValueError):
        editor._evaluate_number("nonsense(")
    with pytest.raises(ValueError):
        editor._evaluate_number("")


def test_inline_box_can_switch_between_radius_and_diameter(qapp):
    box = _box(10.0, "diameter")
    assert box.switch_button is not None and "半徑" in box.switch_button.text()
    box.switch_button.click()
    assert box.dim_type == "radius" and box.edit.text() == "5"
    box.edit.setText("7")
    box.apply()
    assert box.answer() == (7.0, "radius")
    plain = _box(10.0, "distance")
    assert plain.switch_button is None
    box.deleteLater()
    plain.deleteLater()
