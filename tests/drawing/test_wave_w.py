"""Wave W: auxiliary / aligned-section / broken-out / broken / crop views, drawing symbols (surface finish, GD&T, datum),
dimension tolerances and hole / revision / general tables (engine level, no Qt)."""

import math
import re

import ezdxf
import pytest
from drawing_helpers import make_dimensioned_plate, make_featured_plate

from shincad.core.fileio import load_document
from shincad.core.session import Session
from shincad.drawing import clip2d, geom2d
from shincad.drawing.annotate import dim_prims, dim_text, dim_text_parts, dxf_dim_text
from shincad.drawing.breaks import break_map
from shincad.drawing.fileio import load_drawing, new_drawing_document, save_drawing
from shincad.drawing.model import aux_directions, item_by_id, resolve_frame
from shincad.drawing.render import render_sheet, table_box, view_inverse, view_transform
from shincad.drawing.source import source_for
from shincad.drawing.symbols import GDT_SYMBOLS, gdt_frame_width
from shincad.drawing.tables import hole_entries
from shincad.drawing.views import compute_view


def ok(result):
    assert result.ok, result.message
    return result.data


@pytest.fixture
def plate(tmp_path):
    return make_featured_plate(tmp_path / "plate.shcad", fillet=None, chamfer=None)


@pytest.fixture
def drawing(plate):
    """A drawing of the 100 x 60 x 10 plate (four Ø6 holes): a top view and a front view, placed apart."""
    session = Session(new_drawing_document(str(plate)))
    ids = {
        "top": ok(session.execute("view_add", {"orientation": "top", "position": [120, 200], "scale": 1}))["view_id"],
        "front": ok(session.execute("view_add", {"orientation": "front", "position": [120, 120], "scale": 1}))["view_id"],
    }
    session.ids = ids
    return session


def data(session):
    return session.document.drawing_data


def geometry(session, view_id):
    drawing = data(session)
    return compute_view(drawing, item_by_id(drawing, "views", view_id), source_for(drawing))


def prims_of(session, owner_prefix="", layer=None, kind=None):
    render = render_sheet(data(session))
    return [
        p for p in render.prims
        if p.owner.startswith(owner_prefix) and (layer is None or p.layer == layer) and (kind is None or p.kind == kind)
    ]


# -- geometry helpers -----------------------------------------------------------------------------------------------------------


def test_closed_spline_and_polygon_profiles():
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert clip2d.point_in_polygon((5, 5), square) and not clip2d.point_in_polygon((15, 5), square)
    ring = clip2d.spline_polygon(square, 8)
    assert len(ring) == 32 and clip2d.point_in_polygon((5, 5), ring)
    circle = clip2d.profile_polygon({"kind": "circle", "center": [1, 2], "radius": 3})
    assert all(math.dist(p, (1, 2)) == pytest.approx(3) for p in circle)


def test_clipping_to_a_polygon_keeps_what_is_inside_and_whole_curves_unchanged():
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert clip2d.clip_curves_to_polygon([("line", (-5, 5), (15, 5))], square) == [("line", (0.0, 5.0), (10.0, 5.0))]
    inside = ("circle", (5, 5), 2)
    assert clip2d.clip_curves_to_polygon([inside], square) == [inside]
    pieces = clip2d.clip_curves_to_polygon([("circle", (10, 5), 3)], square)
    assert pieces and all(c[0] == "poly" and all(0 - 1e-9 <= x <= 10 + 1e-9 for x, _y in c[1]) for c in pieces)


def test_clipping_a_band_out_of_lines_circles_and_arcs():
    lines = clip2d.clip_curves_outside_band([("line", (0, 0), (10, 0))], 0, 3, 6)
    assert lines == [("line", (0.0, 0.0), (3.0, 0.0)), ("line", (6.0, 0.0), (10.0, 0.0))]
    assert clip2d.clip_curves_outside_band([("circle", (0, 0), 1)], 0, 5, 6) == [("circle", (0, 0), 1)]
    assert clip2d.clip_curves_outside_band([("circle", (0, 0), 1)], 0, -5, 5) == []
    arcs = clip2d.clip_curves_outside_band([("circle", (0, 0), 2)], 0, -1, 1)  # a strip through the middle: two caps remain
    assert len(arcs) == 2 and all(a[0] == "arc" and a[2] == 2 for a in arcs)
    for arc in arcs:
        mid = math.radians(arc[3] + ((arc[4] - arc[3]) % 360) / 2)
        assert abs(2 * math.cos(mid)) >= 1 - 1e-6


def test_break_map_roundtrip_and_gap():
    view = {"breaks": [{"id": "b1", "axis": "x", "from": 10.0, "to": 40.0, "gap": 6.0}]}
    bmap = break_map(view, 0.5)  # paper gap 6 mm at scale 1:2 = 12 model mm
    assert bmap.active
    a, b = bmap.map_value(0, 10.0), bmap.map_value(0, 40.0)
    assert b - a == pytest.approx(12.0)
    for v in (-20.0, 5.0, 10.0, 40.0, 41.0, 90.0):
        assert bmap.unmap_value(0, bmap.map_value(0, v)) == pytest.approx(v)
    assert bmap.map_value(0, 90.0) - bmap.map_value(0, 40.0) == pytest.approx(50.0)  # beyond the strip nothing shrinks
    assert not break_map({}, 1.0).active


# -- 輔助視圖 ----------------------------------------------------------------------------------------------------------------------


def test_auxiliary_view_looks_perpendicular_to_the_picked_edge(drawing):
    front = drawing.ids["front"]
    aux_id = ok(drawing.execute("view_auxiliary_add", {"parent_id": front, "p1": [-50, -5], "p2": [0, 45], "horizontal": True}))["view_id"]
    d = data(drawing)
    aux, parent = item_by_id(d, "views", aux_id), item_by_id(d, "views", front)
    frame, pframe = resolve_frame(d, aux), resolve_frame(d, parent)
    edge_world = pframe.direction_to_world((1 / math.sqrt(2), 1 / math.sqrt(2)))
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))  # noqa: E731
    assert abs(dot(frame.eye, edge_world)) < 1e-9  # looks perpendicular to the edge ...
    assert abs(dot(frame.eye, pframe.eye)) < 1e-9  # ... inside the parent's view plane
    assert dot(frame.right, edge_world) == pytest.approx(1.0)  # and shows the edge horizontal
    assert aux["label"] == "A" and aux["kind"] == "auxiliary"
    assert not geometry(drawing, aux_id).error


def test_auxiliary_view_is_placed_on_the_chosen_side_and_stays_aligned(drawing):
    front = drawing.ids["front"]
    px, py = item_by_id(data(drawing), "views", front)["position"]
    above = ok(drawing.execute("view_auxiliary_add", {"parent_id": front, "p1": [-50, 0], "p2": [50, 0], "position": [px, py + 70]}))["view_id"]
    below = ok(drawing.execute("view_auxiliary_add", {"parent_id": front, "p1": [-50, 0], "p2": [50, 0], "position": [px, py - 70]}))["view_id"]
    d = data(drawing)
    a, b = item_by_id(d, "views", above), item_by_id(d, "views", below)
    assert a["aux"]["flip"] is False and b["aux"]["flip"] is True
    assert a["position"][0] == pytest.approx(px) and b["position"][0] == pytest.approx(px)
    # viewed from above (third angle, or the opposite side in first angle): the edge-on plate shows its top face in true shape
    box = geometry(drawing, above).bbox()
    assert (box[2] - box[0], box[3] - box[1]) == pytest.approx((100, 60), abs=0.5)
    ok(drawing.execute("view_edit", {"view_id": above, "position": [px + 30, py + 90]}))
    assert item_by_id(data(drawing), "views", above)["position"][0] == pytest.approx(px)  # moves only along the projection direction
    ok(drawing.execute("view_edit", {"view_id": above, "flip": True}))
    assert item_by_id(data(drawing), "views", above)["position"][1] < py
    assert drawing.execute("view_auxiliary_add", {"parent_id": front, "p1": [1, 1], "p2": [1, 1]}).ok is False


def test_auxiliary_view_has_a_parent_arrow_and_title(drawing):
    ok(drawing.execute("view_auxiliary_add", {"parent_id": drawing.ids["front"], "p1": [-50, 0], "p2": [50, 0]}))
    render = render_sheet(data(drawing))
    texts = [p.text for p in render.prims if p.kind == "text"]
    assert "視圖 A" in texts and texts.count("A") >= 1
    assert any(p.owner.startswith("viewline:") and p.kind == "solid" for p in render.prims)


def test_first_and_third_angle_look_from_opposite_sides(plate):
    frames = {}
    for projection in ("first", "third"):
        session = Session(new_drawing_document(str(plate), projection=projection))
        front = ok(session.execute("view_add", {"orientation": "front", "position": [100, 100]}))["view_id"]
        aux = ok(session.execute("view_auxiliary_add", {"parent_id": front, "p1": [-50, 0], "p2": [50, 0]}))["view_id"]
        d = data(session)
        frames[projection] = resolve_frame(d, item_by_id(d, "views", aux))
        assert item_by_id(d, "views", aux)["position"][1] > 100  # placed on the +y side in both
    assert frames["first"].eye == pytest.approx(tuple(-c for c in frames["third"].eye))
    assert frames["first"].right == pytest.approx(frames["third"].right)


def test_aux_directions():
    d, p = aux_directions({"p1": [0, 0], "p2": [2, 0], "flip": False})
    assert d == (1.0, 0.0) and p == (-0.0, 1.0)
    assert aux_directions({"p1": [0, 0], "p2": [2, 0], "flip": True})[1] == (0.0, -1.0)


# -- 對齊剖面 ----------------------------------------------------------------------------------------------------------------------


def test_aligned_section_unfolds_the_second_cut_into_the_first_plane(drawing):
    top = drawing.ids["top"]
    result = ok(drawing.execute("view_aligned_section_add", {"parent_id": top, "p1": [-40, 0], "center": [0, 0], "p2": [30, 30]}))
    geo = geometry(drawing, result["view_id"])
    assert not geo.error and geo.hatch_chains
    box = geo.bbox()
    # 50 mm of the first cut (to the plate edge) plus the second cut unfolded: 30 * sqrt(2) = 42.4 mm to the plate edge
    assert box[2] - box[0] == pytest.approx(50 + 30 * math.sqrt(2), abs=0.2)
    assert box[3] - box[1] == pytest.approx(10, abs=0.01)  # the plate thickness: the axis (up) is the parent's view direction
    xs = [p[0] for chain in geo.hatch_chains for p in chain]
    assert max(xs) - min(xs) == pytest.approx(box[2] - box[0], abs=0.2)
    d = data(drawing)
    view = item_by_id(d, "views", result["view_id"])
    assert view["section"]["aligned"] is True and len(view["section"]["path"]) == 3


def test_aligned_section_shows_the_holes_the_second_plane_cuts(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")  # two Ø10 through holes at x = 25 and 75, y = 30
    session = Session(new_drawing_document(str(plate)))
    top = ok(session.execute("view_add", {"orientation": "top", "position": [100, 200], "scale": 1}))["view_id"]
    # hub at the centre (50, 30) -> view origin; first cut through the left hole, second through the right hole's neighbourhood
    straight = ok(session.execute("view_section_add", {"parent_id": top, "p1": [-45, 0], "p2": [45, 0]}))["view_id"]
    aligned = ok(session.execute("view_aligned_section_add", {"parent_id": top, "p1": [-45, 0], "center": [0, 0], "p2": [45, 0.001 + 20]}))["view_id"]
    count = lambda vid: len({round(p[0], 3) for chain in geometry(session, vid).hatch_chains for p in chain})  # noqa: E731
    assert count(straight) >= 4 and count(aligned) >= 4  # cut faces on both sides of the Ø10 holes


def test_aligned_section_rejects_collinear_or_degenerate_lines(drawing):
    top = drawing.ids["top"]
    assert drawing.execute("view_aligned_section_add", {"parent_id": top, "p1": [-40, 0], "center": [0, 0], "p2": [40, 0]}).ok is False
    assert drawing.execute("view_aligned_section_add", {"parent_id": top, "p1": [0, 0], "center": [0, 0], "p2": [40, 10]}).ok is False
    assert not [v for v in data(drawing)["views"] if v["kind"] == "section"]  # nothing half-created
    assert drawing.execute("view_aligned_section_add", {"parent_id": top, "p1": [300, 300], "center": [400, 400], "p2": [500, 450]}).ok is False


def test_aligned_section_flip_keeps_the_other_side_and_parent_marks_have_two_arrows(drawing):
    top = drawing.ids["top"]
    result = ok(drawing.execute("view_aligned_section_add", {"parent_id": top, "p1": [-40, 0], "center": [0, 0], "p2": [30, 30], "flip": True}))
    geo = geometry(drawing, result["view_id"])
    assert not geo.error and geo.hatch_chains
    arrows = [p for p in prims_of(drawing, "viewline:") if p.kind == "solid"]
    assert len(arrows) == 2
    # the arrows of the two cuts are perpendicular to their own segments, not parallel to each other
    tip_dirs = [(p.pts[0][0] - (p.pts[1][0] + p.pts[2][0]) / 2, p.pts[0][1] - (p.pts[1][1] + p.pts[2][1]) / 2) for p in arrows]
    cross = tip_dirs[0][0] * tip_dirs[1][1] - tip_dirs[0][1] * tip_dirs[1][0]
    assert abs(cross) > 0.5


# -- 局部剖視 ----------------------------------------------------------------------------------------------------------------------


def test_broken_out_section_cuts_a_region_to_a_depth_and_hatches_the_floor(drawing):
    top = drawing.ids["top"]
    plain = geometry(drawing, top)
    assert not plain.hatch_chains
    result = ok(drawing.execute("view_broken_out_add", {"view_id": top, "profile": {"kind": "circle", "center": [0, 0], "radius": 12}, "depth": 4}))
    geo = geometry(drawing, top)
    assert not geo.error and result["broken_out_id"] == "bo1"
    xs = [p[0] for chain in geo.hatch_chains for p in chain]
    ys = [p[1] for chain in geo.hatch_chains for p in chain]
    assert (min(xs), max(xs)) == pytest.approx((-12, 12), abs=0.1) and (min(ys), max(ys)) == pytest.approx((-12, 12), abs=0.1)
    # the front view of the same part is untouched, and a section that follows shows the part uncut
    assert not geometry(drawing, drawing.ids["front"]).hatch_chains
    render = render_sheet(data(drawing))
    assert any(p.layer == "HATCH" and p.owner == f"view:{top}" for p in render.prims)


def test_broken_out_depth_is_measured_from_the_front_surface_and_may_be_a_spline(drawing):
    front = drawing.ids["front"]
    # front view looks along +y: the plate is 60 deep; a 20 mm deep spline region leaves a floor 20 mm below the front face
    pts = [[-20, -4], [0, -6], [20, -4], [20, 4], [0, 6], [-20, 4]]
    ok(drawing.execute("view_broken_out_add", {"view_id": front, "profile": {"kind": "spline", "pts": pts}, "depth": 20}))
    geo = geometry(drawing, front)
    assert geo.hatch_chains and not geo.error
    # the notch walls (the sampled spline) show as many short edges the uncut view does not have
    assert len(geo.visible) > len(geometry(drawing, drawing.ids["top"]).visible) + 20
    ys = [p[1] for chain in geo.hatch_chains for p in chain]
    assert min(ys) >= -5 - 1e-6 and max(ys) <= 5 + 1e-6  # the floor is cut off by the plate thickness
    ok(drawing.execute("view_broken_out_edit", {"view_id": front, "broken_out_id": "bo1", "depth": 30}))
    assert item_by_id(data(drawing), "views", front)["broken_out"][0]["depth"] == 30
    ok(drawing.execute("view_broken_out_delete", {"view_id": front, "broken_out_id": "bo1"}))
    assert "broken_out" not in item_by_id(data(drawing), "views", front) and not geometry(drawing, front).hatch_chains


def test_broken_out_refuses_bad_input_and_leaves_the_view_alone(drawing):
    top = drawing.ids["top"]
    assert not drawing.execute("view_broken_out_add", {"view_id": top, "profile": {"kind": "circle", "center": [0, 0], "radius": 5}, "depth": 0}).ok
    assert not drawing.execute("view_broken_out_add", {"view_id": top, "profile": {"kind": "polygon", "pts": [[0, 0], [1, 1]]}, "depth": 3}).ok
    # a region that swallows the whole part to its full depth
    r = drawing.execute("view_broken_out_add", {"view_id": top, "profile": {"kind": "circle", "center": [0, 0], "radius": 500}, "depth": 50})
    assert not r.ok and "broken_out" not in item_by_id(data(drawing), "views", top)
    assert not geometry(drawing, top).error


# -- 斷裂視圖 ----------------------------------------------------------------------------------------------------------------------


def test_broken_view_removes_a_strip_and_dimensions_keep_the_true_length(drawing):
    front = drawing.ids["front"]
    ok(drawing.execute("dimension_add", {"view_id": front, "type": "horizontal", "pts": [[-50, 0], [50, 0]], "placement": [0, -15]}))
    before = view_transform(data(drawing), item_by_id(data(drawing), "views", front), geometry(drawing, front))[0]
    full = before((50, 0))[0] - before((-50, 0))[0]
    result = ok(drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": -15, "end": 15, "gap": 6}))
    d = data(drawing)
    view = item_by_id(d, "views", front)
    geo = geometry(drawing, front)
    for curve in geo.visible:  # nothing is left inside the removed strip
        pts = geom2d.curve_points(curve)
        assert not all(-15 + 1e-6 < x < 15 - 1e-6 for x, _y in pts), curve
        assert not (-15 + 1e-6 < pts[len(pts) // 2][0] < 15 - 1e-6), curve
    to_paper = view_transform(d, view, geo)[0]
    drawn = to_paper((50, 0))[0] - to_paper((-50, 0))[0]
    assert full - drawn == pytest.approx(30 - 6)  # 30 mm removed, a 6 mm gap stays
    assert dim_text(d["dimensions"][0]) == "100"  # the dimension still reads the true length
    dim = dim_prims(d["dimensions"][0], to_paper, 1.0)
    arrows = [p for p in dim if p.kind == "solid"]
    assert max(abs(p.pts[0][0] - q.pts[0][0]) for p in arrows for q in arrows) == pytest.approx(drawn)
    back = view_inverse(d, view, geo)
    for v in (-50.0, -20.0, 20.0, 50.0):
        assert back(to_paper((v, 3.0))) == pytest.approx((v, 3.0))
    assert result["break_id"] == "brk1"


def test_broken_view_draws_two_break_lines_per_gap_and_the_view_stays_centred(drawing):
    front = drawing.ids["front"]
    ok(drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": -10, "end": 10, "style": "zigzag"}))
    lines = [p for p in prims_of(drawing, f"view:{front}", layer="VISIBLE") if p.kind == "poly" and p.width == 0.35]
    assert len(lines) == 2
    box = render_sheet(data(drawing)).view_boxes[front]
    assert (box[0] + box[2]) / 2 == pytest.approx(120, abs=0.5)  # the view's position is still its centre
    ok(drawing.execute("view_break_edit", {"view_id": front, "break_id": "brk1", "style": "straight"}))
    assert all(p.kind == "line" for p in prims_of(drawing, f"view:{front}", layer="VISIBLE") if p.width == 0.35)
    ok(drawing.execute("view_break_delete", {"view_id": front, "break_id": "brk1"}))
    assert "breaks" not in item_by_id(data(drawing), "views", front)


def test_dxf_dimension_of_a_broken_view_keeps_the_true_length(drawing, tmp_path):
    front = drawing.ids["front"]
    dim = ok(drawing.execute("dimension_add", {"view_id": front, "type": "horizontal", "pts": [[-50, -5], [50, -5]], "placement": [0, -14]}))["dimension_id"]
    ok(drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": -10, "end": 10, "gap": 6}))
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": dim, "kind": "symmetric", "upper": 0.1}))
    path = tmp_path / "broken.dxf"
    ok(drawing.execute("drawing_export_dxf", {"path": str(path)}))
    (entity,) = list(ezdxf.readfile(path).modelspace().query("DIMENSION"))
    assert entity.dxf.text == "100 ±0.1"  # a literal: the entity's own points are the drawn (shortened) ones


def test_broken_view_rejects_overlaps_and_nonsense(drawing):
    front = drawing.ids["front"]
    ok(drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": -10, "end": 10}))
    assert not drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": 0, "end": 20}).ok
    assert not drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": 5, "end": 5}).ok
    assert drawing.execute("view_break_add", {"view_id": front, "axis": "y", "start": 0, "end": 2}).ok  # another axis is independent
    assert not drawing.execute("view_break_edit", {"view_id": front, "break_id": "nope", "gap": 3}).ok
    assert len(item_by_id(data(drawing), "views", front)["breaks"]) == 2


def test_broken_hatch_follows_the_strip(drawing):
    top = drawing.ids["top"]
    section = ok(drawing.execute("view_section_add", {"parent_id": top, "p1": [-45, 0], "p2": [45, 0], "position": [120, 120]}))["view_id"]
    before = [p for p in prims_of(drawing, f"view:{section}", layer="HATCH")]
    ok(drawing.execute("view_break_add", {"view_id": section, "axis": "x", "start": -10, "end": 10}))
    after = [p for p in prims_of(drawing, f"view:{section}", layer="HATCH")]
    assert before and after and len(after) <= len(before)
    box = render_sheet(data(drawing)).view_boxes[section]
    xs = [x for p in after for x, _y in p.pts]
    assert min(xs) >= box[0] - 1e-6 and max(xs) <= box[2] + 1e-6


# -- 裁剪視圖 ----------------------------------------------------------------------------------------------------------------------


def test_crop_view_keeps_only_the_profile(drawing):
    top = drawing.ids["top"]
    ok(drawing.execute("view_crop_set", {"view_id": top, "profile": {"kind": "circle", "center": [-30, -15], "radius": 8}}))
    geo = geometry(drawing, top)
    assert geo.clip == ((-30, -15), 8)
    for curve in geo.visible:
        assert all(math.dist(p, (-30, -15)) <= 8 + 1e-6 for p in geom2d.curve_points(curve))
    assert any(c[0] == "circle" for c in geo.visible) is True or any(c[0] == "poly" for c in geo.visible)
    ok(drawing.execute("view_crop_set", {"view_id": top, "profile": {"kind": "polygon", "pts": [[-35, -20], [-25, -20], [-25, -10], [-35, -10]]}}))
    geo = geometry(drawing, top)
    assert geo.clip is None and geo.crop_polygon and len(geo.crop_polygon) == 4
    for curve in geo.visible:
        assert all(-35 - 1e-6 <= p[0] <= -25 + 1e-6 and -20 - 1e-6 <= p[1] <= -10 + 1e-6 for p in geom2d.curve_points(curve))
    box = render_sheet(data(drawing)).view_boxes[top]
    assert box[2] - box[0] == pytest.approx(10, abs=0.5)
    ok(drawing.execute("view_crop_clear", {"view_id": top}))
    assert geometry(drawing, top).crop_polygon is None and not drawing.execute("view_crop_clear", {"view_id": top}).ok


def test_crop_and_hatch_of_a_cropped_section(drawing):
    top = drawing.ids["top"]
    section = ok(drawing.execute("view_section_add", {"parent_id": top, "p1": [0, -40], "p2": [0, 40], "position": [250, 200]}))["view_id"]
    ok(drawing.execute("view_crop_set", {"view_id": section, "profile": {"kind": "spline", "pts": [[-20, -5], [0, -9], [20, -5], [20, 5], [0, 9], [-20, 5]]}}))
    box = render_sheet(data(drawing)).view_boxes[section]
    for p in prims_of(drawing, f"view:{section}", layer="HATCH"):
        assert all(box[0] - 1e-6 <= x <= box[2] + 1e-6 and box[1] - 1e-6 <= y <= box[3] + 1e-6 for x, y in p.pts)


# -- 表面粗糙度、幾何公差、基準特徵符號 -------------------------------------------------------------------------------------------


def test_surface_finish_symbol_follows_its_view_and_shows_ra(drawing):
    top = drawing.ids["top"]
    aid = ok(drawing.execute("surface_finish_add", {"view_id": top, "position": [0, 30], "ra": "1.6", "machining": "required", "method": "研磨"}))["annotation_id"]
    prims = prims_of(drawing, f"anno:{aid}")
    texts = [p.text for p in prims if p.kind == "text"]
    assert texts == ["Ra 1.6", "研磨"]
    assert any(p.kind == "poly" and len(p.pts) == 3 for p in prims)  # the V
    bars = [p for p in prims if p.kind == "line"]
    assert len(bars) == 1 and bars[0].pts[0][1] == pytest.approx(bars[0].pts[1][1])  # the horizontal bar of "removal required"
    assert prims_of(drawing, f"anno:{aid}")[0].group == top
    before = min(p.pts[0][0] for p in prims)
    ok(drawing.execute("view_edit", {"view_id": top, "position": [160, 200]}))
    assert min(p.pts[0][0] for p in prims_of(drawing, f"anno:{aid}")) == pytest.approx(before + 40)
    # the apex touches the surface point: the view's (0, 30) lands at the paper point of the V's middle vertex
    vee = next(p for p in prims_of(drawing, f"anno:{aid}") if p.kind == "poly")
    to_paper = view_transform(data(drawing), item_by_id(data(drawing), "views", top), geometry(drawing, top))[0]
    assert vee.pts[1] == pytest.approx(to_paper((0, 30)))


def test_surface_finish_variants_and_rotation(drawing):
    top = drawing.ids["top"]
    any_id = ok(drawing.execute("surface_finish_add", {"view_id": top, "position": [0, 0], "machining": "any"}))["annotation_id"]
    no_id = ok(drawing.execute("surface_finish_add", {"view_id": top, "position": [10, 0], "machining": "prohibited", "ra": "3.2"}))["annotation_id"]
    assert not [p for p in prims_of(drawing, f"anno:{any_id}") if p.kind in ("line", "circle")]
    assert [p for p in prims_of(drawing, f"anno:{no_id}") if p.kind == "circle"]
    ok(drawing.execute("annotation_edit", {"annotation_id": any_id, "angle": 180, "ra": "6.3", "machining": "required"}))
    vee = next(p for p in prims_of(drawing, f"anno:{any_id}") if p.kind == "poly")
    assert vee.pts[0][0] < vee.pts[1][0]  # normal pointing left: the V opens to the left
    assert not drawing.execute("surface_finish_add", {"view_id": top, "position": [0, 0], "machining": "bogus"}).ok


def test_geometric_tolerance_frame_cells_and_leader(drawing):
    top = drawing.ids["top"]
    aid = ok(drawing.execute("gdt_add", {
        "view_id": top, "position": [-20, 40], "symbol": "position", "tolerance": "0.05", "diameter": True, "modifier": "M",
        "datums": [{"label": "A"}, {"label": "B", "modifier": "L"}, {"label": "C"}], "target": [-30, 15],
    }))["annotation_id"]
    prims = prims_of(drawing, f"anno:{aid}")
    texts = [p.text for p in prims if p.kind == "text"]
    assert texts == ["Ø0.05", "M", "A", "B", "L", "C"]  # tolerance with the diameter sign, modifier letters in circles, three datums
    frame = next(p for p in prims if p.kind == "poly" and p.closed)
    width = max(x for x, _y in frame.pts) - min(x for x, _y in frame.pts)
    record = item_by_id(data(drawing), "annotations", aid)
    assert width == pytest.approx(gdt_frame_width(record))
    dividers = [p for p in prims if p.kind == "line" and p.pts[0][0] == p.pts[1][0]]
    assert len(dividers) == 5  # symbol | tolerance | A | B | C
    assert any(p.kind == "circle" and p.r == pytest.approx(1.5) for p in prims)
    assert any(p.kind == "solid" for p in prims)  # leader arrow head
    assert frame.pts[0][1] != frame.pts[2][1] and abs(frame.pts[2][1] - frame.pts[0][1]) == pytest.approx(7)


def test_every_gdt_symbol_has_a_glyph_and_the_datum_limit_is_enforced(drawing):
    top = drawing.ids["top"]
    assert len(GDT_SYMBOLS) == 14
    for symbol in GDT_SYMBOLS:
        aid = ok(drawing.execute("gdt_add", {"view_id": top, "position": [0, 0], "symbol": symbol, "tolerance": "0.1"}))["annotation_id"]
        glyph = [p for p in prims_of(drawing, f"anno:{aid}") if p.kind != "text" and not (p.kind == "poly" and p.closed and len(p.pts) == 4 and p.pts[0][1] != p.pts[2][1] and abs(p.pts[2][1] - p.pts[0][1]) == pytest.approx(7))]
        assert len(glyph) >= 2, symbol  # frame divider(s) plus at least one stroke of the symbol
    four = [{"label": c} for c in "ABCD"]
    assert not drawing.execute("gdt_add", {"view_id": top, "position": [0, 0], "symbol": "flatness", "tolerance": "0.1", "datums": four}).ok
    assert not drawing.execute("gdt_add", {"view_id": top, "position": [0, 0], "symbol": "nonsense", "tolerance": "0.1"}).ok
    assert not drawing.execute("gdt_add", {"view_id": top, "position": [0, 0], "symbol": "flatness", "tolerance": " "}).ok


def test_datum_feature_symbol_labels_and_points_at_the_edge(drawing):
    top = drawing.ids["top"]
    first = ok(drawing.execute("datum_add", {"view_id": top, "position": [-60, 0], "target": [-50, 0]}))
    second = ok(drawing.execute("datum_add", {"view_id": top, "position": [0, 45], "target": [0, 30]}))
    assert (first["label"], second["label"]) == ("A", "B")
    prims = prims_of(drawing, f"anno:{first['annotation_id']}")
    assert [p.text for p in prims if p.kind == "text"] == ["A"]
    tri = next(p for p in prims if p.kind == "solid")
    to_paper = view_transform(data(drawing), item_by_id(data(drawing), "views", top), geometry(drawing, top))[0]
    assert tri.pts[0] == pytest.approx(to_paper((-50, 0)))  # the triangle's tip touches the feature
    ok(drawing.execute("annotation_edit", {"annotation_id": first["annotation_id"], "label": "C"}))
    assert [p.text for p in prims_of(drawing, f"anno:{first['annotation_id']}") if p.kind == "text"] == ["C"]
    ok(drawing.execute("annotation_delete", {"annotation_id": first["annotation_id"]}))
    assert not prims_of(drawing, f"anno:{first['annotation_id']}")


def test_deleting_a_view_removes_its_symbols_and_hole_tables(drawing):
    top = drawing.ids["top"]
    ok(drawing.execute("datum_add", {"view_id": top, "position": [-60, 0]}))
    ok(drawing.execute("hole_table_add", {"view_id": top}))
    ok(drawing.execute("view_delete", {"view_id": top}))
    d = data(drawing)
    assert not d["annotations"] and not d["tables"]


# -- 尺寸公差 -----------------------------------------------------------------------------------------------------------------------


def _dim(session, kind="horizontal", **extra):
    top = session.ids["top"]
    pts = [[-50, -35], [50, -35]] if kind == "horizontal" else [[-30, -15]]
    params = {"view_id": top, "type": kind, "pts": pts, "placement": [0, -45], **extra}
    return ok(session.execute("dimension_add", params))["dimension_id"]


def test_symmetric_and_fit_tolerances_extend_the_dimension_text(drawing):
    dim_id = _dim(drawing)
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "symmetric", "upper": 0.1}))
    dim = item_by_id(data(drawing), "dimensions", dim_id)
    assert dim_text(dim) == "100 ±0.1"
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "fit", "fit": "H7/g6"}))
    assert dim_text(dim) == "100 H7/g6"
    circle = _dim(drawing, "diameter", radius=3)
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": circle, "kind": "fit", "fit": "H7"}))
    assert dim_text(item_by_id(data(drawing), "dimensions", circle)) == "Ø6 H7"
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "none"}))
    assert "tol" not in dim and dim_text(dim) == "100"


def test_bilateral_and_limit_tolerances_are_stacked(drawing):
    dim_id = _dim(drawing)
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "bilateral", "upper": 0.1, "lower": -0.05}))
    dim = item_by_id(data(drawing), "dimensions", dim_id)
    assert dim_text_parts(dim) == ("100", ("+0.1", "-0.05"), False)
    texts = {p.text: p for p in prims_of(drawing, f"dim:{dim_id}", kind="text")}
    assert set(texts) == {"100", "+0.1", "-0.05"}
    assert texts["+0.1"].pts[0][1] > texts["-0.05"].pts[0][1] and texts["+0.1"].pts[0][0] > texts["100"].pts[0][0]
    assert texts["+0.1"].height < texts["100"].height
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "limit", "upper": 0.1, "lower": -0.2}))
    assert dim_text_parts(dim) == ("", ("100.1", "99.8"), True)
    assert {p.text for p in prims_of(drawing, f"dim:{dim_id}", kind="text")} == {"", "100.1", "99.8"}
    assert dim_text(dim) == "100.1 / 99.8"
    assert not drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "bilateral", "upper": 0.1}).ok
    assert not drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "bilateral", "upper": -0.1, "lower": 0.1}).ok
    assert not drawing.execute("dimension_tolerance_set", {"dimension_id": dim_id, "kind": "fit"}).ok
    d = data(drawing)
    angle = ok(drawing.execute("dimension_add", {"view_id": drawing.ids["top"], "type": "angle", "pts": [[0, 0], [10, 0], [0, 10]], "placement": [5, 5]}))["dimension_id"]
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": angle, "kind": "limit", "upper": 0.5, "lower": -0.5}))
    assert dim_text_parts(item_by_id(d, "dimensions", angle))[1] == ("90.5°", "89.5°")


def test_tolerances_are_written_into_the_dxf_dimension(drawing, tmp_path):
    sym = _dim(drawing)
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": sym, "kind": "symmetric", "upper": 0.1}))
    bil = ok(drawing.execute("dimension_add", {"view_id": drawing.ids["top"], "type": "vertical", "pts": [[-50, -30], [-50, 30]], "placement": [-60, 0]}))["dimension_id"]
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": bil, "kind": "bilateral", "upper": 0.1, "lower": -0.05}))
    fit = _dim(drawing, "diameter", radius=3)
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": fit, "kind": "fit", "fit": "H7/g6"}))
    path = tmp_path / "tol.dxf"
    ok(drawing.execute("drawing_export_dxf", {"path": str(path)}))
    dims = list(ezdxf.readfile(path).modelspace().query("DIMENSION"))
    texts = sorted(d.dxf.text for d in dims)
    assert "<> ±0.1" in texts and "<> H7/g6" in texts
    assert any("\\S+0.1^-0.05;" in t for t in texts)
    assert dxf_dim_text(item_by_id(data(drawing), "dimensions", bil)).endswith("}")


# -- 孔表、修訂表、一般表格 ------------------------------------------------------------------------------------------------------


def test_hole_table_lists_tags_positions_and_sizes(drawing):
    top = drawing.ids["top"]
    table_id = ok(drawing.execute("hole_table_add", {"view_id": top, "origin": [-50, -30]}))["table_id"]
    d = data(drawing)
    entries = hole_entries(d, item_by_id(d, "views", top), source_for(d))
    assert [e.tag for e in entries] == ["A1", "A2", "A3", "A4"] and {e.size for e in entries} == {"Ø6 通孔"}
    render = render_sheet(d)
    cells = [p.text for p in render.prims if p.kind == "text" and p.owner == f"table:{table_id}"]
    assert cells[:4] == ["標籤", "X 位置", "Y 位置", "尺寸"]
    rows = [cells[i:i + 4] for i in range(4, 20, 4)]
    assert sorted((r[1], r[2]) for r in rows) == [("20", "15"), ("20", "45"), ("80", "15"), ("80", "45")]
    tags = [p for p in render.prims if p.kind == "text" and p.group == top and p.text in {"A1", "A2", "A3", "A4"}]
    assert len(tags) == 4  # the tags are drawn next to the holes in the view
    ok(drawing.execute("hole_table_edit", {"table_id": table_id, "origin": [0, 0]}))
    rows = [[p.text for p in render_sheet(data(drawing)).prims if p.kind == "text" and p.owner == f"table:{table_id}"][i:i + 4] for i in range(4, 20, 4)]
    assert sorted(r[1] for r in rows) == ["-30", "-30", "30", "30"]
    x0, y0, x1, y1 = table_box(data(drawing), data(drawing)["tables"][0], source_for(data(drawing)))
    assert y1 - y0 == pytest.approx(7 * 5) and x1 - x0 == pytest.approx(122)


def test_hole_table_groups_sizes_and_falls_back_to_circles(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")  # holes made by a cut, not a hole feature
    session = Session(new_drawing_document(str(plate)))
    top = ok(session.execute("view_add", {"orientation": "top", "position": [100, 150]}))["view_id"]
    ok(session.execute("hole_table_add", {"view_id": top}))
    d = data(session)
    entries = hole_entries(d, item_by_id(d, "views", top), source_for(d))
    assert [e.tag for e in entries] == ["A1", "A2"] and entries[0].size == "Ø10 通孔"
    front = ok(session.execute("view_add", {"orientation": "front", "position": [100, 60]}))["view_id"]
    assert not session.execute("hole_table_add", {"view_id": front}).ok  # no round holes seen from the front


def test_revision_table_rows_and_anchor(drawing):
    table_id = ok(drawing.execute("revision_table_add", {}))["table_id"]
    first = ok(drawing.execute("revision_row_add", {"table_id": table_id, "description": "初版發行", "approved": "王"}))
    second = ok(drawing.execute("revision_row_add", {"table_id": table_id, "description": "孔徑改 Ø8", "date": "2026-12-01"}))
    assert (first["rev"], second["rev"]) == ("A", "B")
    d = data(drawing)
    table = d["tables"][0]
    assert table["rows"][1] == ["B", "孔徑改 Ø8", "2026-12-01", ""] and table["rows"][0][1] == "初版發行"
    x0, y0, x1, y1 = table_box(d, table, source_for(d))
    assert (x1, y1) == tuple(table["pos"]) and y1 - y0 == pytest.approx(7 * 3)  # top-right anchored, header + two rows
    ok(drawing.execute("revision_row_add", {"table_id": table_id, "rev": "7", "description": "x"}))
    assert ok(drawing.execute("revision_row_add", {"table_id": table_id}))["rev"] == "8"
    assert not drawing.execute("table_column_add", {"table_id": table_id}).ok  # the revision columns are fixed


def test_general_table_cells_rows_and_columns(drawing):
    table_id = ok(drawing.execute("general_table_add", {"rows": 2, "columns": 3, "headers": ["項目", "規格", "備註"], "column_widths": [20, 30, 40]}))["table_id"]
    ok(drawing.execute("table_cell_set", {"table_id": table_id, "row": 1, "column": 1, "text": "M6x20"}))
    ok(drawing.execute("table_cell_set", {"table_id": table_id, "row": 0, "column": 2, "text": "說明"}))
    ok(drawing.execute("table_row_add", {"table_id": table_id, "cells": ["螺絲", "M6"]}))
    ok(drawing.execute("table_column_add", {"table_id": table_id, "index": 0, "header": "No.", "width": 10}))
    d = data(drawing)
    table = d["tables"][0]
    assert table["columns"][0] == ["No.", 10.0] and [c[0] for c in table["columns"]] == ["No.", "項目", "規格", "說明"]
    assert table["rows"] == [["", "", "M6x20", ""], ["", "", "", ""], ["", "螺絲", "M6", ""]]
    texts = [p.text for p in render_sheet(d).prims if p.kind == "text" and p.owner == f"table:{table_id}"]
    assert "M6x20" in texts and "No." in texts and "螺絲" in texts
    ok(drawing.execute("table_row_delete", {"table_id": table_id, "row": 2}))
    ok(drawing.execute("table_column_delete", {"table_id": table_id, "column": 0}))
    table = data(drawing)["tables"][0]  # (a refused command rolls the document back: fetch the table again afterwards)
    assert table["rows"] == [["", "M6x20", ""], ["螺絲", "M6", ""]]
    for bad in (
        {"row": 9, "column": 0, "text": "x"}, {"row": 1, "column": 9, "text": "x"},
    ):
        assert not drawing.execute("table_cell_set", {"table_id": table_id, **bad}).ok
    assert not drawing.execute("table_row_delete", {"table_id": table_id, "row": 0}).ok
    bom_free = ok(drawing.execute("hole_table_add", {"view_id": drawing.ids["top"]}))["table_id"]
    assert not drawing.execute("table_cell_set", {"table_id": bom_free, "row": 1, "column": 0, "text": "x"}).ok  # derived tables are read-only
    ok(drawing.execute("table_edit", {"table_id": table_id, "position": [50, 250]}))
    assert data(drawing)["tables"][0]["pos"] == [50, 250]
    assert not drawing.execute("general_table_add", {"rows": 0, "columns": 2}).ok


# -- commands, undo, files, DXF --------------------------------------------------------------------------------------------------


NEW_COMMANDS = {
    "view_auxiliary_add", "view_aligned_section_add", "view_broken_out_add", "view_broken_out_edit", "view_broken_out_delete",
    "view_break_add", "view_break_edit", "view_break_delete", "view_crop_set", "view_crop_clear", "surface_finish_add", "gdt_add",
    "datum_add", "annotation_edit", "annotation_delete", "dimension_tolerance_set", "hole_table_add", "hole_table_edit",
    "revision_table_add", "revision_row_add", "general_table_add", "table_cell_set", "table_row_add", "table_row_delete",
    "table_column_add", "table_column_delete",
}


def test_new_commands_are_drawing_only_documented_and_hidden_from_the_assistant():
    from shincad.core.commands import default_registry
    from shincad.llm.assistant_tools import build_toolset

    specs = {s.name: s for s in default_registry().specs() if s.drawing_only}
    assert NEW_COMMANDS <= set(specs)
    for name in NEW_COMMANDS:
        spec = specs[name]
        schema = spec.get_schema()
        assert any("一" <= ch <= "鿿" for ch in spec.description) and schema["type"] == "object" and schema["additionalProperties"] is False
        for key, prop in schema["properties"].items():
            assert prop.get("description") or prop.get("type") or prop.get("enum"), (name, key)
        assert all(r in schema["properties"] for r in schema.get("required", []))
    for include in (False, True):
        names = {t["name"] if "name" in t else t["function"]["name"] for t in build_toolset(include_assembly=include).tools}
        assert not (names & NEW_COMMANDS)
    drawing_tools = build_toolset(include_assembly=False, include_drawing=True).tools
    names = {t["name"] if "name" in t else t["function"]["name"] for t in drawing_tools}
    assert NEW_COMMANDS <= names


def test_everything_survives_undo_save_and_load(drawing, tmp_path):
    top, front = drawing.ids["top"], drawing.ids["front"]
    ok(drawing.execute("view_auxiliary_add", {"parent_id": front, "p1": [-50, 0], "p2": [50, 0]}))
    ok(drawing.execute("view_aligned_section_add", {"parent_id": top, "p1": [-40, 0], "center": [0, 0], "p2": [30, 30]}))
    ok(drawing.execute("view_broken_out_add", {"view_id": top, "profile": {"kind": "circle", "center": [0, 0], "radius": 8}, "depth": 3}))
    ok(drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": -10, "end": 10}))
    ok(drawing.execute("view_crop_set", {"view_id": front, "profile": {"kind": "polygon", "pts": [[-60, -10], [60, -10], [60, 10]]}}))
    ok(drawing.execute("surface_finish_add", {"view_id": top, "position": [0, 30], "ra": "0.8"}))
    ok(drawing.execute("gdt_add", {"view_id": top, "position": [0, 40], "symbol": "flatness", "tolerance": "0.02"}))
    ok(drawing.execute("datum_add", {"view_id": top, "position": [-60, 0], "target": [-50, 0]}))
    dim = ok(drawing.execute("dimension_add", {"view_id": top, "type": "horizontal", "pts": [[-50, 0], [50, 0]], "placement": [0, -40]}))["dimension_id"]
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": dim, "kind": "symmetric", "upper": 0.2}))
    ok(drawing.execute("hole_table_add", {"view_id": top}))
    ok(drawing.execute("revision_table_add", {}))
    ok(drawing.execute("revision_row_add", {"table_id": data(drawing)["tables"][-1]["id"], "description": "A"}))
    expected = render_sheet(data(drawing))
    path = tmp_path / "w.shdrw"
    save_drawing(drawing.document, path)
    loaded = load_drawing(path)
    again = render_sheet(loaded.drawing_data)
    assert len(again.prims) == len(expected.prims) and again.problems == []
    assert loaded.drawing_data["annotations"] == data(drawing)["annotations"]
    # ids made after loading never collide with the loaded annotations
    reloaded = Session(loaded)
    new_id = ok(reloaded.execute("datum_add", {"view_id": top, "position": [0, 0]}))["annotation_id"]
    assert new_id not in {a["id"] for a in data(drawing)["annotations"]}
    assert drawing.undo() and len(data(drawing)["tables"][-1]["rows"]) == 0
    while drawing.undo():
        pass
    d = data(drawing)
    assert not d["annotations"] and not d["tables"] and not d["views"]
    while drawing.redo():
        pass
    assert len(render_sheet(data(drawing)).prims) == len(expected.prims)


def test_the_whole_sheet_exports_to_dxf_and_reads_back(drawing, tmp_path):
    top, front = drawing.ids["top"], drawing.ids["front"]
    ok(drawing.execute("view_break_add", {"view_id": front, "axis": "x", "start": -10, "end": 10}))
    ok(drawing.execute("view_broken_out_add", {"view_id": top, "profile": {"kind": "circle", "center": [0, 0], "radius": 8}, "depth": 3}))
    ok(drawing.execute("surface_finish_add", {"view_id": top, "position": [0, 30], "ra": "1.6"}))
    ok(drawing.execute("gdt_add", {"view_id": top, "position": [0, 40], "symbol": "perpendicularity", "tolerance": "0.05", "datums": [{"label": "A"}]}))
    ok(drawing.execute("datum_add", {"view_id": top, "position": [-60, 0], "target": [-50, 0]}))
    ok(drawing.execute("hole_table_add", {"view_id": top}))
    ok(drawing.execute("revision_table_add", {}))
    ok(drawing.execute("revision_row_add", {"table_id": data(drawing)["tables"][-1]["id"], "description": "初版"}))
    path = tmp_path / "w.dxf"
    result = ok(drawing.execute("drawing_export_dxf", {"path": str(path)}))
    doc = ezdxf.readfile(path)
    texts = {re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), e.dxf.text) for e in doc.modelspace().query("TEXT")}
    assert {"Ra 1.6", "0.05", "A", "A1", "A4", "初版"} <= texts, texts
    assert result["entities"]["DIMENSIONS"] > 10 and result["entities"]["HATCH"] > 0 and result["entities"]["TABLE"] > 0
    assert len(list(doc.modelspace().query("SOLID"))) >= 1  # the datum triangle (dimension arrows live in the DIMENSION blocks)


def test_old_drawings_without_the_new_fields_still_render(plate):
    session = Session(new_drawing_document(str(plate)))
    ok(session.execute("view_standard_add", {}))
    for key in ("annotations",):
        data(session).pop(key, None)
    assert render_sheet(data(session)).problems == []
    aid = ok(session.execute("datum_add", {"view_id": data(session)["views"][0]["id"], "position": [0, 0]}))["annotation_id"]
    assert aid.startswith("anno")
