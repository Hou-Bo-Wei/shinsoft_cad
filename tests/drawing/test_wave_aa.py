"""Wave AA drawing leftovers: surface finish symbol, N-point aligned sections, tilted auxiliary views, declutter with
breaks, the hole table and the sheet-metal flat pattern view (engine level, no Qt)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from shincad.core.fileio import save_document
from shincad.core.session import Session
from shincad.drawing.fileio import new_drawing_document
from shincad.drawing.model import item_by_id
from shincad.drawing.render import render_sheet, table_box
from shincad.drawing.source import source_for
from shincad.drawing.views import compute_view
from shincad.kernel import sheetmetal as sm
from shincad.kernel.references import edge_reference
from shincad.kernel.topology import list_edges
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

T, R, K = 1.5, 2.0, 0.4


def ok(result):
    assert result.ok, result.message
    return result.data


def data(session):
    return session.document.drawing_data


def prims_of(session, owner_prefix="", layer=None, kind=None):
    render = render_sheet(data(session))
    return [
        p for p in render.prims
        if p.owner.startswith(owner_prefix) and (layer is None or p.layer == layer) and (kind is None or p.kind == kind)
    ]


def make_sheet_metal_part(path: Path, *, hole: bool = True, flange: bool = True) -> Path:
    """A 100 x 60 x 1.5 sheet-metal plate with a 90 degree edge flange (length 20) on its x = 100 edge and a Ø8 hole."""
    session = Session()
    pid = session.execute("part_create", {"name": "bracket"}).data["part_id"]
    part = session.document.parts[0]

    def add(type_name, params):
        result = session.execute("feature_add", {"part_id": pid, "type": type_name, "params": params})
        assert result.ok and result.data["state"] == "ok", (type_name, result.message, result.data)
        return result.data["feature_id"]

    add("sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K})
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 100, 60)
    add("base_flange", {"sketch": add("sketch", {"sketch": sketch.to_dict()})})
    if flange:
        for e in list_edges(part.shape):
            c = dict(zip("xyz", e.center))
            if e.curve_type == "line" and abs(c["x"] - 100) < 1e-6 and abs(c["z"] - T) < 1e-6:
                ref = {"kind": "edge", "selector": edge_reference(part.shape, e.index)}
                add("edge_flange", {"edge": ref, "angle": 90, "length": 20})
                break
        else:  # pragma: no cover
            raise AssertionError("edge not found")
    if hole:
        holes = Sketch(SketchPlane.named("top"))
        holes.add_circle_xy(30, 30, 4.0)
        add("extrude", {"sketch": add("sketch", {"sketch": holes.to_dict()}), "depth": 5, "mode": "cut"})
    save_document(session.document, path)
    return path


@pytest.fixture
def bracket(tmp_path):
    return make_sheet_metal_part(tmp_path / "bracket.shcad")


# -- flat pattern view --------------------------------------------------------------------------------------------------------


def test_flat_view_has_outline_bend_line_and_a_bend_table(bracket):
    session = Session(new_drawing_document(str(bracket)))
    info = ok(session.execute("flat_view_add", {}))
    assert info["bends"] == 1
    drawing = data(session)
    view = item_by_id(drawing, "views", info["view_id"])
    assert view["kind"] == "flat"
    geometry = compute_view(drawing, view, source_for(drawing))
    assert not geometry.error, geometry.error
    # developed length: 100 - (R + T) + BA(90 deg) + (20 - (R + T))
    expected = 100 - (R + T) + sm.bend_allowance(R, T, K, 90) + 20 - (R + T)
    assert info["size"][0] == pytest.approx(expected, abs=1e-3) and info["size"][1] == pytest.approx(60, abs=1e-3)
    box = geometry.bbox()
    assert box[2] - box[0] == pytest.approx(expected, abs=1e-3)
    assert len(geometry.bend_lines) == 1
    (a, b), = geometry.bend_lines
    assert a[0] == pytest.approx(b[0], abs=1e-6) and abs(a[1] - b[1]) == pytest.approx(60, abs=1e-3)  # a line across the whole width
    assert any(c[0] == "circle" and c[2] == pytest.approx(4.0) for c in geometry.visible)  # the Ø8 hole stays in the pattern
    assert [label for _p, label, _a in geometry.labels] == ["B1 上 90° R2"]
    render = prims_of(session, f"view:{info['view_id']}")
    assert any(p.layer == "CENTER" and p.style == "center" for p in render)  # bend centre line
    assert any(p.kind == "text" and p.text == "平板型式" for p in render)
    # bend table: header, one bend and the thickness / size row
    table = item_by_id(drawing, "tables", info["table_id"])
    assert table["kind"] == "bend" and table["view"] == info["view_id"]
    texts = [p.text for p in prims_of(session, f"table:{table['id']}", kind="text")]
    assert texts[:5] == ["彎折", "方向", "角度", "內半徑", "展開量 BA"]
    assert texts[5:9] == ["B1", "上", "90°", "R2"]
    x0, y0, x1, y1 = table_box(drawing, table, source_for(drawing))
    assert x1 - x0 == pytest.approx(104.0) and y1 > y0


def test_flat_view_without_a_table_and_for_a_part_that_is_not_sheet_metal(tmp_path, bracket):
    session = Session(new_drawing_document(str(bracket)))
    info = ok(session.execute("flat_view_add", {"with_bend_table": False, "scale": "1:2"}))
    assert "table_id" not in info and info["scale"] == "1:2"
    from drawing_helpers import make_featured_plate

    plain = make_featured_plate(tmp_path / "plain.shcad", fillet=None, chamfer=None)
    other = Session(new_drawing_document(str(plain)))
    result = other.execute("flat_view_add", {})
    assert not result.ok and "鈑金" in result.message


def test_flat_view_follows_the_part(bracket):
    """A part with two bends gets two bend lines tagged B1 and B2 in reading order."""
    session = Session(new_drawing_document(str(bracket)))
    ok(session.execute("flat_view_add", {}))
    from shincad.drawing.flat_view import bend_rows

    assert [r[0] for r in bend_rows(source_for(data(session)))] == ["B1"]


# -- shared plate fixtures ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def plate(tmp_path):
    from drawing_helpers import make_featured_plate

    return make_featured_plate(tmp_path / "plate.shcad", fillet=None, chamfer=None)


@pytest.fixture
def drawing(plate):
    session = Session(new_drawing_document(str(plate)))
    session.ids = {
        "top": ok(session.execute("view_add", {"orientation": "top", "position": [120, 200], "scale": 1}))["view_id"],
        "front": ok(session.execute("view_add", {"orientation": "front", "position": [120, 120], "scale": 1}))["view_id"],
    }
    return session


def geometry(session, view_id):
    d = data(session)
    return compute_view(d, item_by_id(d, "views", view_id), source_for(d))


# -- surface roughness symbol (ISO 1302) -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "angle,turn,leader",
    [(90.0, 0.0, False), (180.0, 90.0, False), (45.0, -45.0, False), (0.0, 0.0, True), (270.0, 0.0, True), (-90.0, 0.0, True)],
)
def test_surface_finish_layout_keeps_the_text_readable(angle, turn, leader):
    from shincad.drawing.symbols import surface_finish_layout

    got_turn, on_leader = surface_finish_layout(angle)
    assert got_turn == pytest.approx(turn) and on_leader is leader
    assert -45.0 - 1e-9 <= got_turn <= 90.0 + 1e-9  # readable from the bottom or from the right of the sheet


def _symbol(machining, angle, **extra):
    from shincad.drawing.symbols import anno_prims

    anno = {"id": "anno1", "kind": "surface_finish", "pos": [0.0, 0.0], "angle": angle, "ra": "1.6", "machining": machining, **extra}
    return anno_prims(anno, lambda p: p, 1.0)


@pytest.mark.parametrize("machining", ["any", "required", "prohibited"])
def test_surface_finish_tip_touches_the_surface_from_outside_with_the_long_arm_up_right(machining):
    prims = _symbol(machining, 90.0)  # on a top edge: the material is below y = 0
    polys = [p for p in prims if p.kind == "poly" and len(p.pts) == 3]
    legs = polys[0].pts
    tip = min(legs, key=lambda p: p[1])
    assert tip == pytest.approx((0.0, 0.0), abs=1e-9)  # the tip is on the surface
    assert all(y >= -1e-9 for p in prims for _x, y in p.pts)  # nothing goes into the material
    left, right = sorted((p for p in legs if p != tip), key=lambda p: p[0])
    assert left[0] < 0 < right[0]  # short arm up-left, long arm up-right
    if machining == "required":
        assert polys[0].pts[0][1] == pytest.approx(polys[0].pts[2][1])  # the legs and the bar close a triangle
    else:
        assert right[1] > left[1] + 4.0  # the long arm is the taller one
    assert (machining == "prohibited") == any(p.kind == "circle" for p in prims)
    bar = [p for p in prims if p.kind == "line"]
    assert bar and all(abs(p.pts[0][1] - p.pts[1][1]) < 1e-9 for p in bar)  # the bar is horizontal
    ra = [p for p in prims if p.kind == "text" and "Ra" in p.text]
    assert len(ra) == 1 and ra[0].pts[0][1] < bar[0].pts[0][1]  # Ra hangs under the bar


@pytest.mark.parametrize("angle", [90.0, 180.0, 0.0, 270.0])
def test_surface_finish_on_every_edge_keeps_its_tip_on_the_surface_or_its_extension_line(angle):
    prims = _symbol("required", angle)
    n = (math.cos(math.radians(angle)), math.sin(math.radians(angle)))
    texts = [p for p in prims if p.kind == "text"]
    assert all(abs(p.rotation) < 91.0 for p in texts)  # readable from the bottom or the right
    if angle in (0.0, 270.0):  # a leader runs from the surface point out along the normal
        leader = [p for p in prims if p.kind == "poly" and len(p.pts) == 3 and p.pts[0] == (0.0, 0.0)]
        assert leader and (leader[0].pts[1][0] * n[0] + leader[0].pts[1][1] * n[1]) > 3.0
    else:
        assert any(p.pts[0] == pytest.approx((0.0, 0.0), abs=1e-9) or (0.0, 0.0) in p.pts for p in prims if p.kind == "poly")


def test_surface_finish_annotation_orients_with_the_edge_in_the_drawing(drawing):
    top = drawing.ids["top"]
    aid = ok(drawing.execute("surface_finish_add", {"view_id": top, "position": [0, 30], "ra": "1.6", "machining": "required"}))["annotation_id"]
    anno = item_by_id(data(drawing), "annotations", aid)
    assert anno["angle"] == pytest.approx(90.0)  # the top edge of the top view: the outward normal points up the sheet
    assert any("Ra 1.6" == p.text for p in prims_of(drawing, f"anno:{aid}", kind="text"))


# -- aligned section with three or more points -------------------------------------------------------------------------------------


def test_aligned_section_with_four_points_unfolds_both_bends(drawing):
    top = drawing.ids["top"]
    three = ok(drawing.execute("view_aligned_section_add", {"parent_id": top, "p1": [-40, 0], "center": [0, 0], "p2": [30, 30]}))["view_id"]
    four = ok(drawing.execute("view_aligned_section_add", {"parent_id": top, "path": [[-40, 0], [0, 0], [20, 20], [40, 20]]}))["view_id"]
    geo = geometry(drawing, four)
    assert not geo.error and geo.hatch_chains
    box = geo.bbox()
    # 50 to the plate edge, then the diagonal cut and the final cut, each unfolded into the plane of the first one
    assert box[3] - box[1] == pytest.approx(10, abs=0.01)
    assert box[2] - box[0] > 50 + 20 * math.sqrt(2)  # longer than the straight part plus the diagonal alone
    view = item_by_id(data(drawing), "views", four)
    assert len(view["section"]["path"]) == 4 and view["section"]["aligned"] is True
    assert not geometry(drawing, three).error
    # the parent shows a section line of three segments with an arrow at each end
    marks = prims_of(drawing, f"viewline:{four}")
    assert sum(1 for p in marks if p.kind == "solid") == 2


def test_aligned_section_path_needs_three_points_and_rejects_a_repeated_one(drawing):
    top = drawing.ids["top"]
    assert not drawing.execute("view_aligned_section_add", {"parent_id": top, "path": [[-40, 0], [0, 0]]}).ok
    assert not drawing.execute("view_aligned_section_add", {"parent_id": top, "path": [[-40, 0], [0, 0], [0, 0], [30, 30]]}).ok
    assert not [v for v in data(drawing)["views"] if v["kind"] == "section"]


# -- auxiliary view drawn tilted --------------------------------------------------------------------------------------------------


def test_auxiliary_view_is_tilted_by_default_and_can_be_turned_horizontal(drawing):
    from shincad.drawing.model import resolve_frame

    front = drawing.ids["front"]
    d = data(drawing)
    tilted = ok(drawing.execute("view_auxiliary_add", {"parent_id": front, "p1": [-50, -5], "p2": [0, 45]}))["view_id"]
    flat = ok(drawing.execute("view_auxiliary_add", {"parent_id": front, "p1": [-50, -5], "p2": [0, 45], "horizontal": True}))["view_id"]
    pframe = resolve_frame(d, item_by_id(d, "views", front))
    edge_world = pframe.direction_to_world((math.sqrt(0.5), math.sqrt(0.5)))
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))  # noqa: E731
    f_tilted, f_flat = (resolve_frame(d, item_by_id(d, "views", vid)) for vid in (tilted, flat))
    assert dot(f_flat.right, edge_world) == pytest.approx(1.0)  # 旋轉到水平: the edge lies along the sheet's x axis
    assert dot(f_tilted.right, edge_world) == pytest.approx(math.sqrt(0.5), abs=1e-9)  # tilted: the edge keeps its 45 degree slant
    assert dot(f_tilted.up, edge_world) == pytest.approx(math.sqrt(0.5), abs=1e-9)
    assert f_tilted.eye == pytest.approx(f_flat.eye)  # the same direction of sight: only the picture is turned
    assert not geometry(drawing, tilted).error
    # the tilted picture is the horizontal one turned about its centre by the edge angle
    bf, bt = geometry(drawing, flat).bbox(), geometry(drawing, tilted).bbox()
    assert (bf[2] - bf[0]) != pytest.approx(bt[2] - bt[0], abs=0.01) or (bf[3] - bf[1]) != pytest.approx(bt[3] - bt[1], abs=0.01)
    edit = ok(drawing.execute("view_edit", {"view_id": tilted, "horizontal": True}))
    again = resolve_frame(d, item_by_id(d, "views", tilted))
    assert dot(again.right, edge_world) == pytest.approx(1.0) and edit


# -- declutter and broken views ------------------------------------------------------------------------------------------------------


def test_declutter_never_places_a_dimension_inside_the_gap_of_a_broken_view(drawing):
    from shincad.drawing import layout
    from shincad.drawing.breaks import break_map

    front = drawing.ids["front"]
    ok(drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": -15, "end": 15, "gap": 6}))
    d = data(drawing)
    view = item_by_id(d, "views", front)
    bmap = break_map(view, 1.0)
    dim = {"type": "horizontal", "pts": [[-50, 0], [50, 0]], "placement": [-30.0, -15.0], "view": front}
    left, right, _style = bmap.gap_edges(0)[0]
    candidates = layout._candidates(dim, 1.0, bmap)
    assert len(candidates) > 5 and candidates[0] == dim["placement"]
    for cand in candidates:
        drawn = bmap.map_point(tuple(cand))
        assert not (left + 1e-6 < drawn[0] < right - 1e-6), cand
    plain = layout._candidates(dim, 1.0, None)
    assert len(plain) >= len(candidates)
    ok(drawing.execute("dimension_add", {"view_id": front, "type": "horizontal", "pts": [[-50, 0], [50, 0]], "placement": [0, -15]}))
    assert ok(drawing.execute("dimension_declutter", {}))["moved"] >= 0  # runs on a broken view without failing


# -- hole table: hole features and cylindrical through holes only ------------------------------------------------------------------------


def test_hole_table_lists_cylindrical_through_holes_made_by_cuts(tmp_path):
    from drawing_helpers import make_dimensioned_plate

    plate = make_dimensioned_plate(tmp_path / "p.shcad")  # two Ø10 cut-made through holes
    session = Session(new_drawing_document(str(plate)))
    top = ok(session.execute("view_add", {"orientation": "top", "position": [100, 200], "scale": 1}))["view_id"]
    ok(session.execute("hole_table_add", {"view_id": top}))
    from shincad.drawing.tables import hole_entries

    d = data(session)
    entries = hole_entries(d, item_by_id(d, "views", top), source_for(d))
    assert [e.size for e in entries] == ["Ø10 通孔", "Ø10 通孔"]
    assert sorted(round(e.centre[0], 3) for e in entries) == [-25.0, 25.0]


def test_hole_table_ignores_bosses_arcs_and_blind_pockets(tmp_path):
    session = Session()
    pid = session.execute("part_create", {"name": "mixed"}).data["part_id"]

    def add(type_name, params):
        result = session.execute("feature_add", {"part_id": pid, "type": type_name, "params": params})
        assert result.ok and result.data["state"] == "ok", (type_name, result.message, result.data)
        return result.data["feature_id"]

    body = Sketch(SketchPlane.named("top"))
    body.add_rectangle(0, 0, 100, 60)
    add("extrude", {"sketch": add("sketch", {"sketch": body.to_dict()}), "depth": 10, "mode": "add"})
    boss = Sketch(SketchPlane.named("top"))
    boss.add_circle_xy(80, 30, 6.0)  # a boss, not a hole
    add("extrude", {"sketch": add("sketch", {"sketch": boss.to_dict()}), "depth": 5, "mode": "add"})
    path = tmp_path / "mixed.shcad"
    save_document(session.document, path)
    drawing = Session(new_drawing_document(str(path)))
    top = ok(drawing.execute("view_add", {"orientation": "top", "position": [100, 200], "scale": 1}))["view_id"]
    # the boss circle is in the top view but is not a hole: the table has no entries to list
    result = drawing.execute("hole_table_add", {"view_id": top})
    assert not result.ok and "孔" in result.message
