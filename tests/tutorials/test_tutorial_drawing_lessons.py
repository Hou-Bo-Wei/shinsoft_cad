"""Wave BI: the drawing lessons 10-12 build what they promise (engine level, no window), and the checks / variables they added."""

from __future__ import annotations

from pathlib import Path

import pytest

from shincad.tutorials import get_lesson
from shincad.tutorials.checks import CHECKS, evaluate
from shincad.tutorials.drawing_vars import drawing_variables
from shincad.tutorials.headless import HeadlessHost, load_document_of
from shincad.tutorials.model import check
from shincad.tutorials.runner import LessonRunner


def _finished(lesson_id: str, folder: Path):
    lesson = get_lesson(lesson_id)
    path = lesson.start.build(folder)
    kind, document = load_document_of(path)
    host = HeadlessHost(kind, workdir=folder, document=document)
    LessonRunner(lesson, host, folder).run_all()
    return host


@pytest.fixture(scope="module")
def lesson10(tmp_path_factory):
    return _finished("first-drawing", tmp_path_factory.mktemp("l10"))


@pytest.fixture(scope="module")
def lesson11(tmp_path_factory):
    return _finished("section-detail-aux", tmp_path_factory.mktemp("l11"))


@pytest.fixture(scope="module")
def lesson12(tmp_path_factory):
    return _finished("assembly-drawing-bom", tmp_path_factory.mktemp("l12"))


def test_lessons_are_in_the_drawing_category_with_the_assigned_numbers():
    found = {get_lesson(i).number: get_lesson(i) for i in ("first-drawing", "section-detail-aux", "assembly-drawing-bom")}
    assert sorted(found) == [10, 11, 12]
    assert all(lesson.category == "工程圖" and lesson.kind == "drawing" and lesson.start is not None for lesson in found.values())
    assert [len(found[n].steps) for n in (10, 11, 12)] == [14, 16, 14]


def test_lesson10_ends_with_an_a4_cns_drawing_with_views_dimensions_note_and_exports(lesson10):
    drawing = lesson10.document.drawing_data
    sheet = drawing["sheets"][0]
    assert sheet["size"] == "A4" and "CNS" in sheet["format"]["name"]
    assert drawing["title"]["number"] == "SP-001" and drawing["title"]["author"]
    assert [v.get("orientation") or v["kind"] for v in drawing["views"]] == ["front", "projected", "projected", "iso"]
    model_dims = [d for d in drawing["dimensions"] if d.get("source") == "model"]
    manual = [d for d in drawing["dimensions"] if d.get("source") != "model"]
    assert len(model_dims) >= 7 and len(manual) == 1 and manual[0]["type"] == "horizontal"
    assert {d["type"] for d in model_dims} >= {"diameter", "radius", "horizontal"}
    assert len(drawing["notes"]) == 1
    assert lesson10.saved_path().endswith(".shdrw") and not lesson10.is_dirty()
    exported = {p.suffix for p in lesson10.workdir.iterdir()}
    assert {".pdf", ".dxf", ".shdrw", ".shcad"} <= exported
    assert (lesson10.workdir / "支撐板工程圖.dxf").stat().st_size > 1000


def test_lesson10_part_is_the_documented_plate(tmp_path):
    from shincad.core.fileio import load_document
    from shincad.kernel.volume import measure_volume

    lesson = get_lesson("first-drawing")
    lesson.start.build(tmp_path)
    part = load_document(tmp_path / "支撐板.shcad").parts[0]
    assert "鋁合金" in part.material["name"]
    assert measure_volume(part.shape).value == pytest.approx(100 * 60 * 10 - 2 * 3.14159265 * 25 * 10 - 4 * (1 - 3.14159265 / 4) * 25 * 10, rel=1e-3)


def test_lesson11_has_section_detail_and_auxiliary_views_that_show_what_they_should(lesson11):
    drawing = lesson11.document.drawing_data
    kinds = [v["kind"] for v in drawing["views"]]
    assert kinds.count("section") == 1 and kinds.count("detail") == 1 and kinds.count("auxiliary") == 1
    section = next(v for v in drawing["views"] if v["kind"] == "section")
    assert section["hatch"]["spacing"] == 2 and section["label"] == "A"
    detail = next(v for v in drawing["views"] if v["kind"] == "detail")
    assert detail["scale"] == pytest.approx(4.0)
    aux = next(v for v in drawing["views"] if v["kind"] == "auxiliary")
    assert aux["crop"]["profile"]["kind"] == "circle"
    assert any(d["type"] == "callout" for d in drawing["dimensions"])
    assert len(drawing["marks"]) == 2  # one centre mark in the top view, one centre line in the section
    by_kind = {a["kind"]: a for a in drawing["annotations"]}
    assert by_kind["surface_finish"]["ra"] == "1.6" and by_kind["datum"]["label"] == "A"
    assert by_kind["gdt"]["symbol"] == "parallelism" and by_kind["gdt"]["tolerance"] == "0.05"
    assert len(drawing["notes"]) == 1 and lesson11.is_dirty() is False


def test_lesson11_section_really_cuts_through_the_hole(lesson11):
    """The A-A section has cut faces (hatch chains) and the vertical wall lines of the Ø10 bore (the cut passes through the hole)."""
    from shincad.drawing.source import source_for
    from shincad.drawing.views import compute_view

    drawing = lesson11.document.drawing_data
    section = next(v for v in drawing["views"] if v["kind"] == "section")
    geometry = compute_view(drawing, section, source_for(drawing))
    assert geometry.hatch_chains, "the section plane missed the part"
    walls = [c for c in geometry.visible if c[0] == "line" and abs(c[1][0] - c[2][0]) < 1e-6 and abs(abs(c[1][1] - c[2][1]) - 22) < 0.5]
    assert len(walls) == 2 and abs(abs(walls[0][1][0] - walls[1][1][0]) - 10) < 1e-6  # the two walls of the Ø10 bore, 22 mm tall


def test_lesson12_has_an_exploded_iso_a_bom_with_materials_balloons_layer_and_revision(lesson12):
    drawing = lesson12.document.drawing_data
    iso = next(v for v in drawing["views"] if v.get("orientation") == "iso")
    assert iso.get("exploded") is True
    assert all(not v.get("exploded") for v in drawing["views"] if v is not iso)
    bom = next(t for t in drawing["tables"] if t["kind"] == "bom")
    assert bom["bom"]["mode"] == "parts" and [c["key"] for c in bom["bom"]["columns"]] == ["item", "name", "qty", "material"]
    assert len(drawing["balloons"]) == 3 and {b["item"] for b in drawing["balloons"]} == {1, 2, 3}
    assert [layer["name"] for layer in drawing["layers"]] == ["圖層1"]
    assert sum(1 for b in drawing["balloons"] if b.get("layer") == "圖層1") == 1
    revision = next(t for t in drawing["tables"] if t["kind"] == "revision")
    assert revision["rows"][0][:2] == ["A", "初版發行"]
    assert (lesson12.workdir / "夾板工程圖.pdf").is_file() and not lesson12.is_dirty()


def test_the_assembly_of_lesson12_has_two_explode_steps_and_four_components(tmp_path):
    from shincad.assembly.fileio import load_assembly
    from shincad.assembly.model import get_assembly

    get_lesson("assembly-drawing-bom").start.build(tmp_path)
    assembly = get_assembly(load_assembly(tmp_path / "夾板組合件.shasm"))
    assert len(assembly.components) == 4 and len(assembly.explode.steps) == 2


# -- demo variables ---------------------------------------------------------------------------------------------------------------


def test_demo_variables_name_the_views_whoever_made_them(tmp_path):
    lesson = get_lesson("section-detail-aux")
    _kind, document = load_document_of(lesson.start.build(tmp_path))
    host = HeadlessHost("drawing", workdir=tmp_path, document=document)
    assert drawing_variables(host.document.drawing_data) == {}
    host.execute("view_standard_add", {})  # the learner pressed the button, not the demo
    variables = drawing_variables(host.document.drawing_data)
    assert variables == {"view_front": "view1", "view_top": "view2", "view_right": "view3", "view_iso": "view4"}
    runner = LessonRunner(lesson, host, tmp_path)
    runner.goto(2)  # section_view: its demo needs ${view_top}
    runner.run_demo()
    assert runner.check_now()


def test_third_angle_swaps_top_and_right(tmp_path):
    lesson = get_lesson("first-drawing")
    _kind, document = load_document_of(lesson.start.build(tmp_path))
    host = HeadlessHost("drawing", workdir=tmp_path, document=document)
    host.execute("drawing_properties", {"projection": "third"})
    host.execute("view_standard_add", {})
    variables = drawing_variables(host.document.drawing_data)
    drawing = host.document.drawing_data
    top = next(v for v in drawing["views"] if v["id"] == variables["view_top"])
    assert top["direction"] == "up"


def test_starting_again_removes_the_old_exports(tmp_path):
    lesson = get_lesson("first-drawing")
    lesson.start.build(tmp_path)
    (tmp_path / "old.pdf").write_bytes(b"x")
    (tmp_path / "old.dxf").write_text("x")
    lesson.start.build(tmp_path)
    assert not [p for p in tmp_path.iterdir() if p.suffix in (".pdf", ".dxf")]


# -- the new checks ----------------------------------------------------------------------------------------------------------------


@pytest.fixture
def blank(tmp_path):
    lesson = get_lesson("first-drawing")
    _kind, document = load_document_of(lesson.start.build(tmp_path))
    return HeadlessHost("drawing", workdir=tmp_path, document=document)


def _ok(host, name, **params) -> bool:
    return evaluate(check(name, **params), host)


def test_drawing_sheet_and_title(blank):
    assert _ok(blank, "drawing_sheet", size="A3") and not _ok(blank, "drawing_sheet", size="A4")
    assert not _ok(blank, "drawing_sheet", format="CNS")
    blank.execute("sheet_format_apply", {"format": "CNS A4"})
    assert _ok(blank, "drawing_sheet", size="A4", format="CNS", orientation="landscape")
    assert not _ok(blank, "drawing_title", fields="number,author")
    blank.execute("drawing_properties", {"number": "X1"})
    assert not _ok(blank, "drawing_title", fields="number,author") and _ok(blank, "drawing_title", fields="number")
    assert _ok(blank, "drawing_title", field="name", contains="支撐板") and not _ok(blank, "drawing_title", field="name", contains="zzz")


def test_drawing_views_filters(blank):
    assert _ok(blank, "drawing_views", count=0)
    blank.execute("view_standard_add", {})
    assert _ok(blank, "drawing_views", kind="model", count=2) and _ok(blank, "drawing_views", kind="projected", count=2)
    assert _ok(blank, "drawing_views", orientation="iso", count=1) and _ok(blank, "drawing_views", scale=1.0, count=4)
    assert not _ok(blank, "drawing_views", exploded=True) and not _ok(blank, "drawing_views", cropped=True)
    blank.execute("view_detail_add", {"parent_id": "view1", "center": [0, 0], "radius": 10})
    assert _ok(blank, "drawing_views", kind="detail", scale=2) and not _ok(blank, "drawing_views", kind="detail", scale=4)
    assert _ok(blank, "drawing_views", kind="section", count=0)
    blank.execute("view_section_add", {"parent_id": "view2", "p1": [-60, 0], "p2": [60, 0], "hatch_spacing": 1.5})
    assert _ok(blank, "drawing_views", kind="section", hatch_spacing=1.5) and not _ok(blank, "drawing_views", kind="section", hatch_spacing=3)


def test_drawing_dimensions_source_and_type(blank):
    blank.execute("view_standard_add", {})
    assert not _ok(blank, "drawing_dimensions")
    blank.execute("dimension_import_model", {})
    assert _ok(blank, "drawing_dimensions", source="model", type="diameter") and not _ok(blank, "drawing_dimensions", source="manual")
    blank.execute("dimension_add", {"view_id": "view2", "type": "horizontal", "pts": [[-30, 0], [30, 0]], "placement": [0, 40]})
    assert _ok(blank, "drawing_dimensions", source="manual", count=1)
    assert not _ok(blank, "drawing_dimensions", type="callout")


def test_drawing_annotations_with_a_field_value(blank):
    blank.execute("view_standard_add", {})
    assert not _ok(blank, "drawing_annotations", kind="surface_finish")
    blank.execute("surface_finish_add", {"view_id": "view1", "position": [0, 5], "ra": "3.2"})
    assert _ok(blank, "drawing_annotations", kind="surface_finish") and _ok(blank, "drawing_annotations", kind="surface_finish", field="ra", value="3.2")
    assert not _ok(blank, "drawing_annotations", kind="surface_finish", field="ra", value="1.6")


def test_drawing_view_at_uses_paper_coordinates(blank):
    blank.execute("view_standard_add", {})
    iso = next(v for v in blank.document.drawing_data["views"] if v.get("orientation") == "iso")
    x, y = iso["position"]
    assert _ok(blank, "drawing_view_at", orientation="iso", min_x=x - 1, max_x=x + 1, min_y=y - 1, max_y=y + 1)
    assert not _ok(blank, "drawing_view_at", orientation="iso", min_x=x + 5)
    assert not _ok(blank, "drawing_view_at", orientation="back")


def test_drawing_exported_needs_a_non_empty_file_of_that_kind(blank):
    assert not _ok(blank, "drawing_exported", kind="pdf") and not _ok(blank, "drawing_exported", kind="dxf")
    (blank.workdir / "empty.pdf").write_bytes(b"")
    assert not _ok(blank, "drawing_exported", kind="pdf")
    blank.run_ui("drawing_export", {"kind": "dxf", "name": "a"})
    assert _ok(blank, "drawing_exported", kind="dxf") and not _ok(blank, "drawing_exported", kind="pdf")
    blank.run_ui("drawing_export", {"kind": "pdf", "name": "a"})
    assert _ok(blank, "drawing_exported", kind="pdf")


def test_drawing_table_and_layers_on_the_assembly_drawing(tmp_path):
    lesson = get_lesson("assembly-drawing-bom")
    _kind, document = load_document_of(lesson.start.build(tmp_path))
    host = HeadlessHost("drawing", workdir=tmp_path, document=document)
    host.execute("view_standard_add", {})
    assert not _ok(host, "drawing_table", kind="bom") and not _ok(host, "drawing_layers")
    table = host.execute("bom_add", {}).data["table_id"]
    assert _ok(host, "drawing_table", kind="bom") and _ok(host, "drawing_table", kind="bom", mode="top") is True
    assert not _ok(host, "drawing_table", kind="bom", column="material") and not _ok(host, "drawing_table", kind="bom", mode="parts")
    host.execute("bom_options_set", {"table_id": table, "mode": "parts", "columns": ["item", "name", "material"]})
    assert _ok(host, "drawing_table", kind="bom", column="material", mode="parts") and not _ok(host, "drawing_table", kind="bom", column="qty")
    rev = host.execute("revision_table_add", {}).data["table_id"]
    assert _ok(host, "drawing_table", kind="revision", rows=0) and not _ok(host, "drawing_table", kind="revision", rows=">=1")
    host.execute("revision_row_add", {"table_id": rev, "description": "x"})
    assert _ok(host, "drawing_table", kind="revision", rows=1)
    host.execute("layer_add", {"name": "L"})
    assert _ok(host, "drawing_layers", assigned=">=0") and not _ok(host, "drawing_layers")
    balloons = host.execute("balloon_auto_add", {"view_id": "view1"}).data["balloon_ids"]
    host.execute("layer_assign", {"items": [f"balloon:{balloons[0]}"], "layer": "L"})
    assert _ok(host, "drawing_layers", assigned=1)


def test_the_new_checks_are_registered_for_drawing_lessons_only():
    names = ("drawing_sheet", "drawing_title", "drawing_views", "drawing_dimensions", "drawing_annotations", "drawing_view_at",
             "drawing_exported", "drawing_table", "drawing_layers")
    for name in names:
        assert CHECKS[name].kinds == ("drawing",) and not CHECKS[name].needs_ui


def test_the_export_operation_refuses_other_windows_and_formats(tmp_path):
    part_host = HeadlessHost("part", workdir=tmp_path)
    from shincad.tutorials.host import DemoError

    with pytest.raises(DemoError):
        part_host.run_ui("drawing_export", {"kind": "pdf", "name": "a"})
    lesson = get_lesson("first-drawing")
    _kind, document = load_document_of(lesson.start.build(tmp_path))
    drawing_host = HeadlessHost("drawing", workdir=tmp_path, document=document)
    with pytest.raises(DemoError):
        drawing_host.run_ui("drawing_export", {"kind": "png", "name": "a"})
