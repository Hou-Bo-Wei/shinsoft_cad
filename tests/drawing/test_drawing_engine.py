"""Drawing engine: document and file, views and their layout, annotations, rendering and DXF export."""

import math
from collections import Counter

import ezdxf
import pytest
from drawing_helpers import make_assembly_file, make_dimensioned_plate, make_harness_assembly

from shincad.core.commands import default_registry
from shincad.core.session import Session
from shincad.drawing import geom2d
from shincad.drawing.annotate import dim_text, measure
from shincad.drawing.fileio import FILE_EXTENSION, load_drawing, new_drawing_document, save_drawing
from shincad.drawing.model import format_scale, parse_scale
from shincad.drawing.render import border_rect, render_sheet, title_block_box
from shincad.drawing.source import invalidate


def ok(result):
    assert result.ok, result.message
    return result.data


@pytest.fixture()
def plate(tmp_path):
    return make_dimensioned_plate(tmp_path / "plate.shcad")


@pytest.fixture()
def drawing(plate):
    return Session(new_drawing_document(str(plate)))


def view_of(session, view_id):
    return next(v for v in session.document.drawing_data["views"] if v["id"] == view_id)


# -- scales, document and file ---------------------------------------------------------------------------------------


def test_scale_text_roundtrip():
    assert parse_scale("1:2") == 0.5 and parse_scale("2:1") == 2.0 and parse_scale(0.25) == 0.25
    assert format_scale(0.5) == "1:2" and format_scale(2.0) == "2:1" and format_scale(1.0) == "1:1"
    for bad in ("0", "-1", "a:b", "1:0", True):
        with pytest.raises(ValueError):
            parse_scale(bad)


def test_drawing_file_roundtrip_keeps_everything_and_the_relative_model_path(tmp_path, plate):
    session = Session(new_drawing_document(str(plate)))
    ok(session.execute("drawing_properties", {"company": "新軟", "number": "P-001", "material": "AL6061", "author": "me"}))
    ok(session.execute("view_standard_add", {}))
    ok(session.execute("dimension_import_model", {}))
    ok(session.execute("note_add", {"text": "未註明公差 ±0.1\n去毛邊", "position": [30, 40]}))
    folder = tmp_path / "work"
    folder.mkdir()
    target = folder / f"d{FILE_EXTENSION}"
    save_drawing(session.document, target)
    loaded = load_drawing(target)
    assert loaded.drawing_data["title"]["company"] == "新軟"
    assert loaded.drawing_data["views"] == session.document.drawing_data["views"]
    assert loaded.drawing_data["dimensions"] == session.document.drawing_data["dimensions"]
    assert loaded.drawing_data["model"]["path"] == str(plate)
    assert loaded.drawing_data["model"]["kind"] == "part"
    # the folder moves: the relative path still finds the part
    import shutil

    moved = tmp_path / "moved"
    shutil.copytree(tmp_path, moved, ignore=shutil.ignore_patterns("moved"))
    plate.unlink()
    again = load_drawing(moved / "work" / f"d{FILE_EXTENSION}")
    assert again.drawing_data["model"]["path"] == str(moved / "plate.shcad")


def test_undo_redo_restores_the_whole_drawing(drawing):
    ok(drawing.execute("view_standard_add", {}))
    count = len(drawing.document.drawing_data["views"])
    assert count == 4
    assert drawing.undo() and not drawing.document.drawing_data["views"]
    assert drawing.redo() and len(drawing.document.drawing_data["views"]) == count


def test_new_ids_never_collide_between_collections(drawing):
    ok(drawing.execute("view_standard_add", {}))
    ids = [item["id"] for key in ("sheets", "views") for item in drawing.document.drawing_data[key]]
    assert len(ids) == len(set(ids))
    ok(drawing.execute("sheet_add", {}))
    assert drawing.document.drawing_data["sheets"][-1]["id"] == "sheet2"


def test_commands_are_registered_but_hidden_from_the_assistant(drawing):
    from shincad.llm.assistant_tools import build_toolset

    registry = default_registry()
    names = [s.name for s in registry.specs() if s.drawing_only]
    assert {"view_standard_add", "view_section_add", "dimension_import_model", "drawing_export_dxf", "bom_add"} <= set(names)
    for spec in registry.specs():
        if spec.drawing_only:
            assert spec.description.strip() and spec.get_schema()["type"] == "object"
    for include in (False, True):
        tool_names = {t["name"] if "name" in t else t["function"]["name"] for t in build_toolset(include_assembly=include).tools}
        assert not (tool_names & set(names))


def test_a_part_document_refuses_drawing_commands(tmp_path):
    from shincad.core.document import Document

    result = Session(Document(name="x")).execute("view_add", {"orientation": "front"})
    assert not result.ok and "不是工程圖" in result.message


# -- views ----------------------------------------------------------------------------------------------------


def test_standard_views_are_laid_out_by_projection_angle(plate):
    first = Session(new_drawing_document(str(plate), projection="first"))
    ids = ok(first.execute("view_standard_add", {"with_iso": False}))
    front, top, right = (view_of(first, ids[k])["position"] for k in ("front", "top", "right"))
    assert top[1] < front[1] and top[0] == pytest.approx(front[0])  # first angle: top below the front view
    assert right[0] < front[0] and right[1] == pytest.approx(front[1])  # right view on the left
    third = Session(new_drawing_document(str(plate), projection="third"))
    ids = ok(third.execute("view_standard_add", {"with_iso": False}))
    front, top, right = (view_of(third, ids[k])["position"] for k in ("front", "top", "right"))
    assert top[1] > front[1] and right[0] > front[0]
    # the views show the same thing either way: the top view is a top view (100 x 60), the front view 100 x 10
    for session in (first, third):
        render = render_sheet(session.document.drawing_data)
        assert not render.problems
        top_id = next(v["id"] for v in session.document.drawing_data["views"] if v.get("name") == "上視")
        front_id = next(v["id"] for v in session.document.drawing_data["views"] if v.get("name") == "前視")
        t, f = render.view_boxes[top_id], render.view_boxes[front_id]
        assert (t[3] - t[1]) / (t[2] - t[0]) == pytest.approx(0.6) and (f[3] - f[1]) / (f[2] - f[0]) == pytest.approx(0.1)


def test_standard_views_fit_the_sheet_with_a_standard_scale(tmp_path):
    big = make_dimensioned_plate(tmp_path / "big.shcad", width=900, depth=500, thickness=40)
    session = Session(new_drawing_document(str(big), sheet_size="A4", orientation="portrait"))
    data = ok(session.execute("view_standard_add", {}))
    scale = parse_scale(data["scale"])
    assert scale < 0.5
    render = render_sheet(session.document.drawing_data)
    x0, y0, x1, y1 = border_rect(render.sheet)
    for box in render.view_boxes.values():
        assert box[0] >= x0 and box[1] >= y0 and box[2] <= x1 and box[3] <= y1


def test_views_are_cached_and_follow_a_changed_model(plate, tmp_path):
    session = Session(new_drawing_document(str(plate)))
    vid = ok(session.execute("view_add", {"orientation": "top"}))["view_id"]
    before = render_sheet(session.document.drawing_data).view_boxes[vid]
    assert before[2] - before[0] == pytest.approx(100)
    make_dimensioned_plate(plate, width=140.0)  # the part is edited and saved again
    import os

    os.utime(plate, (plate.stat().st_atime + 5, plate.stat().st_mtime + 5))
    after = render_sheet(session.document.drawing_data).view_boxes[vid]
    assert after[2] - after[0] == pytest.approx(140)


def test_projected_views_stay_aligned_with_their_parent(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("view_edit", {"view_id": ids["top"], "position": [10, 10]}))
    top, front = view_of(drawing, ids["top"]), view_of(drawing, ids["front"])
    assert top["position"][0] == pytest.approx(front["position"][0])  # x snapped back onto the front view's axis
    assert top["position"][1] == pytest.approx(10)
    ok(drawing.execute("view_edit", {"view_id": ids["front"], "position": [200, 150]}))
    assert view_of(drawing, ids["top"])["position"][0] == pytest.approx(200)
    assert view_of(drawing, ids["right"])["position"][1] == pytest.approx(150)


def test_section_view_cuts_the_model_and_hatches_the_cut(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False, "scale": 1}))
    # a horizontal line through the holes' centres on the top view (view coordinates: centre of the plate is the origin)
    data = ok(drawing.execute("view_section_add", {"parent_id": ids["top"], "p1": [-60, 0], "p2": [60, 0]}))
    assert data["label"] == "A"
    render = render_sheet(drawing.document.drawing_data)
    prims = [p for p in render.prims if p.owner == f"view:{data['view_id']}"]
    hatch = [p for p in render.prims if p.layer == "HATCH"]
    assert hatch, "the cut faces are hatched"
    assert all(p.width < 0.25 for p in hatch)
    box = render.view_boxes[data["view_id"]]
    assert box[2] - box[0] == pytest.approx(100) and box[3] - box[1] == pytest.approx(10)  # the plate is 10 thick
    texts = [p.text for p in prims if p.kind == "text"]
    assert "剖面 A-A" in texts
    parent_marks = [p for p in render.prims if p.owner == f"viewline:{data['view_id']}" and p.group == ids["top"]]
    assert any(p.kind == "text" and p.text == "A" for p in parent_marks)  # the section line is lettered on the parent
    # the holes are cut through: no hatch inside the bores (the holes are at x = -25 and +25, 10 mm wide)
    centre_x = view_of(drawing, data["view_id"])["position"][0]
    for p in hatch:
        xs = sorted(pt[0] - centre_x for pt in p.pts)
        assert not (xs[0] > -30 and xs[1] < -20) and not (xs[0] > 20 and xs[1] < 30)
    assert any(xs_ for xs_ in [[pt[0] - centre_x for pt in p.pts] for p in hatch] if -20 < xs_[0] < 20)  # the web between the holes


def test_flipped_section_keeps_the_other_side(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    a = ok(drawing.execute("view_section_add", {"parent_id": ids["front"], "p1": [0, -20], "p2": [0, 20]}))
    b = ok(drawing.execute("view_section_add", {"parent_id": ids["front"], "p1": [0, -20], "p2": [0, 20], "flip": True}))
    pa, pb = view_of(drawing, a["view_id"])["position"], view_of(drawing, b["view_id"])["position"]
    front = view_of(drawing, ids["front"])["position"]
    assert (pa[0] - front[0]) * (pb[0] - front[0]) < 0  # the section views sit on opposite sides
    assert b["label"] == "B"


def test_section_line_missing_the_model_is_reported(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    result = drawing.execute("view_section_add", {"parent_id": ids["top"], "p1": [200, -50], "p2": [200, 50], "flip": True})
    assert not result.ok and "沒有穿過" in result.message
    assert len(drawing.document.drawing_data["views"]) == 3


def test_detail_view_is_clipped_to_the_circle_at_a_larger_scale(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False, "scale": 1}))
    data = ok(drawing.execute("view_detail_add", {"parent_id": ids["top"], "center": [-25, 0], "radius": 10}))
    assert data["label"] == "A"
    detail = view_of(drawing, data["view_id"])
    assert detail["scale"] == pytest.approx(2.0)
    render = render_sheet(drawing.document.drawing_data)
    box = render.view_boxes[data["view_id"]]
    assert box[2] - box[0] == pytest.approx(40)  # 20 mm of model at 2:1
    texts = [p.text for p in render.prims if p.owner == f"view:{data['view_id']}" and p.kind == "text"]
    assert "詳細 A" in texts and "比例 2:1" in texts


def test_hidden_lines_display_modes(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    front = ids["front"]

    def layers():
        render = render_sheet(drawing.document.drawing_data)
        return Counter(p.layer for p in render.prims if p.owner == f"view:{front}")

    assert layers()["HIDDEN"] == 0
    ok(drawing.execute("view_edit", {"view_id": front, "display": "hidden_dashed"}))
    assert layers()["HIDDEN"] > 0
    ok(drawing.execute("view_edit", {"view_id": front, "display": "wireframe"}))
    assert layers()["HIDDEN"] == 0 and layers()["VISIBLE"] > 8


def test_delete_view_removes_children_and_annotations(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("dimension_import_model", {}))
    assert drawing.document.drawing_data["dimensions"]
    ok(drawing.execute("view_delete", {"view_id": ids["front"]}))
    data = drawing.document.drawing_data
    assert not data["views"] and not data["dimensions"]


def test_a_drawing_without_a_model_reports_it_in_the_sheet(tmp_path):
    session = Session(new_drawing_document(str(tmp_path / "gone.shcad")))
    result = session.execute("view_add", {"orientation": "front"})
    assert not result.ok and "找不到" in result.message
    assert render_sheet(session.document.drawing_data).problems


# -- dimensions -------------------------------------------------------------------------------------------------


def test_model_items_import_sketch_dimensions_in_the_views_they_lie_in(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": True}))
    data = ok(drawing.execute("dimension_import_model", {}))
    assert data["added"] == 4 + 1 + 1  # 寬, 深, two Ø10 on the top view; the thickness in front and right only
    dims = drawing.document.drawing_data["dimensions"]
    by_view = Counter(d["view"] for d in dims)
    assert by_view[ids["top"]] == 4  # width, depth, two diameters
    assert by_view[ids["front"]] == 1 and by_view[ids["right"]] == 1
    top = [d for d in dims if d["view"] == ids["top"]]
    assert sorted(round(measure(d), 6) for d in top) == [10, 10, 60, 100]
    kinds = Counter(d["type"] for d in top)
    assert kinds == {"horizontal": 1, "vertical": 1, "diameter": 2}
    assert all(d["source"] == "model" and d["ref"]["feature"] for d in top)
    assert not [d for d in dims if d["view"] == ids["iso"]]  # the iso view is not in any sketch plane
    thickness = [d for d in dims if d["ref"].get("param") == "depth"]
    assert {d["view"] for d in thickness} == {ids["front"], ids["right"]}
    assert all(measure(d) == pytest.approx(10) for d in thickness)
    assert dim_text(next(d for d in top if d["type"] == "diameter")) == "Ø10"


def test_reimporting_updates_values_and_keeps_user_placements(drawing, plate):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("dimension_import_model", {"view_id": ids["top"]}))
    dims = drawing.document.drawing_data["dimensions"]
    width = next(d for d in dims if d["type"] == "horizontal")
    ok(drawing.execute("dimension_edit", {"dimension_id": width["id"], "placement": [0, 70]}))
    make_dimensioned_plate(plate, width=120.0)
    import os

    os.utime(plate, (plate.stat().st_atime + 5, plate.stat().st_mtime + 5))
    data = ok(drawing.execute("dimension_import_model", {"view_id": ids["top"]}))
    assert data == {"added": 0, "updated": 4, "removed": 0}
    width = next(d for d in drawing.document.drawing_data["dimensions"] if d["type"] == "horizontal")
    assert measure(width) == pytest.approx(120) and width["placement"] == [0, 70]
    ok(drawing.execute("dimension_import_model", {"view_id": ids["top"]}))


@pytest.mark.parametrize(
    "kind, pts, extra, value, text",
    [
        ("horizontal", [[0, 0], [30, 40]], {}, 30, "30"),
        ("vertical", [[0, 0], [30, 40]], {}, 40, "40"),
        ("aligned", [[0, 0], [30, 40]], {}, 50, "50"),
        ("diameter", [[5, 5]], {"radius": 4.5}, 9, "Ø9"),
        ("radius", [[5, 5]], {"radius": 4.5}, 4.5, "R4.5"),
        ("angle", [[0, 0], [10, 0], [0, 10]], {}, 90, "90°"),
    ],
)
def test_manual_dimensions_measure_and_render(drawing, kind, pts, extra, value, text):
    view = ok(drawing.execute("view_add", {"orientation": "top"}))["view_id"]
    data = ok(drawing.execute("dimension_add", {"view_id": view, "type": kind, "pts": pts, **extra}))
    assert data["value"] == pytest.approx(value)
    dim = drawing.document.drawing_data["dimensions"][-1]
    assert dim["source"] == "manual" and dim_text(dim) == text
    render = render_sheet(drawing.document.drawing_data)
    mine = [p for p in render.prims if p.owner == f"dim:{dim['id']}"]
    assert any(p.kind == "text" and p.text == text for p in mine)
    assert any(p.kind == "solid" for p in mine) and all(p.layer == "DIMENSIONS" for p in mine)
    ok(drawing.execute("dimension_edit", {"dimension_id": dim["id"], "text": "<DIM> 通孔"}))
    assert dim_text(dim) == f"{text} 通孔"


def test_manual_dimension_validation(drawing):
    view = ok(drawing.execute("view_add", {"orientation": "top"}))["view_id"]
    assert not drawing.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[0, 0]]}).ok
    assert not drawing.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[0, 0], [0, 0]]}).ok
    assert not drawing.execute("dimension_add", {"view_id": view, "type": "diameter", "pts": [[0, 0]]}).ok
    assert not drawing.execute("dimension_add", {"view_id": "nope", "type": "horizontal", "pts": [[0, 0], [1, 0]]}).ok
    assert not drawing.document.drawing_data["dimensions"]


def test_dimension_text_follows_the_view_scale_only_in_position(drawing):
    view = ok(drawing.execute("view_add", {"orientation": "top", "scale": "1:2"}))["view_id"]
    ok(drawing.execute("dimension_add", {"view_id": view, "type": "aligned", "pts": [[0, 0], [30, 40]], "placement": [10, 10]}))
    render = render_sheet(drawing.document.drawing_data)
    assert any(p.kind == "text" and p.text == "50" for p in render.prims)  # still 50 mm, not 25


# -- symbols, notes, tables --------------------------------------------------------------------------------------


def test_center_marks_for_every_full_circle_and_centerlines(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    marks = ok(drawing.execute("center_mark_add", {"view_id": ids["top"]}))["mark_ids"]
    assert len(marks) == 2
    assert ok(drawing.execute("center_mark_add", {"view_id": ids["top"]}))["mark_ids"] == []  # no duplicates
    line = ok(drawing.execute("centerline_add", {"view_id": ids["top"], "p1": [-25, -20], "p2": [-25, 20]}))["mark_id"]
    render = render_sheet(drawing.document.drawing_data)
    center = [p for p in render.prims if p.layer == "CENTER" and p.owner.startswith("mark:")]
    assert len(center) == 2 * 2 + 1
    assert all(p.style == "center" for p in center if p.owner == f"mark:{line}")
    ok(drawing.execute("mark_delete", {"mark_id": marks[0]}))
    assert len(drawing.document.drawing_data["marks"]) == 2


def test_notes_and_title_block(drawing):
    ok(drawing.execute("drawing_properties", {"company": "新軟", "name": "底板", "number": "P-001", "material": "AL6061", "author": "王", "date": "2026-12-02"}))
    note = ok(drawing.execute("note_add", {"text": "未註明倒角 C1\n去毛邊", "position": [40, 100]}))["note_id"]
    render = render_sheet(drawing.document.drawing_data)
    texts = {p.text for p in render.prims if p.kind == "text"}
    assert {"新軟", "底板", "P-001", "AL6061", "王", "2026-12-02", "1:1", "公司", "圖號", "材質", "比例", "日期", "繪圖者", "未註明倒角 C1", "去毛邊"} <= texts
    x0, y0, x1, y1 = title_block_box(render.sheet)
    assert (x1 - x0, y1 - y0) == (180, 36)
    ok(drawing.execute("sheet_edit", {"sheet_id": "sheet1", "scale": "1:2"}))
    assert "1:2" in {p.text for p in render_sheet(drawing.document.drawing_data).prims if p.kind == "text"}
    ok(drawing.execute("note_delete", {"note_id": note}))
    assert not drawing.document.drawing_data["notes"]


def test_third_angle_symbol_swaps_cone_and_rings(drawing):
    def rings_x():
        render = render_sheet(drawing.document.drawing_data)
        block = title_block_box(render.sheet)
        circles = [p for p in render.prims if p.kind == "circle" and p.layer == "BORDER" and block[0] < p.pts[0][0] < block[2]]
        cone = [p for p in render.prims if p.kind == "poly" and p.closed and p.layer == "BORDER" and len(p.pts) == 4 and block[0] < p.pts[0][0] < block[2]]
        return circles[0].pts[0][0], cone[0].pts[0][0]

    ring, cone = rings_x()
    assert ring > cone  # first angle: the end view is to the right of the cone
    ok(drawing.execute("drawing_properties", {"projection": "third"}))
    ring, cone = rings_x()
    assert ring < cone


# -- assemblies -------------------------------------------------------------------------------------------------


def test_assembly_drawing_bom_and_balloons(tmp_path):
    path = make_assembly_file(tmp_path)
    session = Session(new_drawing_document(str(path)))
    assert session.document.drawing_data["model"]["kind"] == "assembly"
    ids = ok(session.execute("view_standard_add", {}))
    ok(session.execute("bom_add", {}))
    balloons = ok(session.execute("balloon_auto_add", {"view_id": ids["front"]}))["balloon_ids"]
    assert len(balloons) == 2
    render = render_sheet(session.document.drawing_data)
    texts = [p.text for p in render.prims if p.kind == "text"]
    assert {"項次", "零件名稱", "數量", "plate", "peg"} <= set(texts)
    table = [p for p in render.prims if p.owner.startswith("table:") and p.kind == "text"]
    quantities = [p.text for p in table if p.pts[0][0] > 0]
    assert "2" in quantities and "1" in quantities  # two pegs, one plate
    balloon_numbers = sorted(p.text for p in render.prims if p.owner.startswith("balloon:") and p.kind == "text")
    assert balloon_numbers == ["1", "2"]
    assert not ok(session.execute("balloon_auto_add", {"view_id": ids["front"]}))["balloon_ids"]  # already there
    one = ok(session.execute("balloon_add", {"view_id": ids["top"], "component_id": "comp3"}))
    assert one["item"] == 2


def test_bom_needs_an_assembly_and_model_items_need_a_part(tmp_path, drawing):
    ok(drawing.execute("view_standard_add", {}))
    assert not drawing.execute("bom_add", {}).ok
    path = make_assembly_file(tmp_path)
    session = Session(new_drawing_document(str(path)))
    ok(session.execute("view_standard_add", {}))
    result = session.execute("dimension_import_model", {})
    assert not result.ok and "零件" in result.message


def test_harness_view_and_wire_list(tmp_path):
    path = make_harness_assembly(tmp_path)
    session = Session(new_drawing_document(str(path)))
    ids = ok(session.execute("harness_view_add", {}))
    data = session.document.drawing_data
    assert len(data["sheets"]) == 2 and ids["sheet_id"] == "sheet2"
    render = render_sheet(data, ids["sheet_id"])
    assert not render.problems
    lines = [p for p in render.prims if p.layer == "VISIBLE" and p.kind == "line"]
    assert len(lines) == 3  # the three pieces of the main route
    total = sum(math.dist(*p.pts) for p in lines) / float(parse_scale(ids["scale"]))
    assert total > 100
    texts = {p.text for p in render.prims if p.kind == "text"}
    assert {"W1", "W2", "W3"} <= texts and "長度 mm" in texts and "J1.1" in texts and "J2.4" in texts
    assert any(t.startswith("J1") for t in texts)
    dxf = tmp_path / "h.dxf"
    ok(session.execute("drawing_export_dxf", {"path": str(dxf), "sheet_id": ids["sheet_id"]}))
    assert ezdxf.readfile(dxf)


def test_harness_view_needs_a_route(tmp_path):
    path = make_assembly_file(tmp_path)
    session = Session(new_drawing_document(str(path)))
    assert not session.execute("harness_view_add", {}).ok
    assert len(session.document.drawing_data["sheets"]) == 1


# -- DXF ---------------------------------------------------------------------------------------------------------


def test_dxf_export_layers_and_entities(tmp_path, drawing):
    ids = ok(drawing.execute("view_standard_add", {}))
    ok(drawing.execute("dimension_import_model", {}))
    ok(drawing.execute("center_mark_add", {"view_id": ids["top"]}))
    ok(drawing.execute("view_section_add", {"parent_id": ids["top"], "p1": [-60, 0], "p2": [60, 0]}))
    ok(drawing.execute("note_add", {"text": "備註", "position": [30, 60]}))
    target = tmp_path / "out" / "plate.dxf"
    data = ok(drawing.execute("drawing_export_dxf", {"path": str(target)}))
    doc = ezdxf.readfile(target)
    assert doc.dxfversion == "AC1015"  # R2000
    assert doc.units == ezdxf.units.MM
    layers = {layer.dxf.name for layer in doc.layers}
    assert {"VISIBLE", "HIDDEN", "CENTER", "DIMENSIONS", "TEXT", "BORDER", "HATCH"} <= layers
    per_layer = Counter(e.dxf.layer for e in doc.modelspace())
    for layer in ("VISIBLE", "CENTER", "DIMENSIONS", "TEXT", "BORDER", "HATCH"):
        assert per_layer[layer] == data["entities"][layer] > 0
    assert per_layer["HIDDEN"] == 0  # hidden lines are removed by default
    circles = [e for e in doc.modelspace() if e.dxftype() == "CIRCLE" and e.dxf.layer == "VISIBLE"]
    assert sorted(round(c.dxf.radius, 6) for c in circles) == [5.0, 5.0]
    # dimensions are real DIMENSION entities now (editable in a CAD tool); the shown text sits in the entity's block
    dims = [e for e in doc.modelspace() if e.dxftype() == "DIMENSION" and e.dxf.layer == "DIMENSIONS"]
    texts = {t.text for e in dims for t in doc.blocks.get(e.dxf.geometry) if t.dxftype() == "MTEXT"}
    assert {"100", "60", "%%c10", "10"} <= texts
    # paper size: the frame fills the sheet minus its margins
    frame = [e for e in doc.modelspace() if e.dxftype() == "LWPOLYLINE" and e.dxf.layer == "BORDER"]
    xs = [p[0] for e in frame for p in e.get_points()]
    ys = [p[1] for e in frame for p in e.get_points()]
    assert (min(xs), min(ys), max(xs), max(ys)) == (20, 10, 410, 287)


def test_dxf_export_failures_come_back_as_messages(drawing, tmp_path):
    bad = tmp_path / "file.txt"
    bad.write_text("x")
    result = drawing.execute("drawing_export_dxf", {"path": str(bad / "sub" / "a.dxf")})
    assert not result.ok and result.message


# -- geometry helpers --------------------------------------------------------------------------------------------


def test_overlap_subtraction_and_hatching():
    visible = [("line", (0, 0), (10, 0)), ("circle", (5, 5), 2.0)]
    hidden = [("line", (-5, 0), (5, 0)), ("line", (0, 1), (10, 1)), ("circle", (5, 5), 2.0), ("circle", (5, 5), 3.0)]
    left = geom2d.subtract_overlaps(hidden, visible)
    lines = [c for c in left if c[0] == "line"]
    assert any(c[1] == pytest.approx((-5, 0)) and c[2] == pytest.approx((0, 0)) for c in lines)  # only the part outside is kept
    assert not any(c[1][1] == 0 and c[2][0] > 0 for c in lines)
    assert any(c[1][1] == 1 for c in lines)  # a parallel line is not an overlap
    assert ("circle", (5, 5), 2.0) not in left and ("circle", (5, 5), 3.0) in left
    square = [[(0, 0), (10, 0)], [(10, 0), (10, 10)], [(10, 10), (0, 10)], [(0, 10), (0, 0)]]
    hole = [[(4, 4), (6, 4)], [(6, 4), (6, 6)], [(6, 6), (4, 6)], [(4, 6), (4, 4)]]
    lines = geom2d.hatch_lines(square + hole, 1.0, 90.0)
    assert len(lines) > 10
    assert not any(4 < (a[0] + b[0]) / 2 < 6 and 4 < (a[1] + b[1]) / 2 < 6 for a, b in lines)
    clipped = geom2d.clip_curves_to_circle([("line", (-10, 0), (10, 0))], (0, 0), 3.0)
    assert clipped == [("line", (-3.0, 0.0), (3.0, 0.0))]
