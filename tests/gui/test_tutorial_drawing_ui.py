"""Wave BI: the drawing lessons 10-12 in real drawing windows.

* every lesson runs end to end through the real window (demos and checks, including the PDF / DXF export);
* the clicks the lesson texts describe really do the step: section, detail and auxiliary tools, crop, centre mark, centre line,
  surface finish, datum, GD&T, note, BOM, balloons, layers, revision table, dragging a view (real tool events and property forms);
* the pane docks, the sheet is fitted into what is left, and the highlight finds the buttons and the property area.

Real Qt platform, windows on the secondary screen.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.drawing.model import item_by_id  # noqa: E402
from shincad.drawing.render import view_transform  # noqa: E402
from shincad.gui import file_ui, windows  # noqa: E402
from shincad.gui.tutorial_host import GuiHost  # noqa: E402
from shincad.gui.tutorial_targets import resolve  # noqa: E402
from shincad.tutorials import get_lesson  # noqa: E402
from shincad.tutorials.drawing_vars import drawing_variables  # noqa: E402
from shincad.tutorials.runner import LessonRunner  # noqa: E402
from shincad.tutorials.targets import parse_target  # noqa: E402

NONE = Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def never_ask_to_save(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)


def _pump(qapp, n: int = 6) -> None:
    for _ in range(n):
        qapp.processEvents()


def _open(lesson_id: str, tmp_path, qapp):
    lesson = get_lesson(lesson_id)
    path = lesson.start.build(tmp_path)
    win = windows.open_drawing_window(None, str(path))
    assert win is not None
    _pump(qapp, 8)
    return lesson, win


@pytest.fixture
def make_window(tmp_path, qapp):
    made = []

    def make(lesson_id: str):
        lesson, win = _open(lesson_id, tmp_path, qapp)
        made.append(win)
        return lesson, win

    yield make
    for win in made:
        win.close()
    _pump(qapp)


def _vars(win) -> dict:
    return drawing_variables(win.drawing)


def _paper(win, view_id: str, x: float, y: float) -> tuple[float, float]:
    """Sheet point of the model point (x, y) of a view (what a learner points at on the screen)."""
    view = item_by_id(win.drawing, "views", view_id)
    to_paper, _scale = view_transform(win.drawing, view, win.geometry(view))
    return to_paper((x, y))


def _click(win, point: tuple[float, float], mods=NONE) -> None:
    win._mouse("press", point[0], point[1], mods)
    win._mouse("release", point[0], point[1], mods)


# -- the lessons end to end -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("lesson_id", ["first-drawing", "section-detail-aux", "assembly-drawing-bom"])
def test_every_demo_and_check_works_in_a_real_drawing_window(lesson_id, make_window, tmp_path, qapp):
    lesson, win = make_window(lesson_id)
    host = GuiHost(win, "drawing", tmp_path)
    runner = LessonRunner(lesson, host, tmp_path)
    runner.run_all(strict=True)
    assert runner.finished
    assert win.controller.path is not None and not win.controller.is_dirty
    if lesson_id == "first-drawing":
        assert {p.suffix for p in tmp_path.iterdir()} >= {".pdf", ".dxf", ".shdrw"}
        assert (tmp_path / "支撐板工程圖.pdf").stat().st_size > 2000  # the real Qt PDF writer, not the headless placeholder


def test_the_pane_docks_fits_the_sheet_and_highlights_buttons_and_the_property_area(make_window, tmp_path, qapp):
    _lesson, win = make_window("first-drawing")
    ui = win.tutorial_ui
    ui.begin(get_lesson("first-drawing"), tmp_path)
    _pump(qapp, 10)
    assert ui.pane.step_label.text() == "步驟 1 / 14" and ui.dock.isVisible()
    sheet_width = win.render.width
    visible = win.view.mapToScene(win.view.viewport().rect()).boundingRect()
    assert visible.width() >= sheet_width - 1, "the whole sheet should be fitted into the area the pane leaves"
    ui.next()  # sheet_size
    _pump(qapp, 4)
    assert ui.runner.step.id == "sheet_size" and len(ui.highlighter.rings) == 1
    ui.demo()
    _pump(qapp, 10)
    assert win.render.width == pytest.approx(297.0)  # A4 landscape
    visible = win.view.mapToScene(win.view.viewport().rect()).boundingRect()
    assert visible.width() >= 297 - 1, "a new paper size shows the whole page again"
    for target in ("tab:工程圖", "action:standard", "action:model_items", "tab:註記", "action:al.auto_balloon", "ui:viewport", "ui:property_manager"):
        found = resolve(win, parse_target(target))
        assert found is not None and found.rect() is not None, target
    standard = resolve(win, parse_target("action:standard"))
    group_button = win.command_manager.button_for(win.standard_action)
    assert standard.what == "command button" and group_button is not None


def test_a_view_made_by_hand_is_enough_for_the_later_demos(make_window, tmp_path, qapp):
    lesson, win = make_window("section-detail-aux")
    win.standard_action.trigger()  # the learner pressed the button instead of the demo
    _pump(qapp)
    runner = LessonRunner(lesson, GuiHost(win, "drawing", tmp_path), tmp_path)
    runner.goto(1)
    assert runner.check_now()
    runner.goto(2)
    assert not runner.check_now()
    runner.run_demo()
    assert runner.check_now()


# -- lesson 10 by hand ---------------------------------------------------------------------------------------------------------


def test_lesson10_sheet_size_format_and_title_by_hand(make_window, tmp_path, qapp):
    lesson, win = make_window("first-drawing")
    runner = LessonRunner(lesson, GuiHost(win, "drawing", tmp_path), tmp_path)
    win.properties.set_selection("", "")
    fields = win.properties.fields
    fields["sheet_size"].setCurrentText("A4")
    fields["sheet_size"].activated.emit(fields["sheet_size"].currentIndex())
    runner.goto(1)
    assert runner.check_now()
    fields = win.properties.fields
    combo = fields["format_builtin"]
    combo.setCurrentIndex(combo.findData("CNS"))
    fields["format_apply"].click()
    runner.goto(2)
    assert runner.check_now()
    assert win.drawing["sheets"][0]["size"] == "A4", "applying CNS must keep the A4 the learner chose"
    fields = win.properties.fields
    fields["number"].setText("SP-001")
    fields["number"].editingFinished.emit()
    fields = win.properties.fields
    fields["author"].setText("學員")
    fields["author"].editingFinished.emit()
    runner.goto(3)
    assert runner.check_now()


def test_lesson10_the_manual_dimension_and_dragging_the_iso_view_with_the_real_tools(make_window, tmp_path, qapp):
    lesson, win = make_window("first-drawing")
    runner = LessonRunner(lesson, GuiHost(win, "drawing", tmp_path), tmp_path)
    win.controller.execute("sheet_edit", {"sheet_id": "sheet1", "size": "A4"}, report=False)
    win.standard_action.trigger()
    _pump(qapp)
    v = _vars(win)
    # drag the iso view to the upper right with the select tool
    iso = item_by_id(win.drawing, "views", v["view_iso"])
    start = _paper(win, v["view_iso"], 0.0, 0.0)
    del iso
    win._mouse("press", start[0], start[1], NONE)
    for step in range(1, 6):
        win._mouse("move", start[0] + 7 * step, start[1] + 8 * step, NONE)
    win._mouse("release", start[0] + 35, start[1] + 40, NONE)
    _pump(qapp)
    runner.goto(6)
    assert runner.check_now(), item_by_id(win.drawing, "views", v["view_iso"])["position"]
    # model items, then the manual centre-to-centre dimension by clicking the two circle centres of the top view
    win.model_items_action.trigger()
    runner.goto(7)
    assert not runner.check_now(), "with the dragged iso view still selected only that view gets its items (the lesson says to deselect)"
    _click(win, (5.0, 5.0))  # empty paper: deselect
    assert not win.selected
    win.model_items_action.trigger()
    assert runner.check_now()
    win.dimension_action.trigger()
    _click(win, _paper(win, v["view_top"], -30.0, 0.0))
    _click(win, _paper(win, v["view_top"], 30.0, 0.0))
    _click(win, _paper(win, v["view_top"], 0.0, 44.0))
    runner.goto(8)
    assert runner.check_now()
    manual = [d for d in win.drawing["dimensions"] if d.get("source") != "model"]
    assert len(manual) == 1 and manual[0]["type"] == "horizontal"
    # the note by the real tool (the text dialog is replaced)
    win.text_asker = lambda title, label, text, multiline: "未註明圓角 R5，毛邊去除"
    win.note_action.trigger()
    _click(win, (20.0, 50.0))
    runner.goto(9)
    assert runner.check_now()


# -- lesson 11 by hand ---------------------------------------------------------------------------------------------------------


def test_lesson11_every_tool_click_of_the_text_does_its_step(make_window, tmp_path, qapp):
    lesson, win = make_window("section-detail-aux")
    runner = LessonRunner(lesson, GuiHost(win, "drawing", tmp_path), tmp_path)
    win.standard_action.trigger()
    _pump(qapp)
    v = _vars(win)

    def done(step_id: str) -> bool:
        runner.goto(runner.lesson.step_ids().index(step_id))
        return runner.check_now()

    # 剖面視圖: left edge of the top view at the height of the hole centre, past the right edge, then below
    win.section_action.trigger()
    _click(win, _paper(win, v["view_top"], -38.0, 0.0))
    _click(win, _paper(win, v["view_top"], 50.0, 0.0))
    _click(win, _paper(win, v["view_top"], 0.0, -60.0))
    assert done("section_view") and "view_section" in _vars(win)
    # the hatch spacing field of the property form
    win.select_owner(f"view:{_vars(win)['view_section']}")
    spin = win.properties.fields["hatch_spacing"]
    spin.setValue(2.0)
    spin.editingFinished.emit()
    assert done("hatch")
    # 細部放大圖 around the R3 corner of the front view
    win.detail_action.trigger()
    _click(win, _paper(win, v["view_front"], 20.0, 15.0))
    _click(win, _paper(win, v["view_front"], 28.0, 15.0))
    _click(win, (372.0, 250.0))
    assert done("detail_view")
    win.select_owner(f"view:{_vars(win)['view_detail']}")
    scale = win.properties.fields["scale"]
    scale.setCurrentText("4:1")
    scale.activated.emit(scale.currentIndex())
    assert done("detail_scale")
    # 輔助視圖: the sloped edge of the front view, then up and to the right
    win.aux_view_action.trigger()
    _click(win, _paper(win, v["view_front"], 30.0, 5.0))
    _click(win, (244.0, 250.0))
    assert done("aux_view")
    # 裁剪視圖 with a circle on the auxiliary view
    aux = _vars(win)["view_aux"]
    win.crop_action.trigger()
    _click(win, _paper(win, aux, 13.0, -13.0))
    _click(win, _paper(win, aux, 13.0 + 31.0, -13.0))
    assert done("crop_view")
    # 中心符號線 with Ctrl on the top view, 中心線 between the two bore walls of the section
    win.center_mark_action.trigger()
    _click(win, _paper(win, v["view_top"], 0.0, 0.0), CTRL)
    assert done("center_marks")
    section = _vars(win)["view_section"]
    win.centerline_action.trigger()
    _click(win, _paper(win, section, -20.0, -5.0))
    _click(win, _paper(win, section, -10.0, -5.0))
    assert done("centerline")
    # 模型項目 gives the hole callout
    win.model_items_action.trigger()
    assert not done("hole_callout"), "a view is still selected (the 4:1 detail), so only that view got its items"
    win.select_action.trigger()  # the 中心線 tool is still active: it would ignore a click on the empty paper
    _click(win, (5.0, 5.0))
    win.model_items_action.trigger()
    assert done("hole_callout")
    # 表面粗糙度 on the top edge of the front view, then Ra 1.6 in the form
    win.surface_finish_action.trigger()
    _click(win, _paper(win, v["view_front"], -33.0, 15.0))
    ra = win.properties.fields["ra"]
    assert ra.text() == "3.2"
    ra.setText("1.6")
    ra.editingFinished.emit()
    assert done("surface_finish")
    # 基準特徵符號 on the bottom edge
    win.datum_action.trigger()
    _click(win, _paper(win, v["view_front"], -30.0, -15.0))
    _click(win, _paper(win, v["view_front"], -30.0, -27.0))
    assert done("datum")
    # 幾何公差: place, then 符號 → 平行度, 公差值 0.05, uncheck Ø
    win.gdt_action.trigger()
    _click(win, _paper(win, v["view_front"], -12.0, 15.0))
    _click(win, _paper(win, v["view_front"], -8.0, 28.0))
    fields = win.properties.fields
    assert fields["tolerance"].text() == "0.1" and fields["diameter"].isChecked()
    symbol = fields["symbol"]
    symbol.setCurrentIndex(symbol.findData("parallelism"))
    symbol.activated.emit(symbol.currentIndex())
    fields = win.properties.fields
    fields["tolerance"].setText("0.05")
    fields["tolerance"].editingFinished.emit()
    fields = win.properties.fields
    fields["diameter"].click()
    assert done("gdt")
    gdt = next(a for a in win.drawing["annotations"] if a["kind"] == "gdt")
    assert gdt["symbol"] == "parallelism" and gdt["diameter"] is False and gdt["datums"][0]["label"] == "A"


# -- lesson 12 by hand ---------------------------------------------------------------------------------------------------------


def test_lesson12_every_click_of_the_text_does_its_step(make_window, tmp_path, qapp):
    lesson, win = make_window("assembly-drawing-bom")
    runner = LessonRunner(lesson, GuiHost(win, "drawing", tmp_path), tmp_path)
    win.standard_action.trigger()
    _pump(qapp)
    v = _vars(win)

    def done(step_id: str) -> bool:
        runner.goto(runner.lesson.step_ids().index(step_id))
        return runner.check_now()

    # select the iso view, tick 以爆炸狀態顯示
    win.select_owner(f"view:{v['view_iso']}")
    box = win.properties.fields["exploded"]
    assert not box.isChecked()
    box.click()
    assert done("exploded_view")
    # 材料明細表 near the lower right
    win.bom_action.trigger()
    _click(win, (270.0, 50.0))
    assert done("bom_place")
    table = _vars(win)["table_bom"]
    win.select_owner(f"table:{table}")
    columns = win.properties.fields["bom_columns"]
    material = next(columns.item(i) for i in range(columns.count()) if columns.item(i).text() == "材質")
    material.setCheckState(Qt.CheckState.Checked)
    assert done("bom_columns")
    win.select_owner(f"table:{table}")
    mode = win.properties.fields["bom_mode"]
    assert "只有零件（展開子組合件）" in [mode.itemText(i) for i in range(mode.count())]
    mode.setCurrentIndex(mode.findData("parts"))
    mode.activated.emit(mode.currentIndex())
    assert done("bom_mode")
    # 自動零件號球 with the iso view selected
    win.select_owner(f"view:{v['view_iso']}")
    win.al.auto_balloon_action.trigger()
    assert done("auto_balloons")
    iso_balloons = [b for b in win.drawing["balloons"] if b["view"] == v["view_iso"]]
    assert len(iso_balloons) == 3
    # 圖層…: the dialog, 新增圖層
    win.al.layers_action.trigger()
    dialog = win.al._layer_dialog
    assert dialog is not None
    dialog.add_button.click()
    assert done("layers") and [layer["name"] for layer in win.drawing["layers"]] == ["圖層1"]
    dialog.close()
    # select a balloon, pick the layer in its form
    balloon = win.drawing["balloons"][0]
    win.select_owner(f"balloon:{balloon['id']}")
    layer = win.properties.fields["layer"]
    layer.setCurrentIndex(layer.findData("圖層1"))
    layer.activated.emit(layer.currentIndex())
    assert done("layer_assign")
    # 修訂表, then 新增修訂列 and the description cell
    win.revision_table_action.trigger()
    _click(win, (410.0, 280.0))
    assert done("revision_table")
    rev = _vars(win)["table_revision"]
    win.select_owner(f"table:{rev}")
    win.properties.fields["row_add"].click()
    assert done("revision_row")
    grid = win.properties.fields["cells"]
    grid.item(1, 1).setText("初版發行")
    assert win.drawing["tables"][-1]["rows"][0][1] == "初版發行"
    # the tree row the lesson points at exists
    for text in ("等角視", "材料明細表", "修訂表"):
        assert resolve(win, parse_target(f"tree:text.{text}")) is not None, text
