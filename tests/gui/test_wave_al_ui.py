"""Wave AL in the drawing window (real Qt platform): sheet-format editing, layers, drawing sketch, weld symbols, balloons, BOM options, display."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))

import ezdxf  # noqa: E402
from drawing_helpers import make_assembly_file, make_featured_plate  # noqa: E402
from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.drawing.model import item_by_id  # noqa: E402
from shincad.drawing.render import view_transform  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.drawing import al_forms, al_install, al_tools  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402

NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


def make_window(qapp, model: Path, monkeypatch):
    win = DrawingWindow()
    win.controller.new(str(model))
    win.show()
    pump(qapp, 5)
    return win


def close(win, qapp, monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    plate = make_featured_plate(tmp_path / "plate.shcad", fillet=None, chamfer=None)
    win = make_window(qapp, plate, monkeypatch)
    yield win
    close(win, qapp, monkeypatch)


@pytest.fixture
def asm_window(qapp, tmp_path, monkeypatch):
    win = make_window(qapp, make_assembly_file(tmp_path), monkeypatch)
    yield win
    close(win, qapp, monkeypatch)


def add_view(win, orientation="top", position=(150, 200), **extra):
    result = win.run("view_add", {"orientation": orientation, "position": list(position), "scale": 1, **extra})
    assert result.ok, result.message
    pump(QApplication.instance())
    return result.data["view_id"]


def view_of(win, view_id):
    return item_by_id(win.drawing, "views", view_id)


def sheet_point(win, view_id, x, y):
    view = view_of(win, view_id)
    to_paper, _scale = view_transform(win.drawing, view, win.geometry(view))
    return to_paper((x - 50.0, y - 30.0))


def click(win, x, y, mods=NONE):
    win.view.mouse_event.emit("press", x, y, mods)
    win.view.mouse_event.emit("release", x, y, mods)


def drag(win, a, b):
    win.view.mouse_event.emit("press", a[0], a[1], NONE)
    win.view.mouse_event.emit("move", (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, NONE)
    win.view.mouse_event.emit("move", b[0], b[1], NONE)
    win.view.mouse_event.emit("release", b[0], b[1], NONE)


def dec(text: str) -> str:
    import re

    return re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), text)


# -- structure -------------------------------------------------------------------------------------------------------------------------


def test_actions_tabs_and_tools_exist(window):
    tabs = window.command_manager.tab_names()
    assert "工程圖草圖" in tabs and "圖頁格式" in tabs
    al = window.al
    assert {a.text() for a in al.sketch_actions} == {"草圖直線", "草圖矩形", "草圖圓", "草圖圓弧", "草圖文字", "填充範圍"}
    assert {"熔接符號", "除料清單表", "自動零件號球"} <= {a.text() for a in window.command_manager.actions_in("註記")}
    assert set(window.tools) >= set(al.tool_actions)
    assert not al.weld_action.isEnabled() and not al.auto_balloon_action.isEnabled() and not al.cutlist_action.isEnabled()
    add_view(window)
    assert al.weld_action.isEnabled()
    assert not al.auto_balloon_action.isEnabled()  # a part drawing has no balloons


# -- sheet format ---------------------------------------------------------------------------------------------------------------------


def test_edit_sheet_format_with_a_logo_and_linked_properties(qapp, window, tmp_path, monkeypatch):
    from test_wave_al import png_bytes  # type: ignore[import-not-found]

    add_view(window)
    window.run("drawing_properties", {"material": "AL6061", "company": "新軟", "number": "P-001"})
    assert not window.al.editing_format and "format" not in window.drawing["sheets"][0]
    window.al.start_format_edit()
    assert window.al.editing_format and window.al.edit_format_action.isChecked()
    sheet = window.drawing["sheets"][0]
    assert sheet["format"]["name"].startswith("CNS")
    assert not window.render.view_boxes  # the views are hidden while the format is edited
    assert any(p.owner.startswith("ftext:") for p in window.render.prims)
    assert window.al.format_text_action.isEnabled() and window.al.format_exit_action.isEnabled()
    # a text tool asks for the text and puts it where it was clicked
    monkeypatch.setattr(window, "text_asker", lambda title, label, text, multiline: '材質 $PRP:"材質"')
    window.set_tool("fmt_text")
    assert window.al.format_text_action.isChecked()
    cx, cy = sheet_xy(window, -150, 20)
    click(window, cx, cy)
    texts = sheet["format"]["texts"]
    assert texts[-1]["text"] == '材質 $PRP:"材質"' and window.selected == {f"ftext:{texts[-1]['id']}"}
    form = window.properties
    link = form.fields["link"]
    link.setCurrentIndex(link.findData("公司"))
    link.activated.emit(0)
    assert window.drawing["sheets"][0]["format"]["texts"][-1]["text"].endswith('$PRP:"公司"')
    # a line, then a logo
    window.set_tool("fmt_line")
    a, b = sheet_xy(window, -120, 40), sheet_xy(window, -80, 40)
    lines_before = len(window.drawing["sheets"][0]["format"]["lines"])
    click(window, *a)
    click(window, *b)
    assert len(window.drawing["sheets"][0]["format"]["lines"]) == lines_before + 1
    logo = tmp_path / "logo.png"
    logo.write_bytes(png_bytes(60, 30))
    monkeypatch.setattr(al_tools, "pick_image", lambda parent: str(logo))
    window.set_tool("fmt_logo")
    click(window, *sheet_xy(window, -175, 38))
    images = window.drawing["sheets"][0]["format"]["images"]
    assert len(images) == 1 and images[0]["width"] == 30 and images[0]["height"] == pytest.approx(15.0)
    assert window.selected == {f"fimg:{images[0]['id']}"}
    # the property form of the logo resizes it, dragging moves it
    width = window.properties.fields["width"]
    width.setValue(20)
    width.editingFinished.emit()
    assert window.drawing["sheets"][0]["format"]["images"][0]["width"] == 20
    before = list(window.drawing["sheets"][0]["format"]["images"][0]["pos"])
    window.set_tool("select")
    window.select_owner("")
    inside = sheet_xy(window, -175 + 5, 38 + 3)
    assert window.tool._owner_at(*inside) == f"fimg:{images[0]['id']}"
    drag(window, inside, (inside[0] + 10, inside[1] + 4))
    after = window.drawing["sheets"][0]["format"]["images"][0]["pos"]
    assert after[0] == pytest.approx(before[0] + 10) and after[1] == pytest.approx(before[1] + 4)
    # delete with the Delete key; leaving the edit mode brings the views back and the logo is on the sheet
    window.view.key_pressed.emit(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, NONE))
    assert not window.drawing["sheets"][0]["format"]["images"]
    window.al.format_exit_action.trigger()
    pump(qapp)
    assert not window.al.editing_format and window.render.view_boxes and window.pdf_action.isEnabled()
    assert any(p.text == "AL6061" for p in window.render.prims if p.kind == "text")  # the linked property shows its value
    assert any(p.kind == "text" and p.text.startswith("材質 AL6061") for p in window.render.prims)


def sheet_xy(win, rel_x, rel_y):
    """Sheet point of a format coordinate (relative to the lower right corner of the border)."""
    from shincad.drawing.sheet_format import border_corner

    cx, cy = border_corner(win.drawing["sheets"][0])
    return cx + rel_x, cy + rel_y


def test_format_file_save_load_and_the_setup_dialog(qapp, window, tmp_path, monkeypatch):
    window.al.start_format_edit()
    window.al.stop_format_edit()
    target = tmp_path / "mine.shdrt"
    monkeypatch.setattr(al_install, "pick_format_path", lambda parent, save, suggested="": str(target))
    window.al.save_format()
    assert target.is_file()
    window.run("sheet_format_clear", {})
    assert "format" not in window.drawing["sheets"][0]
    window.al.load_format()
    assert window.drawing["sheets"][0]["format"]["name"].startswith("CNS")
    # the sheet form lists the built-in formats and applies one
    window.select_owner("")
    window.tree.choose("sheet", window.drawing["sheets"][0]["id"])
    window._tree_chosen("sheet", window.drawing["sheets"][0]["id"])
    combo = window.properties.fields["format_builtin"]
    combo.setCurrentIndex(combo.findData("ISO A2"))
    window.properties.fields["format_apply"].click()
    assert window.drawing["sheets"][0]["size"] == "A2" and any(t["text"] == "Material" for t in window.drawing["sheets"][0]["format"]["texts"])
    window.properties.fields["prop_new_name"].setText("客戶")
    window.properties.fields["prop_new_value"].setText("ACME")
    window.properties.fields["prop_add"].click()
    assert window.drawing["properties"] == {"客戶": "ACME"}
    # the creation dialog offers the built-in formats
    from shincad.gui.drawing.setup_dialog import DrawingSetupDialog

    dialog = DrawingSetupDialog(str(tmp_path / "x.shcad"))
    assert [dialog.sheet_format.itemData(i) for i in range(dialog.sheet_format.count())] == ["", "CNS", "ISO"]
    dialog.sheet_format.setCurrentIndex(2)
    assert dialog.values()["sheet_format"] == "ISO"
    dialog.deleteLater()


# -- layers ---------------------------------------------------------------------------------------------------------------------------------


def test_layer_dialog_assign_and_dxf_pdf(qapp, window, tmp_path, monkeypatch):
    vid = add_view(window)
    window.run("dimension_import_model", {})
    note = window.run("note_add", {"text": "不列印的備註", "position": [40, 60], "sheet_id": window.sheet_id}).data["note_id"]
    dialog = window.al.layers_dialog()
    pump(qapp)
    dialog.add_button.click()
    dialog.add_button.click()
    assert [l["name"] for l in window.drawing["layers"]] == ["圖層1", "圖層2"]
    monkeypatch.setattr(al_forms, "pick_color", lambda parent, current: "#ff0000")
    dialog.table.cellWidget(0, 1).click()
    assert window.drawing["layers"][0]["color"] == "#ff0000"
    linetype = dialog.table.cellWidget(0, 2)
    linetype.setCurrentIndex(linetype.findData("dashed"))
    linetype.activated.emit(0)
    assert window.drawing["layers"][0]["linetype"] == "dashed"
    check = dialog.table.cellWidget(1, 4).layout().itemAt(0).widget()
    check.click()
    assert window.drawing["layers"][1]["print"] is False
    dialog.table.item(1, 0).setText("草稿")
    assert window.drawing["layers"][1]["name"] == "草稿"
    # the selected note gets the layer through the property form
    window.select_owner(f"note:{note}")
    combo = window.properties.fields["layer"]
    combo.setCurrentIndex(combo.findData("草稿"))
    combo.activated.emit(0)
    assert item_by_id(window.drawing, "notes", note)["layer"] == "草稿"
    dim = window.drawing["dimensions"][0]["id"]
    window.select_owner(f"dim:{dim}")
    combo = window.properties.fields["layer"]
    combo.setCurrentIndex(combo.findData("圖層1"))
    combo.activated.emit(0)
    # the screen draws the layer in its colour, the DXF has the layers, the PDF leaves the non-printing one out
    assert window.scene.layer_colors["圖層1"] == "#ff0000"
    assert window.run("drawing_export_dxf", {"path": str(tmp_path / "out.dxf"), "sheet_id": window.sheet_id}).ok
    doc = ezdxf.readfile(tmp_path / "out.dxf")
    layers = {dec(layer.dxf.name): layer for layer in doc.layers}
    assert layers["圖層1"].dxf.color == 1 and layers["草稿"].dxf.plot == 0
    from shincad.drawing.layers import printable

    assert "不列印的備註" not in [p.text for p in printable(window.controller.render(window.sheet_id)).prims if p.kind == "text"]
    pdf = tmp_path / "out.pdf"
    assert window.export_pdf(str(pdf)) and pdf.stat().st_size > 1000
    dialog.close()
    pump(qapp)
    window.run("layer_delete", {"name": "圖層1"})
    assert window.drawing["layers"][0]["name"] == "草稿"
    _ = vid


# -- drawing sketch ---------------------------------------------------------------------------------------------------------------------


def test_sketch_tools_in_a_view_and_on_the_sheet(qapp, window, monkeypatch):
    vid = add_view(window)
    inside = sheet_point(window, vid, 20, 15)
    window.set_tool("sk_line")
    assert window.al.sketch_actions[0].isChecked()
    click(window, *inside)
    click(window, inside[0] + 15, inside[1] + 5)
    items = window.drawing["sketch_items"]
    assert len(items) == 1 and items[0]["kind"] == "line" and items[0]["view"] == vid
    assert items[0]["p2"][0] - items[0]["p1"][0] == pytest.approx(15.0)  # view coordinates at scale 1
    assert window.selected == {f"dsk:{items[0]['id']}"} and window.properties.fields["style"] is not None
    window.set_tool("sk_rect")
    click(window, 40, 40)
    click(window, 70, 60)
    window.set_tool("sk_circle")
    click(window, 100, 100)
    click(window, 110, 100)
    window.set_tool("sk_arc")
    click(window, 200, 100)
    click(window, 210, 100)
    click(window, 200, 110)
    monkeypatch.setattr(window, "text_asker", lambda title, label, text, multiline: "草圖備註")
    window.set_tool("sk_text")
    click(window, 150, 40)
    kinds = [i["kind"] for i in window.drawing["sketch_items"]]
    assert kinds == ["line", "rect", "circle", "arc", "text"]
    assert all("view" not in i for i in window.drawing["sketch_items"][1:])
    arc = window.drawing["sketch_items"][3]
    assert arc["radius"] == pytest.approx(10.0) and arc["start"] == pytest.approx(0.0) and arc["end"] == pytest.approx(90.0)
    window.set_tool("sk_hatch")
    for p in ((20, 150), (60, 150), (60, 180)):
        click(window, *p)
    window.view.mouse_event.emit("double", 60, 180, NONE)  # the double click replaces the last press
    assert window.drawing["sketch_items"][-1]["kind"] == "hatch" and len(window.drawing["sketch_items"][-1]["pts"]) == 3
    assert window.tool.key == "select"
    prims = [p for p in window.render.prims if p.owner.startswith("dsk:")]
    assert any(p.kind == "text" and p.text == "草圖備註" for p in prims) and sum(p.layer == "HATCH" for p in prims) >= 3
    # the form edits the entity, dragging moves it, Delete removes it
    circle = window.drawing["sketch_items"][2]
    window.select_owner(f"dsk:{circle['id']}")
    radius = window.properties.fields["radius"]
    radius.setValue(7)
    radius.editingFinished.emit()
    assert item_by_id(window.drawing, "sketch_items", circle["id"])["radius"] == 7
    window.set_tool("select")
    edge = (100 + 7, 100)
    drag(window, edge, (edge[0] + 12, edge[1] + 6))
    moved = item_by_id(window.drawing, "sketch_items", circle["id"])
    assert moved["center"][0] == pytest.approx(112.0) and moved["center"][1] == pytest.approx(106.0)
    window.view.key_pressed.emit(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, NONE))
    assert circle["id"] not in [i["id"] for i in window.drawing["sketch_items"]]
    # a sketch line in the view follows the view when it is dragged
    line = window.drawing["sketch_items"][0]
    owner = f"dsk:{line['id']}"
    before = [p for p in window.render.prims if p.owner == owner][0].pts[0]
    window.run("view_edit", {"view_id": vid, "position": [view_of(window, vid)["position"][0] + 10, view_of(window, vid)["position"][1]]})
    assert [p for p in window.render.prims if p.owner == owner][0].pts[0][0] == pytest.approx(before[0] + 10)
    assert any(item.text(0).startswith("草圖") for item in window.tree.findItems("草圖*", Qt.MatchFlag.MatchWildcard | Qt.MatchFlag.MatchRecursive))


# -- weld symbols ---------------------------------------------------------------------------------------------------------------------------


def test_weld_tool_and_form(qapp, window):
    vid = add_view(window)
    window.set_tool("weld")
    assert window.al.weld_action.isChecked()
    joint = sheet_point(window, vid, 0, 30)
    click(window, joint[0] + 0.05, joint[1])
    click(window, joint[0] - 25, joint[1] - 20)
    annos = [a for a in window.drawing["annotations"] if a["kind"] == "weld"]
    assert len(annos) == 1 and annos[0]["arrow_side"] == "fillet" and annos[0]["target"][0] == pytest.approx(-50.0, abs=0.5)
    assert window.selected == {f"anno:{annos[0]['id']}"} and window.tool.key == "select"
    form = window.properties.fields
    other = form["other_side"]
    other.setCurrentIndex(other.findData("v"))
    other.activated.emit(0)
    assert window.drawing["annotations"][0]["other_side"] == "v"
    form["all_around"].click()
    form["field"].click()
    form["arrow_length"].setText("60")
    form["arrow_length"].editingFinished.emit()
    record = window.drawing["annotations"][0]
    assert record["all_around"] and record["field"] and record["arrow_length"] == "60"
    form["both_sides"].click()
    assert window.drawing["annotations"][0]["arrow_side"] == window.drawing["annotations"][0]["other_side"]
    assert any(i.text(0).startswith("熔接符號") for i in window.tree.findItems("熔接符號*", Qt.MatchFlag.MatchWildcard | Qt.MatchFlag.MatchRecursive))
    # dragging the symbol moves its reference line
    window.set_tool("select")
    before = list(window.drawing["annotations"][0]["pos"])
    start = (joint[0] - 25 + 12, joint[1] - 20)
    owner = window.tool._owner_at(*start)
    assert owner == f"anno:{annos[0]['id']}"
    drag(window, start, (start[0] + 8, start[1] - 3))
    assert window.drawing["annotations"][0]["pos"][0] == pytest.approx(before[0] + 8)


# -- assembly: balloons, BOM options -----------------------------------------------------------------------------------------------------


def test_auto_balloons_and_bom_options(qapp, asm_window):
    win = asm_window
    ids = win.run("view_standard_add", {}).data
    pump(qapp)
    assert win.al.auto_balloon_action.isEnabled() and win.al.auto_stack_action.isEnabled()
    win.select_owner(f"view:{ids['top']}")
    win.al.auto_balloon_action.trigger()
    assert len(win.drawing["balloons"]) == 2 and "stack" not in win.drawing["balloons"][0]
    win.run("view_edit", {"view_id": ids["front"], "scale": "1:20"})
    win.select_owner(f"view:{ids['front']}")
    win.al.auto_stack_action.trigger()
    assert [b.get("stack") for b in win.drawing["balloons"] if b["view"] == ids["front"]] == [[2]]
    table = win.run("bom_add", {}).data["table_id"]
    win.select_owner(f"table:{table}")
    fields = win.properties.fields
    mode = fields["bom_mode"]
    mode.setCurrentIndex(mode.findData("indented"))
    mode.activated.emit(0)
    assert item_by_id(win.drawing, "tables", table)["bom"]["mode"] == "indented"
    columns = fields["bom_columns"]  # the form was rebuilt by the command: fetch the new widgets
    columns = win.properties.fields["bom_columns"]
    entries = {columns.item(i).data(Qt.ItemDataRole.UserRole): columns.item(i) for i in range(columns.count())}
    assert {"item", "name", "qty", "file", "description", "material"} == set(entries)
    entries["material"].setCheckState(Qt.CheckState.Checked)
    assert [c["key"] for c in item_by_id(win.drawing, "tables", table)["bom"]["columns"]] == ["item", "name", "qty", "file", "material"]
    win.properties.fields["bom_new_column"].setText("熱處理")
    win.properties.fields["bom_add_column"].click()
    keys = [c["key"] for c in item_by_id(win.drawing, "tables", table)["bom"]["columns"]]
    assert keys[-1] == "custom:熱處理"
    grid = win.properties.fields["bom_cells"]
    assert grid.rowCount() == 2 and grid.columnCount() == 6
    grid.item(1, 5).setText("滲碳")
    assert item_by_id(win.drawing, "tables", table)["bom"]["values"]
    texts = [p.text for p in win.render.prims if p.owner == f"table:{table}" and p.kind == "text"]
    assert "滲碳" in texts and "熱處理" in texts
    win.properties.fields["bom_reset"].click()
    assert "bom" not in item_by_id(win.drawing, "tables", table)


# -- weldment cut list ---------------------------------------------------------------------------------------------------------------


def test_cutlist_table_tool(qapp, tmp_path, monkeypatch):
    from test_wave_ac_cutlist_table import _frame_part  # type: ignore[import-not-found]

    win = make_window(qapp, _frame_part(tmp_path / "frame.shcad"), monkeypatch)
    try:
        assert win.al.cutlist_action.isEnabled()
        win.set_tool("cutlist_table")
        assert win.al.cutlist_action.isChecked()
        click(win, 250, 100)
        tables = [t for t in win.drawing["tables"] if t["kind"] == "cutlist"]
        assert len(tables) == 1 and tables[0]["pos"] == [250.0, 100.0] and win.tool.key == "select"
        assert any(p.kind == "text" and p.text == "項次" for p in win.render.prims if p.owner == f"table:{tables[0]['id']}")
    finally:
        close(win, qapp, monkeypatch)


# -- display -----------------------------------------------------------------------------------------------------------------------------------


def test_view_form_display_styles_tangent_threads_and_shading(qapp, window):
    vid = add_view(window, "iso")
    window.select_owner(f"view:{vid}")
    fields = window.properties.fields
    display = fields["display"]
    assert [display.itemData(i) for i in range(display.count())] == ["hidden_removed", "hidden_dashed", "wireframe", "shaded"]
    assert display.itemText(3) == "帶邊線塗彩"
    display.setCurrentIndex(3)
    display.activated.emit(0)
    assert view_of(window, vid)["display"] == "shaded"
    assert any(p.kind == "fill" for p in window.render.prims)
    assert any(p.kind == "fill" for p in window.scene.render_data.prims)
    tangent = window.properties.fields["tangent_style"]
    assert [tangent.itemData(i) for i in range(tangent.count())] == ["visible", "dashed", "removed"] and tangent.currentData() == "removed"
    tangent.setCurrentIndex(1)
    tangent.activated.emit(0)
    assert view_of(window, vid)["tangent_style"] == "dashed"
    threads = window.properties.fields["threads"]
    assert threads.isChecked()
    threads.click()
    assert view_of(window, vid)["threads"] is False
    window.controller.undo()
    assert view_of(window, vid).get("threads", True) is True
    # exploded state and configuration are in the form of an assembly / configured part (Wave N / Z): the assembly one here
    assert "exploded" not in window.properties.fields  # a part drawing has no exploded state


def test_view_form_of_an_assembly_has_the_exploded_state(qapp, asm_window):
    win = asm_window
    vid = add_view(win, "front")
    win.select_owner(f"view:{vid}")
    assert "exploded" in win.properties.fields and "tangent_style" in win.properties.fields
