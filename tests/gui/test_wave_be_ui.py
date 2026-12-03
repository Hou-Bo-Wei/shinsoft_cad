"""Wave BE: results of the 評估 tools are drawn in the graphics area, not only shown as text.

Real Qt platform, windows on the secondary screen (see conftest). Covers the shared annotation layer, 質量屬性 (part and
assembly), 干涉檢查, 間隙驗證 / 孔對正, 幾何檢查 and the colour key of 拔模 / 底切分析.
"""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import make_part_file  # noqa: E402
from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import analysis_tools, file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.gui.view_annotations import EMPHASIS_COLOR, annotations_of  # noqa: E402
from shincad.kernel.analysis_check import CheckIssue, CheckResult  # noqa: E402
from test_sketch_editor import _pump  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_modal_boxes(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    monkeypatch.setattr(file_ui, "_show_info", lambda *a, **k: None)


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    win.close()
    _pump(qapp)


def box_part(window, qapp, depth: float = 10.0):
    add_extrude(window.controller, add_sketch(window.controller, "top"), depth)  # 40 x 30 x depth
    _pump(qapp, 4)


def color_of(actor) -> tuple:
    return tuple(round(c, 3) for c in actor.GetProperty().GetColor())


# -- the shared annotation layer ---------------------------------------------------------------------------------


def test_labels_follow_their_anchor_and_have_leader_lines_and_clean_up(window, qapp):
    box_part(window, qapp)
    notes = annotations_of(window.viewport)
    assert annotations_of(window.viewport) is notes
    label = notes.add_label("t", "測試 12.5 mm", (20.0, 15.0, 10.0), key="a")
    notes.add_points("t", [(0.0, 0.0, 0.0)], (1.0, 0.0, 0.0), key="b")
    _pump(qapp, 3)
    assert label.isVisible() and notes.texts("t") == ["測試 12.5 mm"] and notes.leader_count == 1
    where = label.pos()
    window.viewport.scene.renderer.GetActiveCamera().Azimuth(40.0)
    _pump(qapp, 3)
    assert label.pos() != where  # the tag follows the model when the view turns
    notes.emphasise("t", "a")
    assert notes.emphasised("t") == ["a"]
    assert notes.bounds("t", "a") == pytest.approx((20.0, 20.0, 15.0, 15.0, 10.0, 10.0))
    focal = np.array(window.viewport.scene.renderer.GetActiveCamera().GetFocalPoint())
    assert notes.frame("t", "b")
    assert not np.allclose(np.array(window.viewport.scene.renderer.GetActiveCamera().GetFocalPoint()), focal)
    notes.clear("t")
    _pump(qapp, 2)
    assert not notes.has("t") and notes.leader_count == 0


def test_emphasis_recolours_only_the_chosen_item_and_restores_it(window, qapp):
    box_part(window, qapp)
    notes = annotations_of(window.viewport)
    first = notes.add_polyline("t", [(0, 0, 0), (10, 0, 0)], (0.9, 0.1, 0.1), key=1)
    second = notes.add_polyline("t", [(0, 5, 0), (10, 5, 0)], (0.9, 0.1, 0.1), key=2)
    notes.emphasise("t", 2)
    assert color_of(second) == pytest.approx(EMPHASIS_COLOR, abs=1e-3) and color_of(first) == (0.9, 0.1, 0.1)
    notes.emphasise("t", None)
    assert color_of(second) == (0.9, 0.1, 0.1)
    notes.clear()


# -- 質量屬性 -----------------------------------------------------------------------------------------------------


def test_part_mass_properties_mark_the_centre_of_mass_and_the_principal_axes(window, qapp):
    box_part(window, qapp, 10)
    window.controller.execute("part_material_set", {"part_id": window.controller.part_id, "name": "鋼 AISI 1020"})
    _pump(qapp, 3)
    window.evaluate.mass_properties_action.trigger()
    _pump(qapp, 3)
    notes = annotations_of(window.viewport)
    texts = notes.texts("mass_properties")
    assert len(texts) == 4 and texts[0].startswith("質心") and "X 20" in texts[0] and "Z 5" in texts[0] and "質量 94.44 g" in texts[0]
    assert [t.split("　")[0] for t in texts[1:]] == ["主軸 P1", "主軸 P2", "主軸 P3"] and all("g·mm²" in t for t in texts[1:])
    assert len(notes.actors("mass_properties", "axes")) == 6 and len(notes.actors("mass_properties", "center")) == 1
    assert notes.leader_count == 4
    dialog = window.evaluate._mass_dialog
    assert dialog is not None and dialog.isVisible() and not dialog.isModal()  # the view stays usable
    assert "質量：94.440 g" in dialog.report.toPlainText()
    # running it again replaces the drawing instead of piling up
    window.evaluate.mass_properties_action.trigger()
    assert len(notes.texts("mass_properties")) == 4
    dialog.close()
    _pump(qapp, 2)
    assert not notes.has("mass_properties") and window.evaluate._mass_dialog is None


def test_a_model_change_takes_the_stale_mass_marker_away(window, qapp):
    box_part(window, qapp, 10)
    window.evaluate.mass_properties_action.trigger()
    notes = annotations_of(window.viewport)
    assert notes.has("mass_properties")
    add_extrude(window.controller, add_sketch(window.controller, "front"), 5)
    _pump(qapp, 4)
    assert not notes.has("mass_properties")
    assert "已過期" in window.evaluate._mass_dialog.report.toPlainText()
    window.evaluate._mass_dialog.close()


def test_assembly_mass_properties_mark_the_centre_and_follow_the_dialog(qapp, tmp_path):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    _pump(qapp, 5)
    try:
        a = make_part_file(tmp_path / "a.shcad", box=(0, 0, 40, 30), thickness=10, name="a")
        win.controller.execute("component_insert", {"path": str(a), "name": "底板"})
        _pump(qapp, 4)
        win.show_mass_properties()
        _pump(qapp, 3)
        notes = annotations_of(win.viewport)
        texts = notes.texts("mass_properties")
        assert len(texts) == 4 and texts[0].startswith("組合件 質心") and "X 20" in texts[0]
        win.mass_dialog.recalculate()
        assert len(notes.texts("mass_properties")) == 4
        win.mass_dialog.close()
        _pump(qapp, 2)
        assert not notes.has("mass_properties")
    finally:
        win.close()
        _pump(qapp)


# -- assembly: 干涉檢查, 間隙驗證, 孔對正 ----------------------------------------------------------------------------


@pytest.fixture
def rig(qapp, tmp_path):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.resize(1100, 760)
    win.show()
    _pump(qapp, 5)
    a = make_part_file(tmp_path / "a.shcad", box=(0, 0, 40, 30), thickness=10, holes=[(10, 10, 3)], name="a")
    b = make_part_file(tmp_path / "b.shcad", box=(0, 0, 20, 20), thickness=5, holes=[(10.5, 10, 3)], name="b")
    c = make_part_file(tmp_path / "c.shcad", box=(0, 0, 20, 20), thickness=8, name="c")
    ids = []
    for path, name, position in ((a, "底板", [0, 0, 0]), (b, "蓋板", [30, 10, 5]), (c, "支架", [100, 0, 0])):
        ids.append(win.controller.execute("component_insert", {"path": str(path), "name": name, "position": position}).data["component_id"])
    _pump(qapp, 5)
    yield win, ids
    for owner in ("interference",):
        annotations_of(win.viewport).clear(owner)
    win.close()
    _pump(qapp)


def test_interference_is_listed_and_drawn_red_with_a_volume_tag(rig, qapp):
    win, (plate, cover, bracket) = rig
    found = win.check_interference()
    _pump(qapp, 3)
    assert len(found) == 1
    panel = win.interference_panel
    notes = annotations_of(win.viewport)
    assert panel.isVisible() and not panel.isModal() and panel.table.rowCount() == 1
    assert panel.texts()[0].startswith("1　底板　蓋板　") and "mm³" in panel.texts()[0]
    assert "發現 1 組干涉" in panel.summary.text()
    # the red volume is in the view with a tag carrying the name pair and the volume
    assert notes.keys("interference") == [0]
    assert notes.actors("interference", 0) and color_of(notes.actors("interference", 0)[0]) == pytest.approx((0.9, 0.12, 0.12), abs=1e-3)
    (tag,) = notes.texts("interference")
    assert "干涉 1" in tag and "底板 × 蓋板" in tag and "mm³" in tag
    # the component that does not interfere is made transparent
    assert win.display.faded
    surfaces = {cid: win.display._items[cid][1] for cid in (plate, cover, bracket)}
    assert surfaces[bracket].GetProperty().GetOpacity() < 0.5 and surfaces[plate].GetProperty().GetOpacity() == 1.0
    panel.fade_box.setChecked(False)
    assert surfaces[bracket].GetProperty().GetOpacity() == 1.0
    panel.fade_box.setChecked(True)
    # choosing the row emphasises the volume, zooms to it and tints the two components
    focal = np.array(win.viewport.scene.renderer.GetActiveCamera().GetFocalPoint())
    panel.choose(0)
    _pump(qapp, 2)
    assert notes.emphasised("interference") == [0]
    assert color_of(notes.actors("interference", 0)[0]) == pytest.approx(EMPHASIS_COLOR, abs=1e-3)
    assert win.display.highlighted == {plate, cover}
    assert not np.allclose(np.array(win.viewport.scene.renderer.GetActiveCamera().GetFocalPoint()), focal)
    # closing the panel removes everything it drew
    panel.close()
    _pump(qapp, 2)
    assert not notes.has("interference") and not win.display.faded and not win.display.highlighted
    assert surfaces[bracket].GetProperty().GetOpacity() == 1.0


def test_no_interference_says_so_without_a_modal_box(rig, qapp):
    win, (plate, cover, bracket) = rig
    assert win.controller.execute("component_move", {"component_id": cover, "position": [60, 40, 5]}).ok
    _pump(qapp, 3)
    assert win.check_interference() == []
    assert win.interference_panel.summary.text() == "沒有發現干涉" and not annotations_of(win.viewport).has("interference")
    assert not win.display.faded
    win.interference_panel.close()


def test_the_interference_result_goes_stale_when_the_assembly_changes(rig, qapp):
    win, (plate, cover, bracket) = rig
    win.check_interference()
    notes = annotations_of(win.viewport)
    assert notes.has("interference") and win.display.faded
    assert win.controller.execute("component_move", {"component_id": cover, "position": [60, 40, 5]}).ok
    _pump(qapp, 3)
    assert not notes.has("interference") and not win.display.faded
    assert "已過期" in win.interference_panel.summary.text()
    win.check_interference()  # 重新檢查 starts over
    assert not notes.has("interference")  # it no longer interferes
    win.interference_panel.close()


def test_clearance_lines_carry_their_distance_and_go_with_the_dialog(rig, qapp):
    win, (plate, cover, bracket) = rig
    assert win.controller.execute("component_move", {"component_id": cover, "position": [20, 10, 20]}).ok
    _pump(qapp, 3)
    dialog = win.aq.show_clearance()
    dialog.minimum.setValue(30.0)
    data = dialog.run_clearance()
    _pump(qapp, 3)
    assert data is not None and len(data["pairs"]) == 3
    notes = annotations_of(win.viewport)
    texts = notes.texts("clearance")
    assert len(texts) == 3 and any("底板 ↔ 蓋板" in t and "間隙 10 mm" in t and "間隙過小" in t for t in texts)
    assert notes.keys("clearance") == [0, 1, 2] and notes.emphasised("clearance") == [0]  # the chosen row is the emphasised one
    dialog.clearance_table.selectRow(2)
    assert notes.emphasised("clearance") == [2]
    dialog.minimum.setValue(5.0)
    dialog.run_clearance()
    assert all("合格" in t or "間隙" in t for t in notes.texts("clearance"))
    dialog.close()
    _pump(qapp, 2)
    assert not notes.has("clearance") and win.display.mark_count == 0


def test_hole_alignment_offsets_are_tagged(rig, qapp):
    win, (plate, cover, bracket) = rig
    assert win.controller.execute("component_move", {"component_id": cover, "position": [0, 0, 10]}).ok
    _pump(qapp, 3)
    dialog = win.aq.show_clearance(tab=1)
    data = dialog.run_holes()
    _pump(qapp, 3)
    assert data is not None and data["count"] == 1
    notes = annotations_of(win.viewport)
    (tag,) = notes.texts("holes")
    assert "偏移 0.5 mm" in tag and "未對正" in tag
    dialog.close()
    assert not notes.has("holes")


# -- 幾何檢查 -----------------------------------------------------------------------------------------------------


ISSUES = CheckResult(
    valid=False,
    issues=[
        CheckIssue("invalid_face", "face", 2, "面 3 無效"),
        CheckIssue("free_edge", "edge", 5, "邊 6 只屬於一個面"),
        CheckIssue("tiny_edge", "edge", 7, "邊 8 長度只有 0.001 mm"),
        CheckIssue("invalid_shape", "shape", -1, "實體整體無效"),
    ],
    faces=6,
    edges=12,
)


def test_geometry_check_draws_the_faulty_faces_and_edges_and_a_row_zooms_to_one(window, qapp, monkeypatch):
    box_part(window, qapp, 10)
    monkeypatch.setattr(analysis_tools, "check_geometry", lambda shape: ISSUES)
    tools = window.analysis
    assert tools.check_geometry()
    _pump(qapp, 3)
    notes = annotations_of(window.viewport)
    assert sorted(notes.keys("geometry_check")) == [("edge", 5), ("edge", 7), ("face", 2)]  # the whole-shape issue has no place to draw
    texts = notes.texts("geometry_check")
    assert any("無效的面：面 3 無效" in t for t in texts) and any("開放邊" in t for t in texts) and len(texts) == 3
    assert color_of(notes.actors("geometry_check", ("edge", 5))[0]) == pytest.approx((0.92, 0.1, 0.1), abs=1e-3)
    dialog = tools.check_dialog
    focal = np.array(window.viewport.scene.renderer.GetActiveCamera().GetFocalPoint())
    dialog.list.setCurrentRow(1)  # 邊 6
    _pump(qapp, 2)
    assert window.selection.items() == [Pick("edge", index=5)]  # still selected in the model, as before
    assert notes.emphasised("geometry_check") == [("edge", 5)]
    assert color_of(notes.actors("geometry_check", ("edge", 5))[0]) == pytest.approx(EMPHASIS_COLOR, abs=1e-3)
    assert not np.allclose(np.array(window.viewport.scene.renderer.GetActiveCamera().GetFocalPoint()), focal)
    dialog.close()
    _pump(qapp, 2)
    assert not notes.has("geometry_check")


def test_geometry_check_marks_go_when_the_model_changes(window, qapp, monkeypatch):
    box_part(window, qapp, 10)
    monkeypatch.setattr(analysis_tools, "check_geometry", lambda shape: ISSUES)
    window.analysis.check_geometry()
    notes = annotations_of(window.viewport)
    assert notes.has("geometry_check")
    add_extrude(window.controller, add_sketch(window.controller, "front"), 5)
    _pump(qapp, 4)
    assert not notes.has("geometry_check") and "已過期" in window.analysis.check_dialog.summary.text()
    window.analysis.check_dialog.close()


def test_a_clean_model_draws_nothing(window, qapp):
    box_part(window, qapp, 10)
    assert window.analysis.check_geometry()
    assert not annotations_of(window.viewport).has("geometry_check")
    window.analysis.check_dialog.close()


# -- the colour key of the face-class analyses ----------------------------------------------------------------------


def test_draft_and_undercut_analyses_show_their_colour_key_in_the_view(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis
    notes = annotations_of(window.viewport)
    tools.actions["draft"].trigger()
    _pump(qapp, 3)
    (legend,) = notes.legends("analysis_legend")
    assert "拔模分析" in legend.text() and "正拔模（1 個面）" in legend.text() and "需要拔模（4 個面）" in legend.text()
    assert legend.isVisible()
    tools.actions["undercut"].trigger()
    _pump(qapp, 3)
    (legend,) = notes.legends("analysis_legend")  # replaced, not stacked
    assert "底切分析" in legend.text()
    tools.panel.close()
    _pump(qapp, 2)
    assert not notes.legends("analysis_legend")


# -- the overlay must not get in the way of the mouse ----------------------------------------------------------------


def test_orbiting_with_the_real_mouse_still_works_and_the_tags_follow(window, qapp):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    box_part(window, qapp, 10)
    window.evaluate.mass_properties_action.trigger()
    _pump(qapp, 3)
    notes = annotations_of(window.viewport)
    label = notes.labels("mass_properties")[0]
    before_camera = np.array(window.viewport.scene.renderer.GetActiveCamera().GetPosition())
    before_label = label.pos()
    widget = window.viewport.input_widget
    middle = Qt.MouseButton.MiddleButton
    start = QPointF(widget.width() * 0.5, widget.height() * 0.5)

    def send(kind, point, button, buttons):
        event = QMouseEvent(kind, point, widget.mapToGlobal(point), button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)
        _pump(qapp, 1)

    send(QEvent.Type.MouseButtonPress, start, middle, middle)
    for step in range(1, 7):
        send(QEvent.Type.MouseMove, QPointF(start.x() + 18 * step, start.y() + 4 * step), Qt.MouseButton.NoButton, middle)
    send(QEvent.Type.MouseButtonRelease, QPointF(start.x() + 108, start.y() + 24), middle, Qt.MouseButton.NoButton)
    _pump(qapp, 3)
    assert not np.allclose(np.array(window.viewport.scene.renderer.GetActiveCamera().GetPosition()), before_camera)  # the view turned
    assert label.pos() != before_label  # and the tag went with the model
    window.evaluate._mass_dialog.close()
