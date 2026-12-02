"""The drawing window on the real Qt platform: tools, selection and dragging, files, PDF / DXF export, creation flows."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))

import ezdxf  # noqa: E402
from drawing_helpers import make_assembly_file, make_dimensioned_plate  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.drawing.render import view_transform  # noqa: E402
from shincad.gui import file_ui, windows  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402

NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def never_ask_to_save(monkeypatch):
    """Closing a dirty window must not open the modal save dialog."""
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def plate(tmp_path):
    return make_dimensioned_plate(tmp_path / "plate.shcad")


@pytest.fixture
def window(qapp, plate, monkeypatch):
    win = DrawingWindow()
    win.controller.new(str(plate))
    win.show()
    pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def click(win: DrawingWindow, x: float, y: float, mods=NONE) -> None:
    win.view.mouse_event.emit("press", x, y, mods)
    win.view.mouse_event.emit("release", x, y, mods)


def view_named(win: DrawingWindow, name: str) -> dict:
    return next(v for v in win.drawing["views"] if v.get("name") == name)


def sheet_point(win: DrawingWindow, view: dict, x: float, y: float) -> tuple[float, float]:
    """Sheet coordinates of the model point (x, y) of ``view``."""
    to_paper, _scale = view_transform(win.drawing, view, win.geometry(view))
    return to_paper((x, y))


def standard(win: DrawingWindow, scale: float = 1.0):
    assert win.run("view_standard_add", {"scale": scale}).ok


# -- the window ------------------------------------------------------------------------------------------------------


def test_window_shows_sheet_tree_and_command_tab(window):
    standard(window)
    assert window.command_manager.current_tab() == "工程圖"
    names = {a.text() for a in window.command_manager.actions_in("工程圖")}
    assert {"模型視角", "投影視圖", "剖面視圖", "細部放大圖", "智慧型尺寸", "模型項目", "中心符號線", "中心線", "註解", "零件號球", "材料明細表"} <= names
    assert window.sheet_tabs.count() == 1 and window.sheet_tabs.tabText(0) == "圖頁1"
    texts = []

    def walk(item):
        texts.append(item.text(0))
        for i in range(item.childCount()):
            walk(item.child(i))

    walk(window.tree.topLevelItem(0))
    assert any("plate.shcad" in t for t in texts) and any(t.startswith("前視") for t in texts) and any(t.startswith("上視") for t in texts)
    assert window.scene.render_data is not None and window.scene.items()
    assert window.model_items_action.isEnabled() and not window.bom_action.isEnabled() and not window.harness_action.isEnabled()
    assert "工程圖" in window.windowTitle()


def test_tools_need_a_model_and_views():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    win = DrawingWindow()
    try:
        assert not win.model_view_action.isEnabled() and not win.section_action.isEnabled() and not win.model_items_action.isEnabled()
    finally:
        win.deleteLater()
        app.processEvents()


def test_model_view_tool_places_a_view_where_you_click(window):
    window.set_tool("model_view")
    assert window.left_stack.currentIndex() == 1
    window.tool_panel.orientation.setCurrentIndex(window.tool_panel.orientation.findData("back"))
    window.tool_panel.display.setCurrentIndex(window.tool_panel.display.findData("hidden_dashed"))
    window.tool_panel.scale.setCurrentText("1:2")
    click(window, 150, 120)
    view = window.drawing["views"][-1]
    assert view["orientation"] == "back" and view["display"] == "hidden_dashed" and view["scale"] == pytest.approx(0.5)
    assert view["position"] == pytest.approx([150, 120])
    assert window.tool.key == "select" and window.left_stack.currentIndex() == 0


def test_projected_tool_uses_the_selected_view_and_the_side_you_click(window):
    standard(window)
    front = view_named(window, "前視")
    window.select_owner(f"view:{front['id']}")
    window.set_tool("projected")
    fx, fy = front["position"]
    click(window, fx + 90, fy + 3)  # mostly to the right of the front view
    added = window.drawing["views"][-1]
    assert added["kind"] == "projected" and added["parent"] == front["id"] and added["direction"] == "right"
    assert added["position"][1] == pytest.approx(fy)  # aligned with the parent


def test_section_tool_three_clicks_make_a_section_view(window):
    standard(window)
    top = view_named(window, "上視")
    window.set_tool("section")
    a = sheet_point(window, top, -51, 0.3)
    b = sheet_point(window, top, 70, -0.2)  # nearly horizontal: snaps
    click(window, *a)
    click(window, *b)
    below = (top["position"][0], top["position"][1] - 60)  # place on the right side of the line direction -> arrows point down
    click(window, *below)
    section = window.drawing["views"][-1]
    assert section["kind"] == "section" and section["parent"] == top["id"]
    assert section["section"]["p1"][1] == pytest.approx(section["section"]["p2"][1])  # snapped to horizontal
    assert section["section"]["flip"] is True  # arrows point to the side that was clicked
    assert window.tool.key == "select"
    assert any(p.layer == "HATCH" for p in window.render.prims)


def test_detail_tool(window):
    standard(window)
    top = view_named(window, "上視")
    window.set_tool("detail")
    centre = sheet_point(window, top, -25, 0)
    click(window, *centre)
    click(window, centre[0] + 9, centre[1])
    click(window, 330, 200)
    detail = window.drawing["views"][-1]
    assert detail["kind"] == "detail" and detail["detail"]["radius"] == pytest.approx(9)
    assert detail["detail"]["center"] == pytest.approx([-25, 0], abs=1e-6)


def test_smart_dimension_by_picks(window):
    standard(window)
    top = view_named(window, "上視")
    window.set_tool("dimension")
    # one circle -> diameter
    c = sheet_point(window, top, -25, 0)
    click(window, c[0] + 5, c[1])  # on the rim
    click(window, c[0] + 15, c[1] + 15)
    dim = window.drawing["dimensions"][-1]
    assert dim["type"] == "diameter" and dim["radius"] == pytest.approx(5) and dim["source"] == "manual"
    # two corners -> horizontal when placed above them
    p1, p2 = sheet_point(window, top, -50, 30), sheet_point(window, top, 50, 30)
    click(window, *p1)
    click(window, *p2)
    click(window, (p1[0] + p2[0]) / 2, p1[1] + 12)
    dim = window.drawing["dimensions"][-1]
    assert dim["type"] == "horizontal" and abs(dim["pts"][1][0] - dim["pts"][0][0]) == pytest.approx(100)
    # a line alone -> its length
    left = sheet_point(window, top, -50, 0)
    click(window, *left)
    click(window, left[0] - 12, left[1])
    dim = window.drawing["dimensions"][-1]
    assert dim["type"] == "vertical" and abs(dim["pts"][1][1] - dim["pts"][0][1]) == pytest.approx(60)
    assert window.tool.key == "dimension"  # stays active for the next dimension
    window.set_tool("select")
    assert window.tree.chosen() is None or True


def test_center_mark_and_centerline_tools(window):
    standard(window)
    top = view_named(window, "上視")
    window.set_tool("center_mark")
    c = sheet_point(window, top, 25, 0)
    click(window, c[0] + 5, c[1])
    assert [m["kind"] for m in window.drawing["marks"]] == ["center_mark"]
    assert window.drawing["marks"][0]["center"] == pytest.approx([25, 0], abs=1e-6)
    click(window, 160, 40, Qt.KeyboardModifier.ControlModifier)  # not in a view: nothing happens
    window.set_tool("centerline")
    a, b = sheet_point(window, top, -25, 0), sheet_point(window, top, 25, 0)
    click(window, a[0] + 5, a[1])
    click(window, b[0] + 5, b[1])
    kinds = [m["kind"] for m in window.drawing["marks"]]
    assert kinds == ["center_mark", "centerline"]


def test_note_tool_asks_for_text(window):
    window.text_asker = lambda title, label, text, multiline: "未註明倒角 C1"
    window.set_tool("note")
    click(window, 60, 80)
    assert window.drawing["notes"][-1]["text"] == "未註明倒角 C1"
    assert window.drawing["notes"][-1]["pos"] == pytest.approx([60, 80])
    window.text_asker = lambda *args: None
    window.set_tool("note")
    click(window, 70, 90)
    assert len(window.drawing["notes"]) == 1  # cancelled


def test_selecting_dragging_and_deleting(window):
    standard(window)
    front, top = view_named(window, "前視"), view_named(window, "上視")
    front_pos, top_pos = list(front["position"]), list(top["position"])  # (the dicts are live: commands edit them in place)
    top_id = top["id"]
    window.set_tool("select")
    edge = sheet_point(window, top, -50, 10)  # on the left edge of the top view
    click(window, *edge)
    assert window.selected == {f"view:{top['id']}"}
    assert window.tree.chosen() == ("view", top["id"])
    assert "scale" in window.properties.fields
    # drag the (projected, aligned) top view: only vertical movement counts
    start = edge
    window.view.mouse_event.emit("press", *start, NONE)
    window.view.mouse_event.emit("move", start[0] + 30, start[1] - 20, NONE)
    window.view.mouse_event.emit("release", start[0] + 30, start[1] - 20, NONE)
    moved = view_named(window, "上視")
    assert moved["position"][0] == pytest.approx(front_pos[0])
    assert moved["position"][1] == pytest.approx(top_pos[1] - 20)
    # undo puts it back
    window.controller.undo()
    assert view_named(window, "上視")["position"] == pytest.approx(top_pos)
    # Esc clears, Delete removes
    window._key(type("E", (), {"key": lambda self: Qt.Key.Key_Escape, "accept": lambda self: None})())
    assert not window.selected
    click(window, *edge)
    window._key(type("E", (), {"key": lambda self: Qt.Key.Key_Delete, "accept": lambda self: None})())
    assert not any(v["id"] == top_id for v in window.drawing["views"])


def test_real_mouse_click_selects_a_view(qapp, window):
    standard(window)
    front = view_named(window, "前視")
    window.view.fit_sheet()
    pump(qapp)
    x, y = sheet_point(window, front, 0, 0)
    pos = window.view.mapFromScene(x, -y)
    QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, NONE, QPoint(pos.x(), pos.y()))
    pump(qapp)
    assert window.selected == {f"view:{front['id']}"}


def test_dragging_a_dimension_changes_its_placement(window):
    standard(window)
    assert window.run("dimension_import_model", {}).ok
    dim = next(d for d in window.drawing["dimensions"] if d["type"] == "horizontal")
    before = list(dim["placement"])
    window.set_tool("select")
    top = view_named(window, "上視")
    anchor = sheet_point(window, top, *before)
    prims = [p for p in window.render.prims if p.owner == f"dim:{dim['id']}" and p.kind == "line"]
    start = (sum(p.pts[0][0] for p in prims[:1]), prims[0].pts[0][1])
    window.view.mouse_event.emit("press", *start, NONE)
    window.view.mouse_event.emit("move", start[0], start[1] + 7, NONE)
    window.view.mouse_event.emit("release", start[0], start[1] + 7, NONE)
    after = next(d for d in window.drawing["dimensions"] if d["id"] == dim["id"])["placement"]
    assert after[1] == pytest.approx(before[1] + 7) and after[0] == pytest.approx(before[0])
    del anchor


def test_double_click_edits_dimension_text(window):
    standard(window)
    window.run("dimension_import_model", {})
    dim = next(d for d in window.drawing["dimensions"] if d["type"] == "diameter")
    window.text_asker = lambda title, label, text, multiline: "<DIM> 通孔"
    window.edit_text_of(f"dim:{dim['id']}")
    assert next(d for d in window.drawing["dimensions"] if d["id"] == dim["id"])["text"] == "<DIM> 通孔"
    assert any(p.kind == "text" and p.text == "Ø10 通孔" for p in window.render.prims)


def test_property_forms_edit_through_commands(window):
    standard(window)
    window.select_owner("")
    form = window.properties.fields
    form["company"].setText("新軟")
    form["company"].editingFinished.emit()
    assert window.drawing["title"]["company"] == "新軟"
    form = window.properties.fields
    form["projection"].setCurrentIndex(form["projection"].findData("third"))
    form["projection"].activated.emit(form["projection"].currentIndex())
    assert window.drawing["projection"] == "third"
    top = view_named(window, "上視")
    window.select_owner(f"view:{top['id']}")
    form = window.properties.fields
    form["display"].setCurrentIndex(form["display"].findData("hidden_dashed"))
    form["display"].activated.emit(form["display"].currentIndex())
    assert view_named(window, "上視")["display"] == "hidden_dashed"
    window.properties.fields["delete"].click()
    assert not any(v["id"] == top["id"] for v in window.drawing["views"])


def test_sheets_tabs_add_and_delete(window):
    standard(window)
    window.add_sheet()
    assert window.sheet_tabs.count() == 2 and window.sheet_id == "sheet2"
    assert window.delete_sheet_action.isEnabled()
    window.sheet_tabs.setCurrentIndex(0)
    assert window.sheet_id == "sheet1"
    window.sheet_id = "sheet2"
    window.delete_sheet()
    assert window.sheet_tabs.count() == 1 and window.sheet_id == "sheet1"


# -- files and export ----------------------------------------------------------------------------------------------


def test_save_open_and_dirty_state(qapp, window, tmp_path, monkeypatch):
    standard(window)
    assert window.windowTitle().endswith("*")
    target = tmp_path / "d.shdrw"
    monkeypatch.setattr("shincad.gui.drawing.window._pick_save_path", lambda parent, suggested: str(target))
    assert window.save() and target.is_file() and not window.windowTitle().endswith("*")
    opened = windows.open_drawing_window(None, target)
    pump(qapp)
    try:
        assert opened is not None and len(opened.drawing["views"]) == 4
        assert opened.windowTitle() == "ShinCAD 工程圖 - d"
        assert opened.render is not None and not opened.render.problems
    finally:
        opened.close()
    bad = tmp_path / "bad.shdrw"
    bad.write_bytes(b"not a zip")
    monkeypatch.setattr(file_ui, "_show_error", lambda parent, title, message: None)
    assert windows.open_drawing_window(None, bad) is None


def test_export_pdf_has_the_paper_size_and_vector_content(qapp, window, tmp_path):
    standard(window)
    window.run("dimension_import_model", {})
    window.run("sheet_add", {"size": "A4", "orientation": "portrait"})
    target = tmp_path / "out.pdf"
    assert window.export_pdf(str(target))
    assert target.stat().st_size > 2000
    from PySide6.QtCore import QSize
    from PySide6.QtPdf import QPdfDocument

    pdf = QPdfDocument()
    assert pdf.load(str(target)) == QPdfDocument.Error.None_
    assert pdf.pageCount() == 2
    a3 = pdf.pagePointSize(0)
    a4 = pdf.pagePointSize(1)
    assert (round(a3.width() / 72 * 25.4), round(a3.height() / 72 * 25.4)) == (420, 297)
    assert (round(a4.width() / 72 * 25.4), round(a4.height() / 72 * 25.4)) == (210, 297)
    image = pdf.render(0, QSize(1400, 990))
    assert not image.isNull()
    dark = sum(1 for x in range(0, 1400, 2) for y in range(0, 990, 2) if image.pixelColor(x, y).value() < 160)
    assert dark > 400  # the frame, views and dimensions are really drawn
    pdf.close()
    raw = target.read_bytes()
    assert raw.startswith(b"%PDF")


def test_export_dxf_from_the_window(window, tmp_path):
    standard(window)
    window.run("dimension_import_model", {})
    target = tmp_path / "w.dxf"
    assert window.export_dxf(str(target))
    doc = ezdxf.readfile(target)
    layers = {e.dxf.layer for e in doc.modelspace()}
    assert {"VISIBLE", "DIMENSIONS", "TEXT", "BORDER"} <= layers


def test_rebuild_rereads_the_model(window, plate):
    standard(window)
    top = view_named(window, "上視")
    width_before = window.render.view_boxes[top["id"]]
    make_dimensioned_plate(plate, width=160.0)
    import os

    os.utime(plate, (plate.stat().st_atime + 5, plate.stat().st_mtime + 5))
    window.rebuild()
    box = window.render.view_boxes[top["id"]]
    assert (box[2] - box[0]) == pytest.approx((width_before[2] - width_before[0]) * 1.6)


# -- creation flows -----------------------------------------------------------------------------------------------


def test_new_drawing_from_a_part_opens_a_window_with_standard_views(qapp, plate, monkeypatch):
    monkeypatch.setattr(windows, "ask_drawing_setup", lambda parent, model: {"sheet_size": "A4", "orientation": "portrait", "projection": "third", "standard_views": True})
    win = windows.new_drawing_from_model(None, str(plate), None)
    pump(qapp)
    try:
        assert isinstance(win, DrawingWindow)
        sheet = win.drawing["sheets"][0]
        assert (sheet["size"], sheet["orientation"]) == ("A4", "portrait") and win.drawing["projection"] == "third"
        assert len(win.drawing["views"]) == 4 and win.drawing["model"]["path"] == str(plate)
    finally:
        win.close()
    monkeypatch.setattr(windows, "ask_drawing_setup", lambda parent, model: None)
    assert windows.new_drawing_from_model(None, str(plate), None) is None


def test_new_dialog_offers_drawing_and_flow_asks_for_the_model(qapp, plate, monkeypatch):
    from shincad.gui import new_document_dialog

    dialog = new_document_dialog.NewDocumentDialog()
    assert set(dialog.buttons) == {"part", "assembly", "drawing"}
    dialog.deleteLater()
    monkeypatch.setattr(windows, "ask_new_kind", lambda parent: "drawing")
    monkeypatch.setattr(windows, "ask_model_file", lambda parent: str(plate))
    monkeypatch.setattr(windows, "ask_drawing_setup", lambda parent, model: {"standard_views": False})
    win = windows.new_document_flow(None, None)
    pump(qapp)
    try:
        assert isinstance(win, DrawingWindow) and not win.drawing["views"]
    finally:
        win.close()


def test_part_window_makes_a_drawing_of_the_saved_part(qapp, plate, monkeypatch):
    pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")
    from shincad.gui.main_window import MainWindow

    part = MainWindow()
    part.show()
    pump(qapp)
    seen = {}
    monkeypatch.setattr(windows, "new_drawing_from_model", lambda settings, path, parent=None: seen.setdefault("path", path))
    monkeypatch.setattr(part.file_ui, "save", lambda: False)
    part.make_drawing()
    assert "path" not in seen  # unsaved and the save was cancelled
    part.controller.open(plate)
    part.make_drawing()
    assert seen["path"] == str(plate)
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    part.close()
    pump(qapp)


# -- assemblies -------------------------------------------------------------------------------------------------


def test_assembly_drawing_bom_and_balloon_tool(qapp, tmp_path, monkeypatch):
    path = make_assembly_file(tmp_path)
    win = windows.open_drawing_window(None, None, None, model_path=str(path), setup={"standard_views": True})
    pump(qapp)
    try:
        assert win.bom_action.isEnabled() and win.balloon_action.isEnabled() and not win.model_items_action.isEnabled()
        assert not win.run("dimension_import_model", {}).ok
        front = view_named(win, "前視")
        win.set_tool("bom")
        click(win, 400, 70)
        assert win.drawing["tables"][-1]["kind"] == "bom"
        win.set_tool("balloon")
        peg = sheet_point(win, front, 20 - 40, 8 + 10 - 4)  # inside the first peg (assembly centre is at x=40, z=14)
        click(win, *peg)
        assert win.drawing["balloons"] and win.drawing["balloons"][-1]["item"] in (1, 2)
        click(win, front["position"][0], front["position"][1], Qt.KeyboardModifier.ControlModifier)
        assert {b["item"] for b in win.drawing["balloons"]} == {1, 2}
        assert any(p.owner.startswith("table:") for p in win.render.prims)
    finally:
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
