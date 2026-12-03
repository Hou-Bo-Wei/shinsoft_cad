"""Wave AL (drawing productivity): sheet formats, layers, drawing sketches, weld symbols, auto balloons, BOM options, display styles."""

from __future__ import annotations

import base64
import struct
import zlib

import ezdxf
import pytest
from drawing_helpers import make_assembly_file, make_dimensioned_plate

from shincad.core.session import Session
from shincad.drawing import sheet_format
from shincad.drawing.fileio import load_drawing, new_drawing_document, save_drawing
from shincad.drawing.model import item_by_id
from shincad.drawing.render import border_rect, render_sheet, title_block_box


def dec(text: str) -> str:
    """R2000 DXF files write non-Latin characters as backslash-U-plus-hex escapes (AutoCAD reads them back; ezdxf does not)."""
    import re

    return re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), text)


def ok(result):
    assert result.ok, result.message
    return result.data


def png_bytes(w: int = 40, h: int = 20, rgb: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


@pytest.fixture()
def plate(tmp_path):
    return make_dimensioned_plate(tmp_path / "plate.shcad")


@pytest.fixture()
def drawing(plate):
    return Session(new_drawing_document(str(plate)))


def texts(render, owner_prefix=""):
    return [p.text for p in render.prims if p.kind == "text" and p.owner.startswith(owner_prefix)]


# -- 1. sheet format --------------------------------------------------------------------------------------------------------


def test_builtin_formats_cover_the_papers_and_standards():
    names = sheet_format.builtin_format_names()
    assert {"CNS", "ISO", "CNS A4", "CNS A0", "ISO A3", "ISO A1"} <= set(names)
    assert len(names) == 12
    cns = sheet_format.builtin_format("CNS A3")
    assert cns["size"] == "A3" and cns["lines"] and any(t["text"] == "$PRP:\"材質\"" for t in cns["texts"])
    assert any(t["text"] == "Material" for t in sheet_format.builtin_format("ISO A3")["texts"])
    with pytest.raises(Exception):
        sheet_format.builtin_format("DIN A3")


def test_applied_format_renders_the_same_values_as_the_fixed_block(drawing):
    ok(drawing.execute("drawing_properties", {"company": "新軟", "number": "P-001", "material": "AL6061", "author": "小明", "name": "底板"}))
    before = render_sheet(drawing.document.drawing_data)
    legacy = {t for t in texts(before) if t}
    ok(drawing.execute("sheet_format_apply", {"format": "CNS"}))
    after = render_sheet(drawing.document.drawing_data)
    assert {"新軟", "P-001", "AL6061", "小明", "底板", "圖頁", "1/1"} <= {t for t in texts(after)}
    assert legacy <= {t for t in texts(after)}  # every label and value of the old block is still there
    x0, y0, x1, y1 = title_block_box(drawing.document.drawing_data["sheets"][0])
    lines = [p for p in after.prims if p.kind == "line" and p.layer == "BORDER"]
    assert any(abs(p.pts[0][0] - x0) < 1e-6 or abs(p.pts[1][0] - x0) < 1e-6 for p in lines)  # the block sits where the old one did


def test_linked_property_follows_the_drawing_and_the_part_material(drawing):
    ok(drawing.execute("sheet_format_apply", {"format": "ISO"}))
    ok(drawing.execute("sheet_format_text_add", {"position": [200, 100], "text": '材質：$PRP:"材質"　檔案：$PRP:"檔案名稱"　$PRP:"客戶"'}))
    ok(drawing.execute("drawing_property_set", {"name": "客戶", "value": "ACME"}))
    ok(drawing.execute("drawing_properties", {"material": "SUS304"}))
    render = render_sheet(drawing.document.drawing_data)
    assert "材質：SUS304　檔案：plate　ACME" in texts(render)
    ok(drawing.execute("drawing_property_set", {"name": "客戶", "value": ""}))
    assert "材質：SUS304　檔案：plate　" in texts(render_sheet(drawing.document.drawing_data))
    assert not drawing.execute("drawing_property_set", {"name": "材質", "value": "x"}).ok  # built-in names are not custom properties


def test_sheet_numbers_follow_the_sheet_list(drawing):
    ok(drawing.execute("sheet_format_apply", {"format": "CNS"}))
    second = ok(drawing.execute("sheet_add", {}))["sheet_id"]
    ok(drawing.execute("sheet_format_apply", {"format": "CNS", "sheet_id": second}))
    data = drawing.document.drawing_data
    assert "1/2" in texts(render_sheet(data, data["sheets"][0]["id"])) and "2/2" in texts(render_sheet(data, second))


def test_editing_a_sheet_with_the_fixed_block_starts_from_the_cns_format(drawing):
    data = drawing.document.drawing_data
    assert "format" not in data["sheets"][0]
    item = ok(drawing.execute("sheet_format_line_add", {"p1": [100, 20], "p2": [100, 40], "width": 0.5}))["item_id"]
    fmt = data["sheets"][0]["format"]
    assert fmt["name"].startswith("CNS") and any(line["id"] == item for line in fmt["lines"])
    x1, y0 = sheet_format.border_corner(data["sheets"][0])
    assert fmt["lines"][-1]["a"] == pytest.approx([100 - x1, 20 - y0])  # stored relative to the lower right corner
    ok(drawing.execute("sheet_format_item_edit", {"item_id": item, "p1": [110, 20], "p2": [110, 44]}))
    edit = render_sheet(data, edit_format=True)
    owners = {p.owner for p in edit.prims}
    assert f"fline:{item}" in owners and not edit.view_boxes
    ok(drawing.execute("sheet_format_item_delete", {"item_id": item}))
    assert not drawing.execute("sheet_format_item_delete", {"item_id": item}).ok


def test_logo_image_is_stored_in_the_drawing_and_survives_save_and_dxf(tmp_path, drawing):
    logo = tmp_path / "logo.png"
    logo.write_bytes(png_bytes(40, 20))
    result = ok(drawing.execute("sheet_format_image_add", {"path": str(logo), "position": [200, 50], "width": 30}))
    assert result["size_mm"] == pytest.approx([30.0, 15.0])  # the height follows the picture's proportions
    data = drawing.document.drawing_data
    render = render_sheet(data)
    images = [p for p in render.prims if p.kind == "image"]
    assert len(images) == 1 and render.images[images[0].text][0] == logo.read_bytes()
    target = tmp_path / "saved.shdrw"
    save_drawing(drawing.document, target)
    loaded = load_drawing(target)
    assert len([p for p in render_sheet(loaded.drawing_data).prims if p.kind == "image"]) == 1
    from shincad.drawing.dxf import export_dxf

    dxf = tmp_path / "out" / "sheet.dxf"
    export_dxf(data, dxf)
    doc = ezdxf.readfile(dxf)
    assert len(list(doc.modelspace().query("IMAGE"))) == 1
    assert list((tmp_path / "out").glob("logo_*.png"))
    assert not drawing.execute("sheet_format_image_add", {"path": str(tmp_path / "missing.png"), "position": [10, 10]}).ok


def test_format_template_file_roundtrip_and_picking_one_when_creating(tmp_path, drawing):
    ok(drawing.execute("sheet_format_apply", {"format": "ISO A2"}))
    assert drawing.document.drawing_data["sheets"][0]["size"] == "A2"
    ok(drawing.execute("sheet_format_text_add", {"position": [300, 60], "text": '公司：$PRP:"公司"'}))
    path = tmp_path / "company.shdrt"
    ok(drawing.execute("sheet_format_save", {"path": str(path)}))
    assert path.is_file()
    fresh = Session(new_drawing_document("", sheet_format=str(path)))
    sheet = fresh.document.drawing_data["sheets"][0]
    assert sheet["size"] == "A2" and any("公司：" in t["text"] for t in sheet["format"]["texts"])
    created = new_drawing_document("", sheet_format="CNS A4", sheet_size="A3")
    assert created.drawing_data["sheets"][0]["size"] == "A4"
    other = Session(new_drawing_document(""))
    ok(other.execute("sheet_format_apply", {"format": str(path), "keep_size": True}))
    assert other.document.drawing_data["sheets"][0]["size"] == "A3"
    assert not other.execute("sheet_format_apply", {"format": str(tmp_path / "nope.shdrt")}).ok
    bad = tmp_path / "bad.shdrt"
    bad.write_text("{}", encoding="utf-8")
    assert not other.execute("sheet_format_apply", {"format": str(bad)}).ok
    ok(other.execute("sheet_format_clear", {}))
    assert "format" not in other.document.drawing_data["sheets"][0]


def test_undo_restores_the_fixed_block(drawing):
    ok(drawing.execute("sheet_format_apply", {"format": "CNS"}))
    assert drawing.undo()
    assert "format" not in drawing.document.drawing_data["sheets"][0]


# -- 2. layers ---------------------------------------------------------------------------------------------------------------


def _view_with_dimension(drawing):
    ids = ok(drawing.execute("view_standard_add", {}))
    ok(drawing.execute("dimension_import_model", {}))
    return ids


def test_layers_move_items_and_reach_the_dxf(tmp_path, drawing):
    ids = _view_with_dimension(drawing)
    data = drawing.document.drawing_data
    ok(drawing.execute("layer_add", {"name": "標註", "color": "#ff0000", "linetype": "dashed"}))
    ok(drawing.execute("layer_add", {"name": "備註", "color": "#00ff00", "print": False}))
    note = ok(drawing.execute("note_add", {"text": "備註文字", "position": [40, 60]}))["note_id"]
    dim = data["dimensions"][0]["id"]
    ok(drawing.execute("layer_assign", {"items": [f"dim:{dim}"], "layer": "標註"}))
    ok(drawing.execute("layer_assign", {"items": [f"note:{note}"], "layer": "備註"}))
    render = render_sheet(data)
    assert {p.layer for p in render.prims if p.owner == f"dim:{dim}"} == {"標註"}
    assert {p.layer for p in render.prims if p.owner == f"note:{note}"} == {"備註"}
    assert all(p.style == "dashed" for p in render.prims if p.owner == f"dim:{dim}" and p.kind in ("line", "poly"))
    from shincad.drawing.dxf import export_dxf

    path = tmp_path / "layers.dxf"
    _file, counts = export_dxf(data, path)
    assert counts["標註"] > 0 and counts["備註"] > 0
    doc = ezdxf.readfile(path)
    layers = {dec(layer.dxf.name): layer for layer in doc.layers}
    assert {"標註", "備註"} <= set(layers)
    assert layers["標註"].dxf.color == 1 and layers["標註"].dxf.linetype.upper() == "DASHED"
    assert layers["備註"].dxf.color == 3 and layers["備註"].dxf.plot == 0
    assert any(dec(e.dxf.layer) == "標註" for e in doc.modelspace())
    assert any(dec(e.dxf.layer) == "備註" and e.dxftype() == "TEXT" for e in doc.modelspace())


def test_hidden_layers_are_not_drawn_and_non_printing_ones_are_left_out_of_print(drawing):
    ok(drawing.execute("layer_add", {"name": "輔助", "visible": False}))
    ok(drawing.execute("layer_add", {"name": "草稿", "print": False}))
    a = ok(drawing.execute("note_add", {"text": "看不到", "position": [40, 60]}))["note_id"]
    b = ok(drawing.execute("note_add", {"text": "不列印", "position": [40, 80]}))["note_id"]
    ok(drawing.execute("layer_assign", {"items": [f"note:{a}"], "layer": "輔助"}))
    ok(drawing.execute("layer_assign", {"items": [f"note:{b}"], "layer": "草稿"}))
    render = render_sheet(drawing.document.drawing_data)
    shown = texts(render)
    assert "看不到" not in shown and "不列印" in shown
    from shincad.drawing.layers import printable

    assert "不列印" not in texts(printable(render))


def test_layer_rename_delete_and_validation(drawing):
    ok(drawing.execute("layer_add", {"name": "A"}))
    assert not drawing.execute("layer_add", {"name": "A"}).ok
    assert not drawing.execute("layer_add", {"name": "VISIBLE"}).ok  # built-in layer names are taken
    assert not drawing.execute("layer_add", {"name": "bad:name"}).ok
    assert not drawing.execute("layer_add", {"name": "B", "color": "red"}).ok
    note = ok(drawing.execute("note_add", {"text": "x", "position": [40, 60]}))["note_id"]
    ok(drawing.execute("layer_assign", {"items": [f"note:{note}"], "layer": "A"}))
    ok(drawing.execute("layer_edit", {"name": "A", "new_name": "C", "color": "#0000ff"}))
    data = drawing.document.drawing_data
    assert item_by_id(data, "notes", note)["layer"] == "C"
    assert not drawing.execute("layer_assign", {"items": [f"note:{note}"], "layer": "none"}).ok
    assert not drawing.execute("layer_assign", {"items": ["view:view1"], "layer": "C"}).ok
    assert ok(drawing.execute("layer_delete", {"name": "C"}))["released_items"] == 1
    data = drawing.document.drawing_data  # a refused command restores a snapshot: look at the live dict again
    assert "layer" not in item_by_id(data, "notes", note)
    info = ok(drawing.execute("drawing_info", {}))
    assert info["layers"] == []


# -- 3. drawing sketch -------------------------------------------------------------------------------------------------------


def test_sketch_entities_on_the_sheet_and_in_a_view(drawing):
    ids = ok(drawing.execute("view_standard_add", {}))
    data = drawing.document.drawing_data
    view = item_by_id(data, "views", ids["front"])
    line = ok(drawing.execute("drawing_sketch_add", {"kind": "line", "p1": [0, 0], "p2": [20, 10], "view_id": ids["front"]}))["item_id"]
    ok(drawing.execute("drawing_sketch_add", {"kind": "rect", "p1": [100, 100], "p2": [140, 130]}))
    ok(drawing.execute("drawing_sketch_add", {"kind": "circle", "center": [10, 5], "radius": 4, "view_id": ids["front"]}))
    ok(drawing.execute("drawing_sketch_add", {"kind": "arc", "center": [200, 150], "radius": 10, "start": 0, "end": 90}))
    ok(drawing.execute("drawing_sketch_add", {"kind": "text", "position": [100, 140], "text": "備註 A", "height": 5}))
    hatch = ok(drawing.execute("drawing_sketch_add", {"kind": "hatch", "points": [[100, 100], [140, 100], [140, 130], [100, 130]], "spacing": 4}))["item_id"]
    render = render_sheet(data)
    in_view = [p for p in render.prims if p.owner == f"dsk:{line}"]
    assert len(in_view) == 1 and in_view[0].group == ids["front"]
    sheet_level = [p for p in render.prims if p.owner == f"dsk:{hatch}"]
    assert sheet_level[0].group == "" and sum(p.layer == "HATCH" for p in sheet_level) >= 6
    assert "備註 A" in texts(render)
    # the in-view line follows the view
    before = in_view[0].pts
    ok(drawing.execute("view_edit", {"view_id": ids["front"], "position": [view["position"][0] + 20, view["position"][1] + 10]}))
    after = [p for p in render_sheet(data).prims if p.owner == f"dsk:{line}"][0].pts
    assert after[0][0] == pytest.approx(before[0][0] + 20) and after[0][1] == pytest.approx(before[0][1] + 10)
    # editing, moving, deleting
    ok(drawing.execute("drawing_sketch_edit", {"item_id": line, "p2": [30, 10]}))
    assert item_by_id({"sketch_items": data["sketch_items"]}, "sketch_items", line)["p2"] == [30.0, 10.0]
    ok(drawing.execute("drawing_sketch_edit", {"item_id": hatch, "move": [5, 5], "angle": 90}))
    assert data["sketch_items"][-1]["pts"][0] == [105.0, 105.0] and data["sketch_items"][-1]["angle"] == 90.0
    ok(drawing.execute("drawing_sketch_delete", {"item_id": line}))
    assert not drawing.execute("drawing_sketch_delete", {"item_id": line}).ok
    assert not drawing.execute("drawing_sketch_add", {"kind": "circle", "center": [0, 0], "radius": 0}).ok
    assert not drawing.execute("drawing_sketch_add", {"kind": "arc", "center": [0, 0], "radius": 3, "start": 10, "end": 10}).ok
    assert not drawing.execute("drawing_sketch_add", {"kind": "hatch"}).ok
    ok(drawing.execute("view_delete", {"view_id": ids["front"]}))
    data = drawing.document.drawing_data
    assert all(i.get("view") != ids["front"] for i in data["sketch_items"])  # deleting a view takes its sketch with it


def test_sketch_entities_can_join_a_layer_and_are_in_the_dxf(tmp_path, drawing):
    ok(drawing.execute("layer_add", {"name": "草圖", "color": "#0000ff"}))
    item = ok(drawing.execute("drawing_sketch_add", {"kind": "circle", "center": [100, 100], "radius": 12}))["item_id"]
    ok(drawing.execute("layer_assign", {"items": [f"dsk:{item}"], "layer": "草圖"}))
    from shincad.drawing.dxf import export_dxf

    export_dxf(drawing.document.drawing_data, tmp_path / "s.dxf")
    circles = [e for e in ezdxf.readfile(tmp_path / "s.dxf").modelspace().query("CIRCLE") if dec(e.dxf.layer) == "草圖"]
    assert len(circles) == 1 and circles[0].dxf.radius == pytest.approx(12)


# -- 4. weld symbols, balloons, BOM -------------------------------------------------------------------------------------------


def test_weld_symbols(drawing):
    ids = ok(drawing.execute("view_standard_add", {}))
    one = ok(drawing.execute("weld_symbol_add", {"view_id": ids["front"], "position": [20, 20], "target": [0, 0], "arrow_side": "fillet", "arrow_size": "a5", "arrow_length": "50", "tail": "111"}))
    both = ok(drawing.execute("weld_symbol_add", {
        "view_id": ids["front"], "position": [20, 40], "target": [0, 10], "arrow_side": "v", "both_sides": True, "all_around": True, "field": True,
    }))
    data = drawing.document.drawing_data
    render = render_sheet(data)
    first = [p for p in render.prims if p.owner == f"anno:{one['annotation_id']}"]
    assert {"a5", "50", "111"} <= {p.text for p in first if p.kind == "text"}
    assert any(p.kind == "solid" for p in first)  # the arrow head
    assert sum(p.kind == "line" and p.style == "dashed" for p in first) == 1  # the identification line
    second = [p for p in render.prims if p.owner == f"anno:{both['annotation_id']}"]
    ys = sorted({round(pt[1], 3) for p in second if p.kind == "poly" for pt in p.pts})
    assert ys[0] < min(p.pts[0][1] for p in second if p.kind == "line" and p.style != "dashed" and p.pts[0][1] == p.pts[1][1])  # V below and above the lines
    assert any(p.kind == "circle" for p in second)  # all around
    assert sum(p.kind == "solid" for p in second) == 2  # arrow head + field flag
    record = item_by_id(data, "annotations", both["annotation_id"])
    assert record["arrow_side"] == record["other_side"] == "v"
    ok(drawing.execute("weld_symbol_edit", {"annotation_id": one["annotation_id"], "other_side": "bevel", "all_around": True}))
    ok(drawing.execute("annotation_edit", {"annotation_id": one["annotation_id"], "position": [30, 30]}))
    assert item_by_id(data, "annotations", one["annotation_id"])["pos"] == [30.0, 30.0]
    from shincad.drawing.symbols import annotation_summary

    assert "填角焊" in annotation_summary(record | {"arrow_side": "fillet"}) and "全周" in annotation_summary(record)
    assert not drawing.execute("weld_symbol_add", {"view_id": ids["front"], "position": [0, 0], "arrow_side": "zigzag"}).ok
    assert not drawing.execute("weld_symbol_edit", {"annotation_id": one["annotation_id"], "arrow_side": "", "other_side": ""}).ok
    ok(drawing.execute("weld_symbol_add", {"view_id": ids["front"], "position": [0, 0]}))  # the default: a fillet weld on the arrow side
    data = drawing.document.drawing_data
    assert data["annotations"][-1]["arrow_side"] == "fillet"


@pytest.fixture()
def assembly(tmp_path):
    return make_assembly_file(tmp_path)


def test_auto_balloons_go_around_the_view_without_overlapping(assembly):
    session = Session(new_drawing_document(str(assembly)))
    ids = ok(session.execute("view_standard_add", {}))
    added = ok(session.execute("balloon_auto_add", {"view_id": ids["top"]}))["balloon_ids"]
    data = session.document.drawing_data
    balloons = [b for b in data["balloons"] if b["id"] in added]
    assert len(balloons) == 2
    from shincad.drawing.commands import _view_box
    from shincad.drawing.source import source_for

    box = _view_box(data, item_by_id(data, "views", ids["top"]), source_for(data))
    scale = item_by_id(data, "views", ids["top"]).get("scale") or data["sheets"][0]["scale"]
    for b in balloons:
        x, y = b["pos"]
        assert not (box[0] < x < box[2] and box[1] < y < box[3])  # outside the view's drawing
    d = ((balloons[0]["pos"][0] - balloons[1]["pos"][0]) ** 2 + (balloons[0]["pos"][1] - balloons[1]["pos"][1]) ** 2) ** 0.5 * scale
    assert d >= 10.0  # two balloons of radius 5 do not overlap
    assert not ok(session.execute("balloon_auto_add", {"view_id": ids["top"]}))["balloon_ids"]
    radial = ok(session.execute("balloon_auto_add", {"view_id": ids["front"], "layout": "radial"}))["balloon_ids"]
    assert len(radial) == 2


def test_stacked_balloons_group_components_that_overlap_in_the_view(assembly):
    session = Session(new_drawing_document(str(assembly)))
    ids = ok(session.execute("view_standard_add", {}))
    # seen from the top the two pegs sit 40 mm apart, the plate underneath them is one component at the centre: stack the plate and a peg
    data = session.document.drawing_data
    ok(session.execute("view_edit", {"view_id": ids["top"], "scale": "1:20"}))  # small scale: everything lies within 6 paper mm
    added = ok(session.execute("balloon_auto_add", {"view_id": ids["top"], "stack": True}))["balloon_ids"]
    assert len(added) == 1
    balloon = item_by_id(data, "balloons", added[0])
    assert balloon["stack"] == [2]
    render = render_sheet(data)
    mine = [p for p in render.prims if p.owner == f"balloon:{added[0]}"]
    assert sorted(p.text for p in mine if p.kind == "text") == ["1", "2"] and sum(p.kind == "circle" for p in mine) == 2
    ok(session.execute("balloon_edit", {"balloon_id": added[0], "stack": []}))
    assert "stack" not in balloon


def test_bom_modes_columns_and_cells(assembly):
    session = Session(new_drawing_document(str(assembly)))
    ok(session.execute("view_standard_add", {}))
    table = ok(session.execute("bom_add", {}))["table_id"]
    data = session.document.drawing_data
    legacy = [p.text for p in render_sheet(data).prims if p.owner == f"table:{table}" and p.kind == "text"]
    assert legacy[:4] == ["項次", "零件名稱", "數量", "檔案"]
    ok(session.execute("bom_options_set", {"table_id": table, "columns": ["item", {"key": "name", "title": "名稱", "width": 40}, "qty", "material", "custom:備註"]}))
    ok(session.execute("bom_cell_set", {"table_id": table, "item": "2", "column": "custom:備註", "text": "熱處理"}))
    cells = [p.text for p in render_sheet(data).prims if p.owner == f"table:{table}" and p.kind == "text"]
    assert cells[:5] == ["項次", "名稱", "數量", "材質", "備註"]
    assert "熱處理" in cells and "plate" in cells and "peg" in cells
    widths, rows = __import__("shincad.drawing.bom_options", fromlist=["x"]).table_data(data, item_by_id(data, "tables", table), __import__("shincad.drawing.source", fromlist=["x"]).source_for(data))
    assert widths[1] == 40.0 and rows[0][4] == "備註" and rows[2][4] == "熱處理"
    assert ok(session.execute("bom_options_set", {"table_id": table, "mode": "indented"}))["mode"] == "indented"
    assert not session.execute("bom_options_set", {"table_id": table, "mode": "tree"}).ok
    assert not session.execute("bom_options_set", {"table_id": table, "columns": ["weight"]}).ok
    assert not session.execute("bom_cell_set", {"table_id": table, "item": "1", "column": "qty", "text": "9"}).ok
    assert not session.execute("bom_cell_set", {"table_id": table, "item": "9", "column": "custom:x", "text": "9"}).ok
    ok(session.execute("bom_cell_set", {"table_id": table, "item": "2", "column": "custom:備註", "text": ""}))
    data = session.document.drawing_data
    assert not item_by_id(data, "tables", table)["bom"]["values"]
    ok(session.execute("bom_options_set", {"table_id": table, "reset": True}))
    assert "bom" not in item_by_id(data, "tables", table)


def test_bom_nested_subassembly_modes(tmp_path):
    from assembly_helpers import make_part_file
    from shincad.assembly.fileio import new_assembly_document, save_assembly

    bolt = make_part_file(tmp_path / "bolt.shcad", cylinders=[(0, 0, 3, 10)], name="bolt")
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 20), thickness=5, name="plate")
    sub_doc = new_assembly_document("sub")
    sub = Session(sub_doc)
    assert sub.execute("component_insert", {"path": str(bolt)}).ok and sub.execute("component_insert", {"path": str(bolt), "position": [20, 0, 0]}).ok
    save_assembly(sub_doc, tmp_path / "sub.shasm")
    top_doc = new_assembly_document("top")
    top = Session(top_doc)
    assert top.execute("component_insert", {"path": str(plate)}).ok and top.execute("component_insert", {"path": str(tmp_path / "sub.shasm")}).ok
    save_assembly(top_doc, tmp_path / "top.shasm")
    session = Session(new_drawing_document(str(tmp_path / "top.shasm")))
    ok(session.execute("view_standard_add", {}))
    table = ok(session.execute("bom_add", {}))["table_id"]
    data = session.document.drawing_data
    from shincad.drawing.bom_options import table_data
    from shincad.drawing.source import source_for

    def rows(mode):
        ok(session.execute("bom_options_set", {"table_id": table, "mode": mode}))
        return table_data(data, item_by_id(data, "tables", table), source_for(data))[1][1:]

    assert [r[0] for r in rows("top")] == ["1", "2"]
    assert [(r[0], r[2]) for r in rows("parts")] == [("1", "1"), ("2", "2")]
    nested = rows("indented")
    assert [r[0] for r in nested] == ["1", "2", "2.1"] and nested[2][1].startswith("　") and nested[2][2] == "2"


# -- 5. display ---------------------------------------------------------------------------------------------------------------


def test_tangent_style_and_thread_option(drawing):
    ids = ok(drawing.execute("view_standard_add", {"display": "hidden_removed"}))
    data = drawing.document.drawing_data
    ok(drawing.execute("view_edit", {"view_id": ids["front"], "tangent_style": "dashed"}))
    view = item_by_id(data, "views", ids["front"])
    assert view["tangent_style"] == "dashed" and view["tangent"] is True
    ok(drawing.execute("view_edit", {"view_id": ids["front"], "tangent_style": "removed"}))
    assert view["tangent"] is False
    from shincad.drawing.render import tangent_mode

    assert tangent_mode({"tangent": True}) == "visible" and tangent_mode({}) == "removed" and tangent_mode({"tangent_style": "dashed"}) == "dashed"
    ok(drawing.execute("view_edit", {"view_id": ids["front"], "threads": False}))
    assert view["threads"] is False
    assert not drawing.execute("view_edit", {"view_id": ids["front"], "tangent_style": "wavy"}).ok


def test_shaded_view_has_fills_under_the_lines_and_in_the_dxf(tmp_path, drawing):
    ids = ok(drawing.execute("view_standard_add", {}))
    data = drawing.document.drawing_data
    plain = render_sheet(data)
    assert not [p for p in plain.prims if p.kind == "fill"]
    ok(drawing.execute("view_edit", {"view_id": ids["iso"], "display": "shaded"}))
    ok(drawing.execute("view_edit", {"view_id": ids["front"], "display": "shaded"}))
    render = render_sheet(data)
    fills = [p for p in render.prims if p.kind == "fill"]
    assert fills and {p.group for p in fills} == {ids["iso"], ids["front"]}
    assert all(len(p.pts) % 3 == 0 and p.text.startswith("#") and p.layer == "HATCH" for p in fills)
    assert len({p.text for p in fills if p.group == ids["iso"]}) >= 3  # the faces of the iso view get different shades
    first_line = next(i for i, p in enumerate(render.prims) if p.group == ids["iso"] and p.layer == "VISIBLE")
    assert max(i for i, p in enumerate(render.prims) if p.kind == "fill" and p.group == ids["iso"]) < first_line  # fills come first
    assert [p for p in render.prims if p.group == ids["iso"] and p.layer == "VISIBLE"]  # and the edges are still drawn
    from shincad.drawing.dxf import export_dxf

    export_dxf(data, tmp_path / "shaded.dxf")
    assert len(list(ezdxf.readfile(tmp_path / "shaded.dxf").modelspace().query("SOLID"))) > 4
    ok(drawing.execute("view_edit", {"view_id": ids["iso"], "display": "wireframe"}))
    assert not [p for p in render_sheet(data).prims if p.kind == "fill" and p.group == ids["iso"]]


def test_new_commands_have_chinese_schemas_and_are_registered():
    from shincad.core.commands import default_registry

    registry = default_registry()
    names = [
        "sheet_format_apply", "sheet_format_clear", "sheet_format_save", "sheet_format_list", "sheet_format_line_add", "sheet_format_text_add",
        "sheet_format_image_add", "sheet_format_item_edit", "sheet_format_item_delete", "drawing_property_set", "layer_add", "layer_edit",
        "layer_delete", "layer_assign", "drawing_sketch_add", "drawing_sketch_edit", "drawing_sketch_delete", "weld_symbol_add", "weld_symbol_edit",
        "bom_options_set", "bom_cell_set",
    ]
    for name in names:
        spec = registry.get(name)
        assert spec.drawing_only and any("一" <= c <= "鿿" for c in spec.description), name
