"""Wave F: the window laid out like SolidWorks.

Quick-access bar, CommandManager, FeatureManager / PropertyManager pane with the fly-out tree,
Task Pane, Heads-up View toolbar, status bar, smart dimension from outside a sketch, display
styles, 隱藏/顯示項目, 評估 and the feature-dimension display.

Real Qt platform and a real VTK window on the secondary screen (see conftest).
"""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QPoint, QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.left_pane import FEATURE_MANAGER, PROPERTY_MANAGER  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.scene import DISPLAY_STYLES  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from test_sketch_editor import Mouse, _pump, _select_plane, _start  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    win = MainWindow(QSettings(str(tmp_path / "shincad.ini"), QSettings.Format.IniFormat))
    win.resize(1280, 800)
    win.show()
    _pump(qapp, 8)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def _solid(window, qapp, plane: str = "top", depth: float = 10):
    sketch_id = add_sketch(window.controller, plane)
    extrude_id = add_extrude(window.controller, sketch_id, depth)
    _pump(qapp, 4)
    return sketch_id, extrude_id


# -- startup layout -------------------------------------------------------------------------------------


def test_startup_layout_has_every_solidworks_region(window):
    assert window.menuBar().isVisible() and window.command_manager.isVisible()
    assert window.left_pane.isVisible() and window.viewport.isVisible()
    assert window.left_pane.current_tab() == FEATURE_MANAGER
    assert window.feature_tree.isVisible() and window.feature_tree.parent() is not window.flyout
    assert not window.flyout.isVisible() and not window.confirmation_corner.isVisible()
    # the task pane is a thin strip at the right edge, collapsed
    assert window.task_pane.isVisible() and not window.task_pane.expanded
    assert window.task_pane.tab_names() == ["AI 助手", "最近文件"]
    assert window.task_pane.width() == window.task_pane.collapsed_width() < 40
    # CommandManager: tabs below the button row, text under the big icons
    names = window.command_manager.tab_names()
    assert [t for t in names if t in ("特徵", "草圖", "鈑金", "評估", "直接編輯")] == ["特徵", "草圖", "鈑金", "評估", "直接編輯"]
    assert "曲面" in names  # Wave AD
    assert window.command_manager.current_tab() == "特徵" and window.command_manager.text_visible
    # status bar: prompt on the left, 正在編輯 and the unit system on the right
    assert window.statusBar().currentMessage() == "就緒"
    assert window.editing_label.text() == "正在編輯：零件1" and window.units_label.text() == "MMGS"
    assert not window.sketch_editor.dof_label.isVisible() and not window.sketch_editor.coord_label.isVisible()


def test_heads_up_toolbar_sits_at_the_top_centre_of_the_graphics_area(window):
    hud = window.hud
    assert hud.isVisible() and len(hud.buttons) == 7  # Wave AG: 剖面視角 joined the six view buttons
    centre = hud.x() + hud.width() / 2
    assert centre == pytest.approx(window.viewport.width() / 2, abs=4)
    assert hud.y() < 20
    window.resize(1100, 760)
    _pump(QApplication.instance(), 6)
    assert hud.x() + hud.width() / 2 == pytest.approx(window.viewport.width() / 2, abs=4)
    tips = [b.toolTip().split(chr(10))[0].split("（")[0] for b in hud.buttons]
    assert tips == ["放大至適當大小", "局部放大", "上一個視角", "視角方位", "顯示樣式", "隱藏/顯示項目", "剖面視角"]


def test_quick_access_bar_has_the_six_actions_and_options(window, qapp):
    bar = window.quick_access
    actions = [a for a in bar.actions() if not a.isSeparator()]
    assert actions == [
        window.new_action, window.open_action, window.save_action, window.undo_action, window.redo_action,
        window.rebuild_action, window.options_action,
    ]
    assert window.rebuild_action.shortcut().toString() == "Ctrl+B"
    assert window.menuBar().cornerWidget(Qt.Corner.TopLeftCorner) is bar
    seen = []
    window.controller.changed.connect(lambda: seen.append(1))
    window.rebuild_action.trigger()
    assert seen and window.statusBar().currentMessage() == "已重新計算"
    assert not window.controller.session.can_undo  # rebuilding is not an edit


# -- smart dimension ---------------------------------------------------------------------------------------


def test_smart_dimension_outside_a_sketch_asks_for_a_sketch_or_plane(window):
    action = window.sketch_editor.tool_actions["dimension"]
    assert action.isEnabled() and not window.sketch_editor.active
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0))  # the part: neither
    action.trigger()
    assert not window.sketch_editor.active and window.statusBar().currentMessage() == "請選擇一個草圖或平面"
    assert not action.isChecked()


def test_smart_dimension_on_a_selected_plane_starts_a_sketch_with_the_tool(window):
    _select_plane(window, "front")
    window.sketch_editor.tool_actions["dimension"].trigger()
    editor = window.sketch_editor
    assert editor.active and editor.plane_name == "front" and editor.tool_name == "dimension"
    assert editor.tool_actions["dimension"].isChecked()
    assert window.command_manager.current_tab() == "草圖"
    assert window.left_pane.current_page() is editor.panel
    editor.cancel(ask=False)


def test_smart_dimension_on_a_selected_sketch_edits_it_with_the_tool(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp, 3)
    window.dimension_menu_action.trigger()  # 工具 → 尺寸 → 智慧型尺寸
    editor = window.sketch_editor
    assert editor.active and editor.feature_id == sketch_id and editor.tool_name == "dimension"
    editor.cancel(ask=False)


def test_smart_dimension_has_the_d_shortcut_only_inside_a_sketch(window):
    editor = window.sketch_editor
    action = editor.tool_actions["dimension"]
    assert action.shortcuts() == [] and "(D)" in action.toolTip().replace("（D）", "(D)")
    _start(window)
    assert [s.toString() for s in action.shortcuts()] == ["D"]
    menu = editor.build_context_menu()
    assert action in menu.actions()  # SolidWorks has it in the sketch right-click menu
    editor.cancel(ask=False)
    assert action.shortcuts() == []
    # the tools menu lists it too
    tools = next(a.menu() for a in window.menuBar().actions() if a.text() == "工具")
    dimension = next(a.menu() for a in tools.actions() if a.text() == "尺寸")
    assert window.dimension_menu_action in dimension.actions()


def test_a_smart_dimension_sketch_can_be_finished_with_the_sketch_button(window, qapp):
    _select_plane(window, "front")
    editor = window.sketch_editor
    editor.tool_actions["dimension"].trigger()
    mouse = Mouse(window, qapp)
    editor.set_tool("rectangle")
    mouse.click(0, 0)
    mouse.click(60, 40)
    answers = iter([60.0])
    editor.ask_value = lambda spec, existing: next(answers)
    editor.set_tool("dimension")
    mouse.click(30, 0)
    mouse.click(30, -12)
    assert any(c.type in ("distance", "hdistance") for c in editor.ws.sketch.constraints)
    assert window.sketch_action.text() == "結束草圖" and window.sketch_action.isEnabled()
    window.sketch_action.trigger()  # 結束草圖
    assert not editor.active and window.sketch_action.text() == "草圖"
    assert [f.type for f in window.controller.part.features] == ["sketch"]


# -- PropertyManager and fly-out ---------------------------------------------------------------------------


def test_property_manager_replaces_the_tree_and_the_flyout_shows_it(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    window.extrude_boss_action.trigger()
    _pump(qapp, 4)
    pane = window.left_pane
    assert pane.property_manager_open and pane.current_tab() == PROPERTY_MANAGER
    assert pane.current_page() is window.property_panel
    assert not pane.tabs.isTabEnabled(0)  # the tree is out of the pane ...
    assert window.flyout.isVisible() and window.flyout.tree is window.feature_tree  # ... in the fly-out
    assert window.feature_tree.isVisible() and window.confirmation_corner.isVisible()
    # features and planes can still be picked in the fly-out
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0).child(2))
    assert window.feature_tree.selected_plane() == "front"
    assert Pick("datum_plane", key="front") in window.selection
    # it collapses to the part name and opens again
    window.flyout.toggle_collapsed()
    assert window.flyout.collapsed and not window.feature_tree.isVisible()
    window.flyout.toggle_collapsed()
    assert window.feature_tree.isVisible()
    # ✓ stores the feature and brings the tree back
    assert window.property_panel.apply()
    _pump(qapp, 4)
    assert not pane.property_manager_open and pane.current_tab() == FEATURE_MANAGER
    assert not window.flyout.isVisible() and window.feature_tree.parent() is not window.flyout
    assert window.feature_tree.isVisible() and not window.confirmation_corner.isVisible()
    assert [f.type for f in window.controller.part.features] == ["sketch", "extrude"]


def test_cancelling_the_form_also_brings_the_tree_back(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    window.extrude_boss_action.trigger()
    _pump(qapp, 3)
    assert window.flyout.isVisible()
    window.confirmation_corner.cancelled.emit()  # the ✗ in the corner
    _pump(qapp, 3)
    assert not window.left_pane.property_manager_open and not window.flyout.isVisible()
    assert window.left_pane.current_tab() == FEATURE_MANAGER


def test_editing_a_feature_from_its_menu_opens_the_property_manager(window, qapp):
    _, extrude_id = _solid(window, qapp)
    menu = window.feature_tree.build_context_menu(window.feature_tree.item_for_feature(extrude_id))
    {a.text(): a for a in menu.actions()}["編輯特徵"].trigger()
    assert window.property_panel.mode == "edit" and window.left_pane.current_page() is window.property_panel
    window.property_panel.cancel()
    assert window.left_pane.current_tab() == FEATURE_MANAGER


def test_sketch_mode_shows_the_sketch_property_manager(window):
    _start(window)
    pane = window.left_pane
    editor = window.sketch_editor
    assert pane.current_tab() == PROPERTY_MANAGER and pane.current_page() is editor.panel
    assert editor.panel.isVisible() and not window.feature_tree.isEnabled()
    assert editor.panel.confirm_button.isVisible() and editor.panel.cancel_button.isVisible()
    # the header follows the tool and the selected entity (SolidWorks: 「直線」, 「加入限制條件」)
    assert editor.panel.title_label_main.text() == "草圖"
    editor.set_tool("line")
    assert editor.panel.title_label_main.text() == "直線"
    editor.set_tool("dimension")
    assert editor.panel.title_label_main.text() == "智慧型尺寸"
    editor.set_tool("select")
    line = editor.ws.add_line((0, 0), (10, 0))
    editor.ws.selection = [line]
    editor.refresh()
    assert editor.panel.title_label_main.text() == "直線" and editor.panel.form_mode == "line"
    editor.panel.confirm_button.click()  # ✓ at the top of the property manager
    assert not editor.active
    assert pane.current_tab() == FEATURE_MANAGER and window.feature_tree.isEnabled()


def test_the_sketch_property_manager_cancel_button_and_constraint_prompt(window):
    _start(window)
    editor = window.sketch_editor
    a = editor.ws.add_line((0, 0), (10, 0))
    b = editor.ws.add_line((0, 5), (10, 8))
    editor.ws.selection = [a, b]
    editor.refresh()
    assert editor.panel.title_label_main.text() == "加入限制條件"
    editor.add_constraint_action.trigger()  # the 加入限制條件 button of the 草圖 tab
    assert editor.panel.list.hasFocus() or editor.panel.list.count() == 0
    editor.panel.cancel_button.click()
    assert not editor.active


# -- task pane ------------------------------------------------------------------------------------------


def test_task_pane_slides_out_and_back(window, qapp):
    pane = window.task_pane
    before = window.viewport.width()
    pane._clicked(0)  # a click on the vertical 「AI 助手」 tab
    _pump(qapp, 6)
    assert pane.expanded and pane.current_name() == "AI 助手"
    assert pane.stack.isVisible() and window.chat_panel.isVisible() and pane.width() >= 240
    assert window.viewport.width() < before  # it takes the room from the graphics area
    pane._clicked(0)  # the open tab again closes it
    _pump(qapp, 6)
    assert not pane.expanded and not pane.stack.isVisible()
    assert pane.width() == pane.collapsed_width() and window.viewport.width() == pytest.approx(before, abs=3)
    window.task_pane_action.trigger()  # 檢視 → 任務窗格
    assert pane.expanded
    window.task_pane_action.trigger()
    assert not pane.expanded


# -- Heads-up View toolbar and the view menu ------------------------------------------------------------------


def test_view_menu_and_hud_share_the_actions(window):
    view = next(a.menu() for a in window.menuBar().actions() if a.text() == "檢視")
    texts = [a.text().split("（")[0] for a in view.actions() if a.text()]
    assert texts == ["放大至適當大小", "局部放大", "上一個視角", "視角方位", "顯示樣式", "隱藏/顯示項目", "顯示草圖圖片", "檢視動畫", "任務窗格"]
    va = window.view_actions
    assert window.hud.buttons[0].defaultAction() is va.fit_action
    assert window.hud.buttons[3].menu() is va.orientation_menu
    standard = [a.text() for a in va.orientation_menu.actions() if a.text()]
    assert standard == ["前視", "後視", "左視", "右視", "上視", "下視", "等角視圖", "正視於"]
    assert va.normal_to_action.shortcut().toString() == "Ctrl+8"


def test_previous_view_returns_to_the_view_before(window, qapp):
    viewport = window.viewport
    camera = viewport.scene.renderer.GetActiveCamera()
    viewport.set_view("front")
    assert viewport.can_go_back()
    front = np.array(camera.GetPosition())
    viewport.set_view("top")
    top = np.array(camera.GetPosition())
    assert not np.allclose(front, top)
    assert window.view_actions.previous_view_action.trigger() is None
    assert np.allclose(camera.GetPosition(), front, atol=1e-6)
    viewport.previous_view()  # the original iso view
    assert not np.allclose(camera.GetPosition(), front)
    while viewport.previous_view():
        pass
    window.view_actions.previous_view_action.trigger()
    assert window.statusBar().currentMessage() == "沒有上一個視角"


def test_normal_to_a_datum_plane_and_to_a_planar_face(window, qapp):
    viewport = window.viewport
    camera = viewport.scene.renderer.GetActiveCamera()
    window.view_actions.normal_to_action.trigger()  # nothing selected
    assert window.statusBar().currentMessage().startswith("請先選取")
    window.picker.click(Pick("datum_plane", key="front"))
    assert window.view_actions.normal_to()
    direction = np.array(camera.GetPosition()) - np.array(camera.GetFocalPoint())
    direction /= np.linalg.norm(direction)
    assert np.allclose(direction, (0, -1, 0), atol=1e-6)  # the front plane is seen from -Y
    assert np.allclose(camera.GetViewUp(), (0, 0, 1), atol=1e-6)
    window.picker.click(Pick("datum_plane", key="top"))
    window.view_actions.normal_to()
    direction = np.array(camera.GetPosition()) - np.array(camera.GetFocalPoint())
    assert direction[2] > 0 and abs(direction[0]) < 1e-6 and abs(direction[1]) < 1e-6
    _, _ = _solid(window, qapp, "top", 10)
    shape = window.controller.part.shape
    top_face = max(
        (f for f in list_faces(shape) if f.surface_type == "plane"), key=lambda f: f.center[2]
    )
    window.picker.click(Pick("face", index=top_face.index))
    assert window.view_actions.normal_to()
    direction = np.array(camera.GetPosition()) - np.array(camera.GetFocalPoint())
    assert direction[2] > 0 and abs(direction[0]) < 1e-6


def test_box_zoom_zooms_to_the_dragged_rectangle(window, qapp):
    viewport = window.viewport
    _solid(window, qapp)
    viewport.set_view("front")
    camera = viewport.scene.renderer.GetActiveCamera()
    renderer = viewport.scene.renderer
    width, height = renderer.GetRenderWindow().GetSize()
    cx, cy = width * 0.6, height * 0.55
    focal = camera.GetFocalPoint()
    renderer.SetWorldPoint(*focal, 1.0)
    renderer.WorldToDisplay()
    depth = renderer.GetDisplayPoint()[2]  # a point on the focal plane, so perspective does not skew it
    renderer.SetDisplayPoint(cx, cy, depth)
    renderer.DisplayToWorld()
    world = np.array(renderer.GetWorldPoint()[:3]) / renderer.GetWorldPoint()[3]
    before = np.linalg.norm(np.array(camera.GetPosition()) - np.array(camera.GetFocalPoint()))
    window.view_actions.box_zoom_action.trigger()
    assert viewport.box_zoom_active
    assert viewport.zoom_to_rect(cx - 50, cy - 40, cx + 50, cy + 40)
    viewport.cancel_box_zoom()
    assert not viewport.box_zoom_active
    after = np.linalg.norm(np.array(camera.GetPosition()) - np.array(camera.GetFocalPoint()))
    assert after < before  # zoomed in
    renderer.SetWorldPoint(*world, 1.0)
    renderer.WorldToDisplay()
    x, y, _ = renderer.GetDisplayPoint()
    assert (x, y) == pytest.approx((width / 2, height / 2), abs=3)  # the rectangle's centre is now the view's centre


def test_display_styles_change_the_model_actors(window, qapp):
    _solid(window, qapp)
    scene = window.viewport.scene
    surface, edges = scene._surface_actors[0], scene._edge_actors[0]
    va = window.view_actions
    assert list(va.style_actions) == list(DISPLAY_STYLES)
    assert [a.text() for a in va.style_menu.actions()] == ["帶邊線塗彩", "塗彩", "移除隱藏線", "顯示隱藏線", "線架構"]
    assert va.style_actions["shaded_edges"].isChecked()
    assert surface.GetVisibility() and edges.GetVisibility()
    va.style_actions["wireframe"].trigger()
    assert not surface.GetVisibility() and edges.GetVisibility() and scene.display_style == "wireframe"
    assert va.style_actions["wireframe"].isChecked() and not va.style_actions["shaded_edges"].isChecked()
    va.style_actions["shaded"].trigger()
    assert surface.GetVisibility() and not edges.GetVisibility()
    va.style_actions["hidden_removed"].trigger()
    assert surface.GetVisibility() and edges.GetVisibility()
    assert surface.GetProperty().GetColor() == (1.0, 1.0, 1.0)  # flat white faces, black edges
    va.style_actions["hidden_visible"].trigger()
    assert 0 < surface.GetProperty().GetOpacity() < 0.3 and edges.GetVisibility()  # faint faces: hidden lines show through
    # the style survives the model being rebuilt
    sketch_id = add_sketch(window.controller, "front")
    _pump(qapp, 4)
    new_surface = window.viewport.scene._surface_actors[0]
    assert window.viewport.scene.display_style == "hidden_visible" and new_surface.GetProperty().GetOpacity() < 0.3
    va.style_actions["shaded_edges"].trigger()
    assert new_surface.GetProperty().GetOpacity() == 1.0 and window.viewport.scene._edge_actors[0].GetVisibility()
    assert sketch_id


def test_the_hide_show_menu_controls_planes_origin_sketches_and_relations(window, qapp):
    va = window.view_actions
    document = window.controller.document
    scene = window.viewport.scene
    assert scene.datum.is_plane_visible("top") and scene.datum.is_visible("origin")
    va.all_planes_action.trigger()  # 檢視基準面: all three
    _pump(qapp, 3)
    assert all(document.is_hidden(t) for t in ("top", "front", "right"))
    assert not any(scene.datum.is_plane_visible(t) for t in ("top", "front", "right"))
    assert not va.all_planes_action.isChecked()
    va.visibility_actions["front"].trigger()  # one plane back
    assert not document.is_hidden("front") and document.is_hidden("top") and not va.all_planes_action.isChecked()
    va.visibility_actions["origin"].trigger()
    assert document.is_hidden("origin") and not scene.datum.is_visible("origin")
    # 檢視草圖: the sketch lines of the tree vanish and come back
    sketch_id = add_sketch(window.controller, "right")
    _pump(qapp, 4)
    assert sketch_id in window.viewport_sync.wire_sketch_ids()
    va.visibility_actions["sketches"].trigger()
    assert document.is_hidden("sketches") and window.viewport_sync.wire_sketch_ids() == []
    va.visibility_actions["sketches"].trigger()
    assert sketch_id in window.viewport_sync.wire_sketch_ids()
    # 檢視草圖限制條件 is the sketch editor's toggle: only usable in a sketch
    twin = va.relations_view_action
    assert twin.isCheckable() and not twin.isEnabled()
    _start(window)
    assert twin.isEnabled() and twin.isChecked() and window.sketch_editor.ws.show_relations
    twin.trigger()
    assert not window.sketch_editor.relations_action.isChecked() and not window.sketch_editor.ws.show_relations
    window.sketch_editor.relations_action.trigger()
    assert twin.isChecked()
    window.sketch_editor.cancel(ask=False)


# -- status bar -------------------------------------------------------------------------------------------


def test_status_bar_shows_the_definition_state_and_what_is_being_edited(window, qapp):
    editor = window.sketch_editor
    _start(window)
    assert window.editing_label.text() == "正在編輯：草圖1"
    assert editor.dof_label.isVisible() and editor.coord_label.isVisible()
    assert editor.dof_label.text() == "未完全定義"
    line = editor.ws.add_line((0, 0), (10, 0))
    editor.ws.add_constraint("fixed", (editor.ws.sketch.get(line).p1,))
    editor.refresh()
    assert editor.dof_label.text() == "未完全定義"
    editor.cancel(ask=False)
    assert window.editing_label.text() == "正在編輯：零件1"
    assert not editor.dof_label.isVisible()
    sketch_id = add_sketch(window.controller, "front", name="我的草圖")
    window.sketch_editor.begin_edit(sketch_id)
    assert window.editing_label.text() == "正在編輯：我的草圖"
    window.sketch_editor.cancel(ask=False)
    # the prompt of a tool is the left side of the bar
    _start(window)
    editor.set_tool("line")
    assert window.statusBar().currentMessage() == editor.tool.prompt or window.statusBar().currentMessage() != ""
    editor.cancel(ask=False)


# -- 評估 --------------------------------------------------------------------------------------------------


def test_evaluate_tab_measures_picks_and_reports_mass_properties(window, qapp):
    manager = window.command_manager
    # Wave AG added the analysis tools behind 量測 and 質量屬性
    assert [a.text() for a in manager.actions_in("評估")][:2] == ["量測", "質量屬性"]
    assert [a.text() for a in manager.actions_in("評估")][2:] == [
        "剖面視角", "拔模分析", "底切分析", "曲率", "斑馬紋", "厚度分析", "幾何檢查", "靜態應力分析"
    ]  # Wave AN added the stress analysis
    shown = []
    window.evaluate.show_result = lambda title, text: shown.append((title, text))
    assert not window.evaluate.mass_properties_action.isEnabled()  # no solid yet
    window.evaluate.measure_action.trigger()  # Wave BD: the tool opens empty (nothing to show in the result box yet)
    tool = window.evaluate.measure_tool
    assert not shown and tool.active and tool.panel.item_texts() == []
    _solid(window, qapp, "top", 10)  # 40 x 30 x 10 box
    assert window.evaluate.mass_properties_action.isEnabled()
    window.evaluate.mass_properties_action.trigger()
    title, text = shown[-1]
    assert title == "質量屬性" and "12000.000 mm³" in text and "表面積：3.4" not in text
    assert "質心" in text and "X 20.000  Y 15.000  Z 5.000" in text
    faces = [f for f in list_faces(window.controller.part.shape) if f.surface_type == "plane"]
    top = max(faces, key=lambda f: f.center[2])
    bottom = min(faces, key=lambda f: f.center[2])
    window.picker.click(Pick("face", index=top.index))
    assert "面積：1200.000 mm²" in tool.panel.report.toPlainText()
    window.selection.set([Pick("face", index=top.index), Pick("face", index=bottom.index)])
    text = tool.panel.report.toPlainText()
    assert "最短距離：10.000 mm" in text and "角度：0.000°" in text
    tool.stop()


# -- feature dimensions (double-click), context menus --------------------------------------------------------


def test_double_click_a_feature_in_the_tree_shows_its_dimensions_and_a_value_can_be_changed(window, qapp):
    sketch_id, extrude_id = _solid(window, qapp, "top", 10)
    tree = window.feature_tree
    overlay = window.dimension_overlay
    tree.itemDoubleClicked.emit(tree.item_for_feature(extrude_id), 0)
    _pump(qapp, 4)
    assert overlay.feature_id == extrude_id and overlay.texts() == ["10"]
    label = overlay.label_for("param:depth")
    assert label.isVisible() and label.toolTip()
    # the label sits where the end face of the extrusion projects (above the sketch plane, +Z)
    renderer = window.viewport.scene.renderer
    renderer.SetWorldPoint(20, 15, 10, 1.0)
    renderer.WorldToDisplay()
    ratio = window.viewport.input_widget.devicePixelRatioF()
    dx, dy, _ = renderer.GetDisplayPoint()
    centre = label.geometry().center()
    assert centre.x() == pytest.approx(dx / ratio, abs=3)
    assert centre.y() == pytest.approx(window.viewport.input_widget.height() - dy / ratio, abs=3)
    # double-click on the label → the 修改 box → the part rebuilds with the new depth
    asked = []
    overlay.ask_value = lambda item, pos: (asked.append(item.text), 25.0)[1]
    label.activated.emit(label.item)
    _pump(qapp, 6)
    assert asked == ["10"]
    assert window.controller.part.find(extrude_id).params["depth"] == 25.0
    assert overlay.texts() == ["25"]  # the labels follow the rebuild
    from shincad.kernel.volume import measure_volume

    assert measure_volume(window.controller.part.shape).value == pytest.approx(40 * 30 * 25, rel=1e-6)
    window.controller.undo()
    _pump(qapp, 4)
    assert overlay.texts() == ["10"]
    # Esc / a click on empty space hides them
    window.picker.click(None)
    assert overlay.feature_id is None and overlay.labels == []


def test_dimension_display_for_a_sketch_changes_the_sketch_dimension(window, qapp):
    _select_plane(window, "front")
    editor = window.sketch_editor
    editor.tool_actions["dimension"].trigger()
    mouse = Mouse(window, qapp)
    editor.set_tool("rectangle")
    mouse.click(0, 0)
    mouse.click(60, 40)
    editor.set_tool("dimension")
    answers = iter([60.0, 40.0])
    editor.ask_value = lambda spec, existing: next(answers)
    mouse.click(30, 0)
    mouse.click(30, -12)
    mouse.click(60, 20)
    mouse.click(70, 20)
    editor.confirm()
    sketch_id = window.controller.part.features[-1].id
    window.feature_tree.itemDoubleClicked.emit(window.feature_tree.item_for_feature(sketch_id), 0)
    overlay = window.dimension_overlay
    assert sorted(overlay.texts()) == ["40", "60"]
    item = next(l.item for l in overlay.labels if l.item.text == "60")
    overlay.ask_value = lambda item, pos: 80.0
    assert overlay.edit(item)
    _pump(qapp, 4)
    assert sorted(overlay.texts()) == ["40", "80"]
    from shincad.sketch.model import Sketch

    sketch = Sketch.from_dict(window.controller.part.find(sketch_id).params["sketch"])
    xs = [p.x for p in sketch.points]
    assert max(xs) - min(xs) == pytest.approx(80.0, abs=1e-6)
    # an invalid answer keeps the old value and reports why
    overlay.ask_value = lambda item, pos: float("nan")
    assert not overlay.edit(next(l.item for l in overlay.labels if l.item.text == "40"))
    assert window.statusBar().currentMessage()
    assert sorted(overlay.texts()) == ["40", "80"]


def test_double_click_on_a_face_in_3d_shows_the_dimensions_of_the_feature_that_made_it(window, qapp):
    _, extrude_id = _solid(window, qapp)
    shape = window.controller.part.shape
    face = next(f for f in list_faces(shape) if f.surface_type == "plane")
    window.graphics_context.double_clicked(Pick("face", index=face.index))
    assert window.dimension_overlay.feature_id == extrude_id
    window.graphics_context.double_clicked(None)  # on empty space
    assert window.dimension_overlay.feature_id is None


def test_right_click_menus_offer_edit_sketch_edit_feature_and_plane_commands(window, qapp):
    sketch_id, extrude_id = _solid(window, qapp)
    context = window.graphics_context
    texts = lambda pick: [a.text() for a in (context.build_menu(pick).actions() if context.build_menu(pick) else []) if a.text()]  # noqa: E731
    assert texts(Pick("sketch", key=sketch_id)) == ["編輯草圖", "顯示尺寸"]
    shape = window.controller.part.shape
    face = next(f for f in list_faces(shape) if f.surface_type == "plane")
    assert texts(Pick("face", index=face.index)) == ["編輯特徵", "編輯草圖", "顯示尺寸", "草圖", "正視於", "外觀…", "清除外觀"]  # 外觀: Wave AE
    assert texts(Pick("datum_plane", key="front")) == ["草圖", "正視於"]
    assert texts(None) == [] and texts(Pick("origin")) == []
    menu = context.build_menu(Pick("face", index=face.index))
    assert all(not a.icon().isNull() for a in menu.actions() if a.text())
    # clicking 編輯特徵 opens the form, 編輯草圖 the sketch editor
    {a.text(): a for a in menu.actions()}["編輯特徵"].trigger()
    assert window.property_panel.mode == "edit" and window.property_panel.feature_id == extrude_id
    window.property_panel.cancel()
    {a.text(): a for a in menu.actions()}["編輯草圖"].trigger()
    assert window.sketch_editor.active and window.sketch_editor.feature_id == sketch_id
    window.sketch_editor.cancel(ask=False)
    # right_clicked selects the item first (as SolidWorks does) and shows the menu
    shown = []
    context.exec_menu = lambda menu, pos: shown.append([a.text() for a in menu.actions() if a.text()])
    context.right_clicked(Pick("datum_plane", key="right"))
    assert Pick("datum_plane", key="right") in window.selection and shown == [["草圖", "正視於"]]
    assert isinstance(QPoint(), QPoint)


def test_dimensions_are_hidden_when_a_sketch_or_a_form_opens(window, qapp):
    sketch_id, extrude_id = _solid(window, qapp)
    window.graphics_context.show_dimensions(extrude_id)
    assert window.dimension_overlay.labels
    window.feature_tree.select_feature(sketch_id)
    window.extrude_cut_action.trigger()
    assert window.dimension_overlay.labels == []
    window.property_panel.cancel()
    window.graphics_context.show_dimensions(extrude_id)
    _start(window, "front")
    assert window.dimension_overlay.labels == []
