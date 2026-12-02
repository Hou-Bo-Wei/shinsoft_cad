"""Wave N: dress-up feature model items (holes, fillets, chamfers ...) and dimensions that follow the model."""

import os

import pytest
from drawing_helpers import make_dimensioned_plate, make_featured_plate

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.drawing.annotate import dim_text
from shincad.drawing.fileio import load_drawing, new_drawing_document, save_drawing
from shincad.drawing.render import render_sheet
from shincad.kernel import references as refs
from shincad.kernel.topology import list_edges


def ok(result):
    assert result.ok, result.message
    return result.data


def touch(path):
    info = path.stat()
    os.utime(path, (info.st_atime + 5, info.st_mtime + 5))


def edit_part(path, action):
    """Open the part file, run ``action(session, part)`` on it, save it again (as if edited in the part window)."""
    document = load_document(path)
    action(Session(document), document.parts[0])
    save_document(document, path)
    touch(path)


def corner_edges(part, width, depth):
    return [
        e for e in list_edges(part.shape)
        if e.curve_type == "line" and e.direction and abs(abs(e.direction[2]) - 1) < 1e-6 and len(e.face_indices) == 2
        and min(abs(e.center[0]), abs(e.center[0] - width)) < 1e-6 and min(abs(e.center[1]), abs(e.center[1] - depth)) < 1e-6
    ]


@pytest.fixture()
def plate(tmp_path):
    return make_featured_plate(tmp_path / "plate.shcad")


@pytest.fixture()
def drawing(plate):
    return Session(new_drawing_document(str(plate)))


def callouts(session, kind):
    return [d for d in session.document.drawing_data["dimensions"] if d.get("ref", {}).get("callout") == kind]


def texts_of(render):
    return [p.text for p in render.prims if p.kind == "text" and p.layer in ("DIMENSIONS", "DANGLING")]


# -- model items ----------------------------------------------------------------------------------------------------


def test_hole_pattern_gets_one_4x_callout_in_the_view_that_sees_the_circles(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": True}))
    ok(drawing.execute("dimension_import_model", {}))
    holes = callouts(drawing, "hole")
    assert len(holes) == 1 and holes[0]["view"] == ids["top"]
    assert dim_text(holes[0]) == "4X Ø6 通孔"
    assert holes[0]["radius"] == pytest.approx(3.0)


def test_fillet_radius_and_chamfer_are_placed_once_where_seen_true_size(drawing):
    ids = ok(drawing.execute("view_standard_add", {"with_iso": True}))
    ok(drawing.execute("dimension_import_model", {}))
    fillet, chamfer = callouts(drawing, "fillet"), callouts(drawing, "chamfer")
    assert len(fillet) == 1 and fillet[0]["view"] == ids["top"] and fillet[0]["type"] == "radius"
    assert dim_text(fillet[0]) == "R5"
    assert len(chamfer) == 1 and chamfer[0]["view"] == ids["front"] and dim_text(chamfer[0]) == "C2"
    assert not [d for d in drawing.document.drawing_data["dimensions"] if d["view"] == ids["iso"]]
    render = render_sheet(drawing.document.drawing_data)
    assert {"R5", "C2", "4X Ø6 通孔"} <= set(texts_of(render))
    assert not render.dangling


def test_counterbore_hole_gets_a_second_line(tmp_path):
    path = make_featured_plate(tmp_path / "cb.shcad", hole_type="counterbore", fillet=None, chamfer=None)
    session = Session(new_drawing_document(str(path)))
    ok(session.execute("view_standard_add", {"with_iso": False}))
    ok(session.execute("dimension_import_model", {}))
    (hole,) = callouts(session, "hole")
    assert hole["lines"] == ["4X Ø6 ▽8", "柱孔 Ø12 ▽3"]
    assert hole["radius"] == pytest.approx(6.0)  # the leader points at the outer (counterbore) circle
    render = render_sheet(session.document.drawing_data)
    assert {"4X Ø6 ▽8", "柱孔 Ø12 ▽3"} <= set(texts_of(render))


def test_import_is_repeatable_and_keeps_placements(drawing):
    ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("dimension_import_model", {}))
    hole = callouts(drawing, "hole")[0]
    ok(drawing.execute("dimension_edit", {"dimension_id": hole["id"], "placement": [5.0, 40.0]}))
    data = ok(drawing.execute("dimension_import_model", {}))
    assert data["added"] == 0 and data["removed"] == 0 and data["updated"] >= 3
    assert callouts(drawing, "hole")[0]["placement"] == [5.0, 40.0]


# -- dimensions follow the model ---------------------------------------------------------------------------------


def test_model_items_follow_a_changed_part_even_after_reopening(drawing, plate, tmp_path):
    ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("dimension_import_model", {}))
    before = list(callouts(drawing, "hole")[0]["pts"][0])

    def change(session, part):
        hole_feature = next(f for f in part.features if f.type == "hole")
        ok(session.execute("feature_edit", {"part_id": part.id, "feature_id": hole_feature.id, "params": {**hole_feature.params, "diameter": 8.0}}))
        pattern = next(f for f in part.features if f.type == "linear_pattern")
        ok(session.execute("feature_edit", {"part_id": part.id, "feature_id": pattern.id, "params": {**pattern.params, "count": 3, "spacing": 30.0}}))

    edit_part(plate, change)
    texts = texts_of(render_sheet(drawing.document.drawing_data))
    assert "6X Ø8 通孔" in texts and "4X Ø6 通孔" not in texts
    assert callouts(drawing, "hole")[0]["pts"][0] == before  # rendering never writes the document
    target = tmp_path / "d.shdrw"
    save_drawing(drawing.document, target)
    assert "6X Ø8 通孔" in texts_of(render_sheet(load_drawing(target).drawing_data))


def test_manual_dimensions_attach_to_vertices_and_follow_width_changes(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    view = ok(session.execute("view_add", {"orientation": "top"}))["view_id"]
    data = ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[-50, -30], [50, -30]]}))
    assert data["attached"] is True
    dim = session.document.drawing_data["dimensions"][0]
    assert len(dim["attach"]["anchors"]) == 2
    free = ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[-12.3, 4.0], [20.0, 4.0]]}))
    assert free["attached"] is False  # not on a vertex: stays a plain coordinate dimension
    assert "100" in texts_of(render_sheet(session.document.drawing_data))
    make_dimensioned_plate(plate, width=140.0)
    touch(plate)
    render = render_sheet(session.document.drawing_data)
    assert "140" in texts_of(render) and "100" not in texts_of(render)
    assert not render.dangling
    make_dimensioned_plate(plate, width=150.0)
    touch(plate)
    target = tmp_path / "m.shdrw"
    save_drawing(session.document, target)
    assert "150" in texts_of(render_sheet(load_drawing(target).drawing_data))


def test_attached_diameter_and_centre_marks_follow_the_holes(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    view = ok(session.execute("view_add", {"orientation": "top"}))["view_id"]
    ok(session.execute("center_mark_add", {"view_id": view}))
    ok(session.execute("dimension_add", {"view_id": view, "type": "diameter", "pts": [[-25, 0]], "radius": 5}))
    data = session.document.drawing_data
    assert data["dimensions"][0]["attach"] and all("attach" in m for m in data["marks"])
    make_dimensioned_plate(plate, width=160.0)  # the holes move to 25 % and 75 % of the new width
    touch(plate)
    render = render_sheet(data)
    assert "Ø10" in texts_of(render) and not render.dangling
    centres = sorted(round(p.pts[0][0], 3) for p in render.prims if p.owner.startswith("mark:") and p.kind == "line" and p.pts[0][1] == p.pts[1][1])
    assert len(centres) == 2  # two centre marks, drawn at the holes' new positions


def test_removed_geometry_makes_the_dimension_dangling_and_reimport_cleans_up(drawing, plate):
    ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("dimension_import_model", {}))
    assert len(callouts(drawing, "chamfer")) == 1

    def drop_chamfer(session, part):
        chamfer = next(f for f in part.features if f.type == "chamfer")
        ok(session.execute("feature_delete", {"part_id": part.id, "feature_id": chamfer.id}))

    edit_part(plate, drop_chamfer)
    render = render_sheet(drawing.document.drawing_data)
    chamfer = callouts(drawing, "chamfer")[0]
    assert "已不存在" in render.dangling[f"dim:{chamfer['id']}"]
    olive = [p for p in render.prims if p.owner == f"dim:{chamfer['id']}"]
    assert olive and all(p.layer == "DANGLING" for p in olive)
    assert "C2" in texts_of(render)  # still drawn where it was, with its last value
    data = ok(drawing.execute("dimension_import_model", {}))
    assert data["removed"] == 1 and not callouts(drawing, "chamfer")
    assert not render_sheet(drawing.document.drawing_data).dangling


def test_manual_dimension_dangles_when_its_vertex_disappears_and_can_be_repicked(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    view = ok(session.execute("view_add", {"orientation": "top"}))["view_id"]
    ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[-50, -30], [50, -30]]}))

    def fillet_corners(session_, part):
        edges = corner_edges(part, 100, 60)
        assert len(edges) == 4
        ok(session_.execute("feature_add", {
            "part_id": part.id, "type": "fillet",
            "params": {"edges": [{"kind": "edge", "selector": refs.edge_reference(part.shape, e.index)} for e in edges], "radius": 5.0},
        }))

    edit_part(plate, fillet_corners)
    render = render_sheet(session.document.drawing_data)
    dim_id = session.document.drawing_data["dimensions"][0]["id"]
    assert f"dim:{dim_id}" in render.dangling
    bad = session.execute("dimension_reattach", {"dimension_id": dim_id})
    assert not bad.ok and "找不到" in bad.message
    done = ok(session.execute("dimension_reattach", {"dimension_id": dim_id, "pts": [[-45, -30], [45, -30]]}))
    assert done["value"] == pytest.approx(90)
    assert not render_sheet(session.document.drawing_data).dangling


def test_old_dimensions_without_references_are_untouched(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    view = ok(session.execute("view_add", {"orientation": "top"}))["view_id"]
    data = session.document.drawing_data
    data["dimensions"].append(
        {"id": "dim9", "view": view, "type": "horizontal", "pts": [[-50, -30], [50, -30]], "source": "manual", "text": "", "placement": [0, 40]}
    )
    make_dimensioned_plate(plate, width=140.0)
    touch(plate)
    render = render_sheet(data)
    assert "100" in texts_of(render) and not render.dangling


def test_dimension_edit_with_free_points_drops_the_attachment(drawing):
    ok(drawing.execute("view_standard_add", {"with_iso": False}))
    view = drawing.document.drawing_data["views"][1]["id"]  # the top view
    dim_id = ok(drawing.execute("dimension_add", {"view_id": view, "type": "vertical", "pts": [[-50, -25], [-50, 25]]}))["dimension_id"]
    assert "attach" in drawing.document.drawing_data["dimensions"][0]
    ok(drawing.execute("dimension_edit", {"dimension_id": dim_id, "pts": [[-12.3, 4.0], [-12.3, 20.0]]}))
    assert "attach" not in drawing.document.drawing_data["dimensions"][0]


# -- more item types ----------------------------------------------------------------------------------------------


def _box_part(path, *, extra, name="box"):
    """A 60 x 40 x 30 box on the top plane; ``extra(session, part_id, part, sketch_id)`` adds more features."""
    from assembly_helpers import _add
    from shincad.core.document import Document
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    document = Document(name=name)
    session = Session(document)
    part_id = session.execute("part_create", {"name": name}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    rect = sketch.add_rectangle(0, 0, 60, 40)
    sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "extrude", {"sketch": sid, "depth": 30, "mode": "add"})
    extra(session, part_id, document.parts[0], rect)
    save_document(document, path)
    return path


def test_shell_thickness_and_draft_angle_items(tmp_path):
    from assembly_helpers import _add
    from shincad.kernel.topology import list_faces

    def extra(session, part_id, part, _rect):
        faces = list_faces(part.shape)
        top = max((f for f in faces if f.surface_type == "plane"), key=lambda f: f.center[2])
        sides = [f for f in faces if f.surface_type == "plane" and abs(f.center[2] - 15) < 1e-6 and abs(f.normal[0]) > 0.99]
        _add(session, part_id, "draft", {
            "neutral": {"kind": "datum", "name": "top"}, "angle": 3.0, "flip": True,
            "faces": [{"kind": "face", "selector": refs.face_reference(part.shape, f.index)} for f in sides],
        })
        top = max((f for f in list_faces(part.shape) if f.surface_type == "plane"), key=lambda f: f.center[2])
        _add(session, part_id, "shell", {"faces": [{"kind": "face", "selector": refs.face_reference(part.shape, top.index)}], "thickness": 3.0})

    path = _box_part(tmp_path / "box.shcad", extra=extra)
    session = Session(new_drawing_document(str(path)))
    ids = ok(session.execute("view_standard_add", {"with_iso": False}))
    ok(session.execute("dimension_import_model", {}))
    shell = [d for d in session.document.drawing_data["dimensions"] if d["ref"].get("callout") == "shell"]
    draft = callouts(session, "draft")
    assert len(shell) == 1 and shell[0]["view"] == ids["top"] and dim_text(shell[0]) == "3"
    assert len(draft) == 1 and dim_text(draft[0]) == "拔模 3°" and draft[0]["view"] in (ids["front"], ids["right"])
    assert {"3", "拔模 3°"} <= set(texts_of(render_sheet(session.document.drawing_data)))


def test_edge_distance_sketch_dimensions_are_imported(tmp_path):
    from assembly_helpers import _add
    from shincad.core.document import Document
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    document = Document(name="ed")
    session = Session(document)
    part_id = session.execute("part_create", {"name": "ed"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    rect = sketch.add_rectangle(0, 0, 60, 40)
    circle, _centre = sketch.add_circle_xy(30, 20, 5.0)
    sketch.add_constraint("edge_distance", [circle, rect.left], 25.0, conditions=("min", ""))
    sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "extrude", {"sketch": sid, "depth": 5, "mode": "add"})
    path = tmp_path / "ed.shcad"
    save_document(document, path)
    drawing = Session(new_drawing_document(str(path)))
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("dimension_import_model", {"view_id": ids["top"]}))
    dims = [d for d in drawing.document.drawing_data["dimensions"] if d["ref"].get("constraint")]
    assert len(dims) == 1 and dims[0]["type"] == "horizontal"
    assert dim_text(dims[0]) == "25"


# -- exploded assembly views --------------------------------------------------------------------------------------


def _exploded_assembly(tmp_path):
    from drawing_helpers import make_assembly_file

    from shincad.assembly.fileio import load_assembly, save_assembly

    path = make_assembly_file(tmp_path)
    document = load_assembly(path)
    result = Session(document).execute("explode_step_add", {"components": ["comp2", "comp3"], "direction": {"axis": "z"}, "distance": 40})
    assert result.ok, result.message
    save_assembly(document, path)
    return path


def test_view_can_be_shown_exploded_with_the_assembly_explode_steps(tmp_path):
    path = _exploded_assembly(tmp_path)
    session = Session(new_drawing_document(str(path)))
    ids = ok(session.execute("view_standard_add", {"with_iso": False}))
    front_box = render_sheet(session.document.drawing_data).view_boxes[ids["front"]]
    right_box = render_sheet(session.document.drawing_data).view_boxes[ids["right"]]
    ok(session.execute("view_edit", {"view_id": ids["front"], "exploded": True}))
    exploded = render_sheet(session.document.drawing_data)
    assert exploded.view_boxes[ids["front"]][3] - exploded.view_boxes[ids["front"]][1] == pytest.approx(front_box[3] - front_box[1] + 40 * session.document.drawing_data["sheets"][0]["scale"])
    # the right and top views are projected from the front view and follow its state; the others stay as they were
    assert exploded.view_boxes[ids["right"]][3] - exploded.view_boxes[ids["right"]][1] > right_box[3] - right_box[1] + 1
    ok(session.execute("view_edit", {"view_id": ids["front"], "exploded": False}))
    assert render_sheet(session.document.drawing_data).view_boxes[ids["front"]] == pytest.approx(front_box)


def test_balloons_follow_the_exploded_components_and_the_option_is_validated(tmp_path, plate):
    path = _exploded_assembly(tmp_path)
    session = Session(new_drawing_document(str(path)))
    ids = ok(session.execute("view_standard_add", {"with_iso": False, "exploded": True}))
    ok(session.execute("balloon_add", {"view_id": ids["front"], "component_id": "comp2"}))
    exploded_target = session.document.drawing_data["balloons"][0]["target"]
    ok(session.execute("view_edit", {"view_id": ids["front"], "exploded": False}))
    ok(session.execute("balloon_add", {"view_id": ids["front"], "component_id": "comp3"}))
    assembled_target = session.document.drawing_data["balloons"][1]["target"]
    assert exploded_target[1] - assembled_target[1] == pytest.approx(40, abs=1e-6)
    assert not session.execute("view_edit", {"view_id": ids["top"], "exploded": True}).ok  # derived views follow their parent
    part_session = Session(new_drawing_document(str(plate)))
    assert not part_session.execute("view_add", {"orientation": "front", "exploded": True}).ok


def test_partial_revolve_gets_an_angle_dimension_in_the_view_along_its_axis(tmp_path):
    from assembly_helpers import _add
    from shincad.core.document import Document
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    document = Document(name="rev")
    session = Session(document)
    part_id = session.execute("part_create", {"name": "rev"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("front"))  # x to the right, y = world Z
    sketch.add_line_xy(0, 0, 0, 30, construction=True)  # the axis: world Z
    sketch.add_rectangle(5, 0, 15, 30)
    sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "revolve", {"sketch": sid, "angle": 120})
    path = tmp_path / "rev.shcad"
    save_document(document, path)
    drawing = Session(new_drawing_document(str(path)))
    ids = ok(drawing.execute("view_standard_add", {"with_iso": False}))
    ok(drawing.execute("dimension_import_model", {}))
    angles = callouts(drawing, "revolve")
    assert len(angles) == 1 and angles[0]["view"] == ids["top"]
    assert dim_text(angles[0]) == "120°"
    assert "120°" in texts_of(render_sheet(drawing.document.drawing_data))
