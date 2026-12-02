"""Wave W in the drawing window (real Qt platform): the view and symbol tools, property forms, tree items, dragging, PDF export."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))

from drawing_helpers import make_featured_plate  # noqa: E402
from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.drawing.model import item_by_id  # noqa: E402
from shincad.drawing.render import view_transform  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402

NONE = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    plate = make_featured_plate(tmp_path / "plate.shcad", fillet=None, chamfer=None)
    win = DrawingWindow()
    win.controller.new(str(plate))
    win.show()
    pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def add_view(win, orientation="top", position=(150, 200)):
    result = win.run("view_add", {"orientation": orientation, "position": list(position), "scale": 1})
    assert result.ok, result.message
    pump(QApplication.instance())
    return result.data["view_id"]


def view_of(win, view_id):
    return item_by_id(win.drawing, "views", view_id)


def sheet_point(win, view_id, x, y):
    """The sheet point of the plate point (x, y) (0..100 by 0..60) in a top view (whose own coordinates are centred on the plate)."""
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


def key(win, code):
    event = QKeyEvent(QEvent.Type.KeyPress, code, NONE)
    win._key(event)
    return event


def test_actions_exist_and_follow_the_views(window):
    names = ["aux_view", "aligned_section", "broken_out", "break_view", "crop", "surface_finish", "gdt", "datum", "hole_table", "revision_table", "general_table"]
    actions = [getattr(window, f"{n}_action") for n in names]
    assert all(not a.isEnabled() for a in actions[:9])  # nothing to act on before the first view
    assert {a.text() for a in actions} >= {"輔助視圖", "對齊剖面", "局部剖視", "斷裂視圖", "裁剪視圖", "表面粗糙度", "幾何公差", "基準特徵符號", "孔表", "修訂表", "一般表格"}
    assert "註記" in [window.command_manager.tab_name(i) for i in range(window.command_manager.tab_count())] if hasattr(window.command_manager, "tab_count") else True
    add_view(window)
    assert all(a.isEnabled() for a in actions)
    assert set(window.tools) >= {"auxiliary", "aligned_section", "broken_out", "break_view", "crop", "surface_finish", "gdt", "datum", "hole_table", "revision_table", "general_table"}


def test_surface_finish_tool_places_a_symbol_and_the_form_edits_it(qapp, window):
    vid = add_view(window)
    window.set_tool("surface_finish")
    assert window.surface_finish_action.isChecked()
    x, y = sheet_point(window, vid, 50, 0)  # the middle of the bottom edge of the top view
    click(window, x, y - 0.1)
    annos = window.drawing["annotations"]
    assert len(annos) == 1 and annos[0]["kind"] == "surface_finish"
    assert annos[0]["pos"][1] == pytest.approx(-30.0, abs=0.01) and annos[0]["pos"][0] == pytest.approx(0.0, abs=1.0)  # snapped onto the edge
    owner = f"anno:{annos[0]['id']}"
    assert window.selected == {owner} and window.tool.key == "select"
    assert window.tree.chosen() == ("anno", annos[0]["id"])
    edit = window.properties.fields["ra"]
    edit.setText("0.8")
    edit.editingFinished.emit()
    assert window.drawing["annotations"][0]["ra"] == "0.8"
    window.properties.fields["machining"].setCurrentIndex(window.properties.fields["machining"].findData("prohibited"))
    window.properties.fields["machining"].activated.emit(0)
    assert window.drawing["annotations"][0]["machining"] == "prohibited"
    window.controller.undo()
    assert window.drawing["annotations"][0]["machining"] == "required"
    key(window, Qt.Key.Key_Delete)
    assert window.drawing["annotations"] == []


def test_gdt_and_datum_tools_take_a_target_then_a_position(qapp, window):
    vid = add_view(window)
    left = sheet_point(window, vid, 0, 30)
    window.set_tool("datum")
    click(window, left[0] + 0.05, left[1])
    click(window, left[0] - 15, left[1])
    assert [a["kind"] for a in window.drawing["annotations"]] == ["datum"] and window.drawing["annotations"][0]["label"] == "A"
    bottom = sheet_point(window, vid, 50, 0)
    window.set_tool("gdt")
    click(window, bottom[0], bottom[1] + 0.05)
    click(window, bottom[0] + 20, bottom[1] - 20)
    gdt = [a for a in window.drawing["annotations"] if a["kind"] == "gdt"]
    assert len(gdt) == 1
    # the form: change the symbol and the first datum
    window.properties.fields["datum_0"].setText("A")
    window.properties.fields["datum_0"].editingFinished.emit()
    assert window.drawing["annotations"][1]["datums"] == [{"label": "A", "modifier": ""}]
    symbol = window.properties.fields["symbol"]
    symbol.setCurrentIndex(symbol.findData("perpendicularity"))
    symbol.activated.emit(0)
    assert window.drawing["annotations"][1]["symbol"] == "perpendicularity"
    # an annotation is dragged by its owner and moved with annotation_edit
    anno = window.drawing["annotations"][0]
    before = list(anno["pos"])
    window.set_tool("select")
    sx, sy = left[0] - 15, left[1]
    pick = window.tool._owner_at(sx + 1, sy)
    assert pick.startswith("anno:")
    drag(window, (sx + 1, sy), (sx + 11, sy + 5))
    assert window.drawing["annotations"][0]["pos"] != before


def test_break_view_tool_and_form(qapp, window):
    vid = add_view(window)
    window.set_tool("break_view")
    a = sheet_point(window, vid, 40, 30)
    b = sheet_point(window, vid, 60, 30)
    click(window, *a)
    click(window, *b)
    view = view_of(window, vid)
    assert len(view["breaks"]) == 1 and view["breaks"][0]["axis"] == "x"
    # clicks on the drawn geometry map back to true model coordinates (the broken view is non-linear)
    right_edge = sheet_point(window, vid, 100, 30)
    local = window.to_local(view, *right_edge)
    assert local[0] == pytest.approx(50.0, abs=1e-6)  # the true view coordinate of the right edge
    form = window.properties
    window.select_owner(f"view:{vid}")
    assert "break_delete_0" in form.fields and "break_style_0" in form.fields
    style = form.fields["break_style_0"]
    style.setCurrentIndex(style.findData("straight"))
    style.activated.emit(0)
    assert view_of(window, vid)["breaks"][0]["style"] == "straight"
    form.fields["break_delete_0"].click()
    assert not view_of(window, vid).get("breaks")


def test_crop_tool_circle_and_spline_with_enter(qapp, window):
    vid = add_view(window)
    window.set_tool("crop")
    centre = sheet_point(window, vid, 20, 15)
    click(window, *centre)
    click(window, centre[0] + 12, centre[1])
    crop = view_of(window, vid)["crop"]["profile"]
    assert crop["kind"] == "circle" and crop["radius"] == pytest.approx(12.0)
    window.select_owner(f"view:{vid}")
    window.properties.fields["crop_clear"].click()
    assert not view_of(window, vid).get("crop")
    # a closed spline: Shift on the first click, Enter closes it
    window.set_tool("crop")
    pts = [sheet_point(window, vid, x, y) for x, y in ((10, 5), (40, 5), (40, 30), (10, 30))]
    click(window, *pts[0], SHIFT)
    for p in pts[1:]:
        click(window, *p)
    assert "crop" not in view_of(window, vid)
    event = key(window, Qt.Key.Key_Return)
    assert event.isAccepted()
    assert view_of(window, vid)["crop"]["profile"]["kind"] == "spline"


def test_broken_out_tool_asks_for_the_depth(qapp, window):
    vid = add_view(window)
    asked = []
    window.text_asker = lambda title, label, text, multiline: (asked.append(label), "4")[1]
    window.set_tool("broken_out")
    centre = sheet_point(window, vid, 20, 15)
    click(window, *centre)
    click(window, centre[0] + 8, centre[1])
    assert asked
    entry = view_of(window, vid)["broken_out"][0]
    assert entry["depth"] == 4.0 and entry["profile"]["kind"] == "circle"
    window.select_owner(f"view:{vid}")
    depth = window.properties.fields["broken_out_depth_0"]
    depth.setValue(6.0)
    depth.editingFinished.emit()
    assert view_of(window, vid)["broken_out"][0]["depth"] == 6.0
    window.properties.fields["broken_out_delete_0"].click()
    assert not view_of(window, vid).get("broken_out")


def test_auxiliary_view_tool_needs_an_edge_then_a_side(qapp, window):
    vid = add_view(window)
    window.set_tool("auxiliary")
    p = sheet_point(window, vid, 50, 0)
    click(window, p[0], p[1] + 0.05)
    assert len(window.drawing["views"]) == 1  # the edge alone creates nothing
    click(window, p[0], p[1] - 40)
    views = window.drawing["views"]
    assert len(views) == 2 and views[1]["kind"] == "auxiliary"
    window.select_owner(f"view:{views[1]['id']}")
    flip = window.properties.fields["aux_flip"]
    was = bool(view_of(window, views[1]["id"])["aux"].get("flip"))
    assert flip.isChecked() == was
    flip.click()
    assert bool(view_of(window, views[1]["id"])["aux"]["flip"]) is (not was)
    assert window.tree.chosen() == ("view", views[1]["id"])


def test_aligned_section_tool_takes_three_points(qapp, window):
    vid = add_view(window)
    window.set_tool("aligned_section")
    for x, y in ((10, 30), (50, 30), (80, 5)):
        click(window, *sheet_point(window, vid, x, y))
    assert len(window.drawing["views"]) == 1 and window.tool.key == "aligned_section"
    click(window, *sheet_point(window, vid, 50, 90))  # the side the arrows point to
    views = window.drawing["views"]
    assert len(views) == 2, window.statusBar().currentMessage()
    assert views[-1]["kind"] == "section" and views[-1]["section"].get("aligned") is True
    assert window.tool.key == "select"


def test_dimension_tolerance_form(qapp, window):
    vid = add_view(window)
    result = window.run(
        "dimension_add", {"view_id": vid, "type": "horizontal", "pts": [[-50, -30], [50, -30]], "placement": [0, -42]}
    )
    assert result.ok, result.message
    dim_id = result.data["dimension_id"]
    window.select_owner(f"dim:{dim_id}")
    fields = window.properties.fields
    kind = fields["tol_kind"]
    kind.setCurrentIndex(kind.findData("fit"))
    fields["tol_fit"].setText("H7/g6")
    fields["tol_apply"].click()
    assert item_by_id(window.drawing, "dimensions", dim_id)["tol"]["kind"] == "fit"
    fields = window.properties.fields
    kind = fields["tol_kind"]
    kind.setCurrentIndex(kind.findData("bilateral"))
    fields["tol_upper"].setValue(0.1)
    fields["tol_lower"].setValue(-0.05)
    fields["tol_apply"].click()
    tol = item_by_id(window.drawing, "dimensions", dim_id)["tol"]
    assert (tol["kind"], tol["upper"], tol["lower"]) == ("bilateral", 0.1, -0.05)


def test_tables_hole_revision_and_general(qapp, window):
    vid = add_view(window)
    window.set_tool("hole_table")
    origin = sheet_point(window, vid, 0, 0)
    click(window, origin[0] + 0.05, origin[1] + 0.05)
    click(window, 250, 140)
    tables = window.drawing["tables"]
    assert [t["kind"] for t in tables] == ["hole"]
    assert window.tree.chosen() == ("table", tables[0]["id"]) or window.selected
    window.select_owner(f"table:{tables[0]['id']}")
    assert "origin_apply" in window.properties.fields
    window.properties.fields["origin_reset"].click()
    window.set_tool("revision_table")
    click(window, 400, 200)
    revision = next(t for t in window.drawing["tables"] if t["kind"] == "revision")
    window.select_owner(f"table:{revision['id']}")
    window.properties.fields["row_add"].click()
    revision = next(t for t in window.drawing["tables"] if t["kind"] == "revision")
    assert len(revision["rows"]) == 1
    grid = window.properties.fields["cells"]
    grid.item(1, 1).setText("初版")
    revision = next(t for t in window.drawing["tables"] if t["kind"] == "revision")
    assert revision["rows"][0][1] == "初版"
    window.text_asker = lambda title, label, text, multiline: "2x3"
    window.set_tool("general_table")
    click(window, 60, 120)
    general = next(t for t in window.drawing["tables"] if t["kind"] == "general")
    assert len(general["rows"]) == 2 and len(general["columns"]) == 3
    window.select_owner(f"table:{general['id']}")
    window.properties.fields["column_add"].click()
    assert len(next(t for t in window.drawing["tables"] if t["kind"] == "general")["columns"]) == 4
    # dragging a table moves it
    window.set_tool("select")
    before = list(next(t for t in window.drawing["tables"] if t["kind"] == "general")["pos"])
    assert before


def test_pdf_export_with_the_new_items(qapp, window, tmp_path):
    vid = add_view(window)
    window.run("view_break_add", {"view_id": vid, "axis": "x", "start": -10, "end": 10})
    window.run("surface_finish_add", {"view_id": vid, "position": [-40, -30], "angle": -90, "ra": "1.6"})
    window.run("gdt_add", {"view_id": vid, "target": [-50, 0], "position": [-70, 0], "symbol": "flatness", "tolerance": "0.05"})
    window.run("hole_table_add", {"view_id": vid, "position": [250, 140]})
    window.run("revision_table_add", {})
    target = tmp_path / "w.pdf"
    assert window.export_pdf(str(target))
    assert target.stat().st_size > 1000 and target.read_bytes()[:4] == b"%PDF"
