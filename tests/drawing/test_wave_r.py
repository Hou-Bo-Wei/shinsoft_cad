"""Wave R: dimensions on model edges (also in section / detail views and on assemblies), DXF DIMENSION entities,
offset sections with hatch settings, and collision-aware placement."""

import math
import os
import re

import ezdxf
import pytest
from drawing_helpers import make_assembly_file, make_dimensioned_plate, make_featured_plate

from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.model import get_assembly
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.drawing import layout
from shincad.drawing.annotate import dim_prims, dim_text
from shincad.drawing.fileio import load_drawing, new_drawing_document, save_drawing
from shincad.drawing.model import item_by_id
from shincad.drawing.render import render_sheet, view_transform
from shincad.drawing.resolve import resolve_dimension
from shincad.drawing.source import source_for
from shincad.drawing.views import compute_view


def ok(result):
    assert result.ok, result.message
    return result.data


def touch(path):
    info = path.stat()
    os.utime(path, (info.st_atime + 5, info.st_mtime + 5))


def texts_of(render):
    return [p.text for p in render.prims if p.kind == "text" and p.layer in ("DIMENSIONS", "DANGLING")]


def unescape(text):
    """MTEXT carries non-Latin characters as backslash-U+XXXX in an R2000 file."""
    return re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), text)


def new_view(session, orientation):
    return ok(session.execute("view_add", {"orientation": orientation}))["view_id"]


def dim_of(session, index=-1):
    return session.document.drawing_data["dimensions"][index]


# -- edge anchors -----------------------------------------------------------------------------------------------------


def test_distance_between_two_parallel_edges_is_tied_to_both_edges(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    view = new_view(session, "top")
    # neither point is a vertex: the first lies on the front edge, the second is the foot on the back edge
    data = ok(session.execute("dimension_add", {"view_id": view, "type": "vertical", "pts": [[-20, -30], [-20, 30]], "edge": "between"}))
    assert data["attached"] and data["value"] == pytest.approx(60)
    attach = dim_of(session)["attach"]
    assert attach["mode"] == "distance" and [a["at"] for a in attach["anchors"]] == ["line", "line"]
    make_dimensioned_plate(plate, depth=90.0)
    touch(plate)
    render = render_sheet(session.document.drawing_data)
    assert "90" in texts_of(render) and not render.dangling
    target = tmp_path / "d.shdrw"
    save_drawing(session.document, target)  # the references survive the file
    make_dimensioned_plate(plate, depth=70.0)
    touch(plate)
    assert "70" in texts_of(render_sheet(load_drawing(target).drawing_data))


def test_an_edge_length_stays_on_its_edge_when_its_corner_vertices_vanish(tmp_path):
    plate = make_featured_plate(tmp_path / "p.shcad", fillet=None, chamfer=None)
    session = Session(new_drawing_document(str(plate)))
    view = new_view(session, "top")
    pts = [[-50, -30], [50, -30]]
    by_edge = ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": pts, "edge": "length"}))
    by_vertex = ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": pts}))
    first, second = dim_of(session, 0), dim_of(session, 1)
    assert by_edge["attached"] and by_vertex["attached"]
    assert first["attach"]["anchors"][0]["edge"] == first["attach"]["anchors"][1]["edge"]  # one edge, both ends
    assert second["attach"]["anchors"][0]["edge"] != second["attach"]["anchors"][1]["edge"]  # two vertices
    make_featured_plate(plate, fillet=5.0, chamfer=None)  # the corners are rounded off: the edge is 10 mm shorter
    touch(plate)
    render = render_sheet(session.document.drawing_data)
    assert render.dangling.keys() == {f"dim:{second['id']}"}  # the vertex dimension lost its corners ...
    assert "90" in texts_of(render)  # ... the edge dimension simply follows the edge


def test_angle_between_two_edges_with_a_virtual_vertex_follows_the_edges(tmp_path):
    plate = make_featured_plate(tmp_path / "p.shcad", fillet=None, chamfer=2.0)
    session = Session(new_drawing_document(str(plate)))
    view = new_view(session, "right")  # the chamfer is a 45 degree line here, meeting the bottom edge outside the part
    ok(session.execute("dimension_add", {"view_id": view, "type": "angle", "pts": [[-38, -5], [-28, 5], [30, -5]]}))
    dim = dim_of(session)
    assert dim["attach"]["mode"] == "angle"
    assert dim_text(dim) == "45°"
    make_featured_plate(plate, fillet=None, chamfer=4.0)
    touch(plate)
    drawing = session.document.drawing_data
    render = render_sheet(drawing)
    assert not render.dangling and "45°" in texts_of(render)
    effective, message = resolve_dimension(drawing, dim, drawing["views"][0], source_for(drawing))
    assert not message and effective["pts"][1] == pytest.approx([-26.0, 5.0])  # the far end of the longer chamfer
    # removing the chamfer removes the edge: dangling, not a wrong value
    document = load_document(plate)
    chamfer = next(f for f in document.parts[0].features if f.type == "chamfer")
    ok(Session(document).execute("feature_delete", {"part_id": document.parts[0].id, "feature_id": chamfer.id}))
    save_document(document, plate)
    touch(plate)
    assert f"dim:{dim['id']}" in render_sheet(drawing).dangling


def test_arc_radius_follows_the_arc_edge(tmp_path):
    plate = make_featured_plate(tmp_path / "p.shcad", fillet=5.0, chamfer=None)
    session = Session(new_drawing_document(str(plate)))
    view = new_view(session, "top")
    drawing = session.document.drawing_data
    arc = next(c for c in compute_view(drawing, drawing["views"][0], source_for(drawing)).visible if c[0] == "arc")
    ok(session.execute("dimension_add", {"view_id": view, "type": "radius", "pts": [list(arc[1])], "radius": arc[2]}))
    assert dim_of(session)["attach"]["anchors"][0]["at"] == "center"
    make_featured_plate(plate, fillet=8.0, chamfer=None)
    touch(plate)
    render = render_sheet(drawing)
    assert "R8" in texts_of(render) and not render.dangling


def test_dimensions_in_section_and_detail_views_follow_the_model(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    top = new_view(session, "top")
    section = ok(session.execute("view_section_add", {"parent_id": top, "p1": [-60, 0], "p2": [60, 0]}))["view_id"]
    drawing = session.document.drawing_data
    geometry = compute_view(drawing, item_by_id(drawing, "views", section), source_for(drawing))
    vertical = [c for c in geometry.visible if c[0] == "line" and abs(c[1][0] - c[2][0]) < 1e-6 and abs(c[1][1] - c[2][1]) > 9]
    assert vertical
    a, b = vertical[0][1], vertical[0][2]  # the plate's thickness seen in the section
    ok(session.execute("dimension_add", {"view_id": section, "type": "aligned", "pts": [list(a), list(b)], "edge": "length"}))
    assert dim_of(session)["attach"]
    # a detail of the top view around the left hole: its diameter
    detail = ok(session.execute("view_detail_add", {"parent_id": top, "center": [-25, 0], "radius": 12}))["view_id"]
    ok(session.execute("dimension_add", {"view_id": detail, "type": "diameter", "pts": [[-25, 0]], "radius": 5}))
    assert dim_of(session)["attach"]
    make_dimensioned_plate(plate, thickness=14.0)
    touch(plate)
    render = render_sheet(drawing)
    assert "14" in texts_of(render) and "Ø10" in texts_of(render) and not render.dangling


def move_component(asm_path, index, position):
    document = load_assembly(asm_path)
    session = Session(document)
    cid = get_assembly(document).components[index].id
    ok(session.execute("component_float", {"component_id": cid}))
    ok(session.execute("component_move", {"component_id": cid, "position": position}))
    save_assembly(document, asm_path)
    touch(asm_path)
    return cid


def test_assembly_dimensions_are_tied_to_a_component_and_follow_its_pose(tmp_path):
    asm = make_assembly_file(tmp_path)
    session = Session(new_drawing_document(str(asm)))
    view = new_view(session, "top")
    drawing = session.document.drawing_data
    source = source_for(drawing)
    peg = source.components[1]
    local_x, local_y = peg.center[0] - source.center[0], peg.center[1] - source.center[1]
    data = ok(session.execute("dimension_add", {"view_id": view, "type": "diameter", "pts": [[local_x, local_y]], "radius": 4.0}))
    anchor = dim_of(session)["attach"]["anchors"][0]
    assert data["attached"] and anchor["component"] == peg.id and anchor["at"] == "center"
    before = next(p for p in render_sheet(drawing).prims if p.owner.startswith("dim:") and p.kind == "text").pts[0]
    move_component(asm, 1, [30, 10, 8])  # the peg slides along the plate
    after_render = render_sheet(drawing)
    after = next(p for p in after_render.prims if p.owner.startswith("dim:") and p.kind == "text").pts[0]
    assert not after_render.dangling and math.dist(before, after) > 5.0  # the dimension went along
    assert "Ø8" in texts_of(after_render)
    # an edge length on the plate (another component)
    source = source_for(drawing)
    ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[-40, -20], [40, -20]], "edge": "length"}))
    assert dim_of(session)["attach"]["anchors"][0]["component"] == source.components[0].id
    assert "80" in texts_of(render_sheet(drawing))
    # deleting the component a dimension belongs to: dangling with a reason, not a crash
    document = load_assembly(asm)
    ok(Session(document).execute("component_delete", {"component_id": peg.id}))
    save_assembly(document, asm)
    touch(asm)
    gone = render_sheet(drawing)
    first = dim_of(session, 0)
    assert f"dim:{first['id']}" in gone.dangling and "零組件" in gone.dangling[f"dim:{first['id']}"]


# -- DXF DIMENSION entities -------------------------------------------------------------------------------------------


def block_text(doc, entity):
    return " ".join(unescape(t.text) for t in doc.blocks.get(entity.dxf.geometry) if t.dxftype() == "MTEXT")


def test_dxf_has_real_dimension_entities_with_the_model_values(tmp_path):
    plate = make_featured_plate(tmp_path / "p.shcad", fillet=None, chamfer=None)
    session = Session(new_drawing_document(str(plate)))
    top = new_view(session, "top")
    manual = [
        ("horizontal", [[-50, -30], [50, -30]], [0, -45]),
        ("vertical", [[-20, -30], [-20, 30]], [70, 0]),
        ("aligned", [[-50, -30], [50, 30]], [0, 60]),
        ("angle", [[-50, -30], [50, -30], [-50, 30]], [-35, -15]),
    ]
    for kind, pts, placement in manual:
        ok(session.execute("dimension_add", {"view_id": top, "type": kind, "pts": pts, "placement": placement}))
    ok(session.execute("dimension_add", {"view_id": top, "type": "diameter", "pts": [[-30, -15]], "radius": 3, "placement": [-50, -50]}))
    ok(session.execute("dimension_add", {"view_id": top, "type": "radius", "pts": [[30, 15]], "radius": 3, "placement": [38, 22]}))
    ok(session.execute("dimension_add", {"view_id": top, "type": "horizontal", "pts": [[-30, 10], [30, 10]], "placement": [0, 25], "text": "約 <DIM> mm"}))
    ok(session.execute("dimension_import_model", {}))  # the hole callout
    ok(session.execute("drawing_export_dxf", {"path": str(tmp_path / "o.dxf")}))
    doc = ezdxf.readfile(tmp_path / "o.dxf")
    msp = doc.modelspace()
    dims = list(msp.query("DIMENSION"))
    assert len(dims) == 7 and all(e.dxf.layer == "DIMENSIONS" for e in dims)
    assert "SHINCAD" in doc.dimstyles
    assert not [t for t in msp.query("TEXT") if t.dxf.layer == "DIMENSIONS"]  # no loose dimension text any more
    kinds = sorted(e.dxf.dimtype & 7 for e in dims)
    assert kinds == [0, 0, 0, 0, 3, 4, 5]  # linear x4 (ezdxf writes an aligned one as a rotated linear), diameter, radius, 3-point angular
    shown = {block_text(doc, e) for e in dims}
    assert {"100", "60", "%%c6", "R3"} <= shown and "約 60 mm" in shown
    linear = next(e for e in dims if block_text(doc, e) == "100")
    assert linear.get_measurement() == pytest.approx(100.0)
    aligned = next(e for e in dims if e.dxf.dimtype & 7 == 0 and e.dxf.angle % 90 > 1)
    assert aligned.get_measurement() == pytest.approx(math.hypot(100, 60))
    angular = next(e for e in dims if e.dxf.dimtype & 7 == 5)
    assert angular.get_measurement() == pytest.approx(90.0)
    # hole callouts: a leader and its MTEXT
    assert len(list(msp.query("LEADER"))) >= 1
    callout = [unescape(m.text) for m in msp.query("MTEXT")]
    assert any("Ø6" in t and "通孔" in t for t in callout), callout


def test_dxf_dimension_values_use_the_view_scale(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    view = ok(session.execute("view_add", {"orientation": "top", "scale": "1:2"}))["view_id"]
    ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[-50, -30], [50, -30]]}))
    ok(session.execute("drawing_export_dxf", {"path": str(tmp_path / "s.dxf")}))
    doc = ezdxf.readfile(tmp_path / "s.dxf")
    entity = next(iter(doc.modelspace().query("DIMENSION")))
    assert entity.get_measurement() == pytest.approx(50.0)  # 100 mm drawn at 1:2
    assert block_text(doc, entity) == "100"  # but the dimension shows the model value
    assert entity.override().get("dimlfac") == pytest.approx(2.0)


# -- offset sections and hatch ----------------------------------------------------------------------------------------


@pytest.fixture()
def holes_plate(tmp_path):
    return make_featured_plate(tmp_path / "h.shcad", fillet=None, chamfer=None)  # four holes at (20|80, 15|45) of 100 x 60


def section_geometry(session, view_id):
    drawing = session.document.drawing_data
    return compute_view(drawing, item_by_id(drawing, "views", view_id), source_for(drawing))


def vertical_xs(geometry):
    return sorted({round(abs(c[1][0]), 3) for c in geometry.visible if c[0] == "line" and abs(c[1][0] - c[2][0]) < 1e-6 and abs(c[1][1] - c[2][1]) > 5})


OFFSET = [[-50, -15], [0, -15], [0, 15], [50, 15]]


def test_offset_section_cuts_holes_on_two_planes_without_a_line_at_the_jog(holes_plate):
    session = Session(new_drawing_document(str(holes_plate)))
    top = new_view(session, "top")  # model coordinates: holes at (+-30, -15) and (+-30, 15), radius 3
    section = ok(session.execute("view_section_add", {"parent_id": top, "path": OFFSET}))["view_id"]
    geometry = section_geometry(session, section)
    xs = vertical_xs(geometry)
    assert xs.count(27.0) == 1 and xs.count(33.0) == 1  # the second plane cuts the hole at x=+30 ...
    assert 0.0 not in xs  # ... and nothing is drawn where the plane jogs
    assert len(geometry.hatch_chains) >= 8  # a cut face per plane, each with its hole walls
    render = render_sheet(session.document.drawing_data)
    mark = [p for p in render.prims if p.owner == f"viewline:{section}"]
    assert len([p for p in mark if p.kind == "line" and p.width == 0.7]) >= 6  # thick pieces at both ends and at the jogs
    # a straight section along y=15 would cut the same holes at x=+30 but the plain one at y=-15 would not show hole (30, 15) cut
    plain = ok(session.execute("view_section_add", {"parent_id": top, "p1": [-50, -15], "p2": [50, -15]}))["view_id"]
    assert len(section_geometry(session, plain).hatch_chains) >= 8


def test_offset_section_path_is_validated_and_editable(holes_plate):
    session = Session(new_drawing_document(str(holes_plate)))
    top = new_view(session, "top")
    for bad in (
        [[-50, -15], [50, 15], [60, 15]],  # a diagonal segment is neither a cut nor a jog
        [[-50, -15], [0, -15], [0, 15]],  # ends with a jog
        [[-50, -15], [0, -15], [0, 15], [-20, 15]],  # goes back
    ):
        result = session.execute("view_section_add", {"parent_id": top, "path": bad})
        assert not result.ok and "剖面線" in result.message
    assert not session.execute("view_section_add", {"parent_id": top}).ok
    section = ok(session.execute("view_section_add", {"parent_id": top, "path": OFFSET, "flip": True}))["view_id"]
    assert vertical_xs(section_geometry(session, section))
    ok(session.execute("view_edit", {"view_id": section, "section_line": [[-50, 0], [50, 0]]}))
    assert "path" not in item_by_id(session.document.drawing_data, "views", section)["section"]
    ok(session.execute("view_edit", {"view_id": section, "section_path": OFFSET}))
    assert len(item_by_id(session.document.drawing_data, "views", section)["section"]["path"]) == 4


def test_hatch_angle_and_spacing_per_section_view(holes_plate, tmp_path):
    session = Session(new_drawing_document(str(holes_plate)))
    top = new_view(session, "top")
    default = ok(session.execute("view_section_add", {"parent_id": top, "p1": [-50, -15], "p2": [50, -15]}))["view_id"]
    custom = ok(session.execute("view_section_add", {
        "parent_id": top, "p1": [-50, -15], "p2": [50, -15], "hatch_angle": 135, "hatch_spacing": 1.5, "position": [300, 200],
    }))["view_id"]

    def hatch(render, view_id):
        return [p for p in render.prims if p.layer == "HATCH" and p.group == view_id]

    render = render_sheet(session.document.drawing_data)
    a, b = hatch(render, default), hatch(render, custom)
    assert a and b and len(b) > len(a)  # a tighter spacing gives more lines

    def angle(p):
        return round(math.degrees(math.atan2(p.pts[1][1] - p.pts[0][1], p.pts[1][0] - p.pts[0][0])) % 180.0)

    assert {angle(p) for p in a} == {45} and {angle(p) for p in b} == {135}
    ok(session.execute("view_edit", {"view_id": default, "hatch_angle": 30}))
    assert {angle(p) for p in hatch(render_sheet(session.document.drawing_data), default)} == {30}
    assert not session.execute("view_edit", {"view_id": top, "hatch_angle": 30}).ok  # only section views have section lines
    assert not session.execute("view_section_add", {"parent_id": top, "p1": [-50, 0], "p2": [50, 0], "hatch_spacing": 0.1}).ok
    target = tmp_path / "h.shdrw"
    save_drawing(session.document, target)
    loaded = load_drawing(target).drawing_data
    assert item_by_id(loaded, "views", custom)["hatch"] == {"angle": 135.0, "spacing": 1.5}


# -- collision-aware placement ----------------------------------------------------------------------------------------


def text_boxes(drawing):
    source = source_for(drawing)
    views = {v["id"]: v for v in drawing["views"]}
    boxes = {}
    for dim in drawing["dimensions"]:
        view = views[dim["view"]]
        to_paper, scale = view_transform(drawing, view, compute_view(drawing, view, source))
        effective, _ = resolve_dimension(drawing, dim, view, source)
        boxes[dim["id"]] = layout._prim_parts(dim_prims(effective, to_paper, scale))[1]
    return boxes


def view_grid(drawing):
    source = source_for(drawing)
    grid = layout._Grid()
    for view in drawing["views"]:
        geometry = compute_view(drawing, view, source)
        to_paper, _scale = view_transform(drawing, view, geometry)
        for seg in layout._curve_segments(geometry.curves(), to_paper):
            grid.add(seg)
    return grid


def test_declutter_separates_piled_up_callouts_and_keeps_hand_placed_dimensions(tmp_path):
    plate = make_featured_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    ids = ok(session.execute("view_standard_add", {}))
    ok(session.execute("dimension_import_model", {}))
    drawing = session.document.drawing_data
    manual = ok(session.execute("dimension_add", {
        "view_id": ids["top"], "type": "horizontal", "pts": [[-50, -30], [50, -30]], "placement": [0, -48],
    }))["dimension_id"]
    kept = list(item_by_id(drawing, "dimensions", manual)["placement"])
    assert "auto" not in item_by_id(drawing, "dimensions", manual)
    autos = [d for d in drawing["dimensions"] if d.get("auto") and d["view"] == ids["top"]]
    assert len(autos) >= 2
    for dim in autos:  # pile everything of the top view up on one spot
        dim["placement"] = list(autos[0]["placement"])
    assert ok(session.execute("dimension_declutter", {}))["moved"] >= 1
    assert item_by_id(drawing, "dimensions", manual)["placement"] == kept
    flat = [(d, b) for d, bs in text_boxes(drawing).items() for b in bs]
    for i, (da, a) in enumerate(flat):
        for db, b in flat[i + 1:]:
            if da != db:
                assert not layout._boxes_overlap(a, b), (da, db)
    assert ok(session.execute("dimension_declutter", {}))["moved"] == 0  # idempotent: nothing left to fix


def test_import_places_model_items_clear_of_the_view_geometry(tmp_path):
    plate = make_featured_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    ok(session.execute("view_standard_add", {}))
    ok(session.execute("dimension_import_model", {}))
    drawing = session.document.drawing_data
    grid = view_grid(drawing)
    assert drawing["dimensions"]
    for dim_id, boxes in text_boxes(drawing).items():
        for box in boxes:
            assert not any(layout._seg_hits_box(seg, box) for seg in grid.near(box)), dim_id


def test_declutter_command_without_dimensions_and_with_a_bad_id(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    assert ok(session.execute("dimension_declutter", {}))["moved"] == 0
    assert not session.execute("dimension_declutter", {"view_id": "nope"}).ok
