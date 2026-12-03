"""Sheet renderer: the drawing document -> primitives in paper millimetres (frame, title block, views, annotations)."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from shincad.drawing import clip2d, geom2d
from shincad.drawing import prims as P
from shincad.drawing.annotate import balloon_prims, dim_base_text, dim_entity, dim_prims, mark_prims
from shincad.drawing import annotate as annotate_style
from shincad.drawing.breaks import break_line_prims, break_map
from shincad.drawing.model import (
    TITLE_FIELDS,
    TITLE_LABELS,
    aux_directions,
    format_scale,
    get_drawing,
    item_by_id,
    section_arrow,
    section_path,
    sheet_dimensions,
    view_scale,
)
from shincad.drawing.prims import Prim, SheetRender, Vec2
from shincad.drawing.resolve import resolve_dimension, resolve_mark
from shincad.drawing.source import ModelSource, source_for
from shincad.drawing.symbols import anno_prims
from shincad.drawing.tables import hole_overlay_prims, hole_table_data
from shincad.drawing.views import ViewGeometry, compute_view

__all__ = [
    "MARGIN_LEFT", "MARGIN_OTHER", "TITLE_HEIGHT", "TITLE_WIDTH", "border_rect", "hatch_style", "render_sheet", "table_box",
    "title_block_box", "view_inverse", "view_transform",
]

MARGIN_LEFT = 20.0
MARGIN_OTHER = 10.0
TITLE_WIDTH = 180.0
TITLE_HEIGHT = 36.0
HATCH_SPACING = 3.0
ROW_HEIGHT = 7.0


def border_rect(sheet: dict[str, Any]) -> tuple[float, float, float, float]:
    w, h = sheet_dimensions(sheet)
    return (MARGIN_LEFT, MARGIN_OTHER, w - MARGIN_OTHER, h - MARGIN_OTHER)


def title_block_box(sheet: dict[str, Any]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = border_rect(sheet)
    return (x1 - TITLE_WIDTH, y0, x1, y0 + TITLE_HEIGHT)


def view_transform(drawing: dict[str, Any], view: dict[str, Any], geometry: ViewGeometry | None = None):  # type: ignore[no-untyped-def]
    """``to_paper(p)`` for the view's model coordinates, and the scale."""
    scale = view_scale(drawing, view)
    px, py = view.get("position", [0.0, 0.0])
    ox, oy = geometry.offset if geometry is not None else (0.0, 0.0)
    bmap = break_map(view, scale)
    if bmap.active:  # a broken view draws the points beyond a removed strip closer to the others

        def to_paper_broken(p: Vec2) -> Vec2:
            m = bmap.map_point(p)
            return (px + (m[0] - ox) * scale, py + (m[1] - oy) * scale)

        return to_paper_broken, scale

    def to_paper(p: Vec2) -> Vec2:
        return (px + (p[0] - ox) * scale, py + (p[1] - oy) * scale)

    return to_paper, scale


def view_inverse(drawing: dict[str, Any], view: dict[str, Any], geometry: ViewGeometry | None = None):  # type: ignore[no-untyped-def]
    """``to_local(p)``: the sheet point to the view's model coordinates (the inverse of ``view_transform``)."""
    scale = view_scale(drawing, view)
    px, py = view.get("position", [0.0, 0.0])
    ox, oy = geometry.offset if geometry is not None else (0.0, 0.0)
    bmap = break_map(view, scale)

    def to_local(p: Vec2) -> Vec2:
        drawn = (ox + (p[0] - px) / scale, oy + (p[1] - py) / scale)
        return bmap.unmap_point(drawn) if bmap.active else drawn

    return to_local


def _curve_prims(curves, to_paper, scale: float, layer: str, style: str, width: float, owner: str):  # type: ignore[no-untyped-def]
    out: list[Prim] = []
    for c in curves:
        kind = c[0]
        if kind == "line":
            out.append(P.line(layer, to_paper(c[1]), to_paper(c[2]), style=style, width=width, owner=owner))
        elif kind == "poly":
            out.append(P.poly(layer, [to_paper(p) for p in c[1]], style=style, width=width, owner=owner))
        elif kind == "circle":
            out.append(P.circle(layer, to_paper(c[1]), c[2] * scale, style=style, width=width, owner=owner))
        else:
            out.append(P.arc(layer, to_paper(c[1]), c[2] * scale, c[3], c[4], style=style, width=width, owner=owner))
    return out


def hatch_style(view: dict[str, Any]) -> tuple[float, float]:
    """``(angle in degrees, spacing in paper mm)`` of the section lines of a view (default 45 degrees, 3 mm)."""
    hatch = view.get("hatch") or {}
    angle = hatch.get("angle", 45.0)
    spacing = hatch.get("spacing", HATCH_SPACING)
    return (float(angle) if isinstance(angle, (int, float)) else 45.0, float(spacing) if isinstance(spacing, (int, float)) and spacing > 0 else HATCH_SPACING)


def _curve_anchor(curve) -> Vec2:  # type: ignore[no-untyped-def]
    """A point that tells on which side of a broken strip the (already clipped) curve lies."""
    kind = curve[0]
    if kind == "line":
        return ((curve[1][0] + curve[2][0]) / 2, (curve[1][1] + curve[2][1]) / 2)
    if kind == "poly":
        return curve[1][len(curve[1]) // 2]
    if kind == "circle":
        return curve[1]
    sweep = (curve[4] - curve[3]) % 360.0 or 360.0
    mid = math.radians(curve[3] + sweep / 2)
    return (curve[1][0] + curve[2] * math.cos(mid), curve[1][1] + curve[2] * math.sin(mid))


def _drawn_curves(curves, bmap):  # type: ignore[no-untyped-def]
    """The curves moved to where a broken view draws them (each piece lies wholly on one side of every strip)."""
    if not bmap.active:
        return curves
    out = []
    for curve in curves:
        dx, dy = bmap.shift_of(_curve_anchor(curve))
        out.append(geom2d.transform_curve(curve, 1.0, dx, dy))
    return out


def _hatch_prims(geometry: ViewGeometry, to_paper, scale: float, owner: str, view: dict[str, Any], bmap=None) -> list[Prim]:  # type: ignore[no-untyped-def]
    """Hatch lines of the cut faces. ``to_paper`` is the *linear* mapping; a broken view's strips are removed afterwards."""
    if not geometry.hatch_chains:
        return []
    chains = [[to_paper(p) for p in chain] for chain in geometry.hatch_chains]
    out: list[Prim] = []
    angle, spacing = hatch_style(view)
    crop = [to_paper(p) for p in geometry.crop_polygon] if geometry.crop_polygon else None
    bands = []
    if bmap is not None and bmap.active:
        for axis in (0, 1):
            for band in bmap.bands[axis]:
                lo = to_paper((band.lo, band.lo))[axis]
                hi = to_paper((band.hi, band.hi))[axis]
                bands.append((axis, lo, hi))
        ox_paper = to_paper((0.0, 0.0))

    def shift_of(q: Vec2) -> Vec2:
        model = ((q[0] - ox_paper[0]) / scale, (q[1] - ox_paper[1]) / scale)
        dx, dy = bmap.shift_of(model)
        return (dx * scale, dy * scale)

    for a, b in geom2d.hatch_lines(chains, spacing, angle):
        pieces = [(a, b)]
        if geometry.clip is not None:
            centre = to_paper(geometry.clip[0])
            piece = geom2d._clip_segment_to_circle(a, b, centre, geometry.clip[1] * scale)
            pieces = [piece] if piece is not None else []
        if crop is not None:
            pieces = [q for p in pieces for q in clip2d.clip_segment_to_polygon(p[0], p[1], crop)]
        for axis, lo, hi in bands:
            pieces = [q for p in pieces for q in clip2d.clip_segment_outside_band(p[0], p[1], axis, lo, hi)]
        for p, q in pieces:
            if bands:
                dx, dy = shift_of(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))
                p, q = (p[0] + dx, p[1] + dy), (q[0] + dx, q[1] + dy)
            out.append(P.line("HATCH", p, q, width=0.18, owner=owner))
    return out


def tangent_mode(view: dict[str, Any]) -> str:
    """How tangent edges show: ``visible`` / ``dashed`` / ``removed`` (``tangent_style``; older drawings only have the ``tangent`` flag)."""
    style = view.get("tangent_style")
    if style in ("visible", "dashed", "removed"):
        return style
    return "visible" if view.get("tangent") else "removed"


def _view_prims(
    drawing: dict[str, Any], view: dict[str, Any], geometry: ViewGeometry, fills: "list[tuple[str, list]] | None" = None
) -> tuple[list[Prim], tuple[float, float, float, float] | None]:
    _to_paper_mapped, scale = view_transform(drawing, view, geometry)
    bmap = break_map(view, scale)
    px, py = view.get("position", [0.0, 0.0])
    ox, oy = geometry.offset

    def to_paper(p: Vec2) -> Vec2:  # linear: curves are moved to their drawn place first (see _drawn_curves)
        return (px + (p[0] - ox) * scale, py + (p[1] - oy) * scale)

    owner = f"view:{view['id']}"
    display = view.get("display", "hidden_removed")
    tangent_style = tangent_mode(view)
    tangent = tangent_style != "removed"
    drawn = lambda curves: _drawn_curves(curves, bmap)  # noqa: E731
    out: list[Prim] = []
    for color, triangles in fills or ():  # 帶邊線塗彩: the fills lie under every line
        out.append(Prim("HATCH", "fill", tuple(to_paper(q) for tri in triangles for q in tri), text=color, owner=owner))
    out += _curve_prims(drawn(geometry.visible), to_paper, scale, "VISIBLE", "continuous", 0.5, owner)
    if tangent:
        out += _curve_prims(drawn(geometry.tangent_visible), to_paper, scale, "VISIBLE", "dashed" if tangent_style == "dashed" else "continuous", 0.25, owner)
    if display == "hidden_dashed":
        out += _curve_prims(drawn(geometry.hidden), to_paper, scale, "HIDDEN", "dashed", 0.25, owner)
        if tangent:
            out += _curve_prims(drawn(geometry.tangent_hidden), to_paper, scale, "HIDDEN", "dashed", 0.25, owner)
    elif display == "wireframe":
        out += _curve_prims(drawn(geometry.hidden), to_paper, scale, "VISIBLE", "continuous", 0.35, owner)
    if view.get("threads", True):  # 螺紋顯示: the cosmetic threads can be turned off per view
        out += _curve_prims(drawn(geometry.threads), to_paper, scale, "VISIBLE", "continuous", 0.25, owner)  # ISO 6410 thin lines
        if display == "hidden_dashed":
            out += _curve_prims(drawn(geometry.threads_hidden), to_paper, scale, "HIDDEN", "dashed", 0.25, owner)
    out += _hatch_prims(geometry, to_paper, scale, owner, view, bmap)
    for a, b in geometry.bend_lines:
        out.append(P.line("CENTER", to_paper(a), to_paper(b), style="center", width=0.25, owner=owner))
    for (lx, ly), label, angle in geometry.labels:
        a = math.radians(angle)
        px_, py_ = to_paper((lx, ly))
        out.append(P.text("TEXT", (px_ - math.sin(a) * 2.5, py_ + math.cos(a) * 2.5), label, height=3.5, rotation=angle, anchor="bc", owner=owner))
    box = geom2d.bbox_of(drawn(geometry.curves(hidden=display != "hidden_removed", tangent=tangent)))
    paper_box = None
    if box is not None:
        a, b = to_paper((box[0], box[1])), to_paper((box[2], box[3]))
        paper_box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        if bmap.active:
            extent = geometry.bbox(hidden=True) or box
            out += break_line_prims(view, bmap, to_paper, scale, extent, owner)
    if geometry.clip is not None:
        centre = to_paper(geometry.clip[0])
        r = geometry.clip[1] * scale
        out.append(P.circle("VISIBLE", centre, r, width=0.25, owner=owner))
        paper_box = (centre[0] - r, centre[1] - r, centre[0] + r, centre[1] + r)
    if geometry.crop_polygon:
        outline = [to_paper(p) for p in geometry.crop_polygon]
        out.append(P.poly("VISIBLE", outline, closed=True, width=0.25, owner=owner))
        xs, ys = [p[0] for p in outline], [p[1] for p in outline]
        paper_box = (min(xs), min(ys), max(xs), max(ys))
    kind = view.get("kind")
    if paper_box is not None and kind == "flat":
        cx = (paper_box[0] + paper_box[2]) / 2
        out.append(P.text("TEXT", (cx, paper_box[1] - 4.0), "平板型式", height=5.0, anchor="tc", owner=owner))
        out.append(P.text("TEXT", (cx, paper_box[1] - 11.0), f"比例 {format_scale(scale)}", height=3.5, anchor="tc", owner=owner))
    if paper_box is not None and kind in ("section", "detail", "auxiliary"):
        letter = view.get("label", "")
        cx = (paper_box[0] + paper_box[2]) / 2
        title = {"section": f"剖面 {letter}-{letter}", "detail": f"詳細 {letter}", "auxiliary": f"視圖 {letter}"}[kind]
        out.append(P.text("TEXT", (cx, paper_box[1] - 4.0), title, height=5.0, anchor="tc", owner=owner))
        if kind == "detail" or abs(scale - _sheet_scale(drawing, view)) > 1e-9:
            out.append(P.text("TEXT", (cx, paper_box[1] - 11.0), f"比例 {format_scale(scale)}", height=3.5, anchor="tc", owner=owner))
    return out, paper_box


def _sheet_scale(drawing: dict[str, Any], view: dict[str, Any]) -> float:
    for sheet in drawing.get("sheets", []):
        if sheet["id"] == view.get("sheet"):
            return float(sheet.get("scale", 1.0))
    return 1.0


def _parent_marks(drawing: dict[str, Any], child: dict[str, Any], parent: dict[str, Any], parent_geom: ViewGeometry) -> list[Prim]:
    """The section line (with arrows and letters) or the detail circle a child view draws on its parent."""
    to_paper, scale = view_transform(drawing, parent, parent_geom)
    owner = f"viewline:{child['id']}"
    letter = child.get("label", "")
    out: list[Prim] = []
    if child["kind"] == "section":
        section = child["section"]
        path = [to_paper(p) for p in section_path(section)]
        a = section_arrow(section)
        for k, (p, q) in enumerate(zip(path, path[1:])):
            d = (q[0] - p[0], q[1] - p[1])
            length = math.hypot(*d) or 1.0
            u = (d[0] / length, d[1] / length)
            seg = min(6.0, length / 3)
            out.append(P.line("CENTER", (p[0] + u[0] * seg, p[1] + u[1] * seg), (q[0] - u[0] * seg, q[1] - u[1] * seg), style="center", owner=owner))
            # thick ends where the line starts, ends or changes direction
            out.append(P.line("CENTER", p, (p[0] + u[0] * seg, p[1] + u[1] * seg), width=0.7, owner=owner))
            out.append(P.line("CENTER", q, (q[0] - u[0] * seg, q[1] - u[1] * seg), width=0.7, owner=owner))
        arrows = [a, a]
        if section.get("aligned") and len(path) >= 2:  # the second cut has its own arrow, perpendicular to it
            (x1, y1), (x2, y2) = path[-2], path[-1]
            n = math.hypot(x2 - x1, y2 - y1) or 1.0
            left = (-(y2 - y1) / n, (x2 - x1) / n)
            arrows[1] = (-left[0], -left[1]) if section.get("flip") else left
        for end, arrow in zip((path[0], path[-1]), arrows):
            tip = (end[0] + arrow[0] * 8.0, end[1] + arrow[1] * 8.0)
            out.append(P.line("CENTER", end, tip, width=0.5, owner=owner))
            out.append(P.arrow_head(tip, arrow, 3.0, 0.9, layer="CENTER", owner=owner))
            out.append(P.text("TEXT", (tip[0] + arrow[0] * 4.0, tip[1] + arrow[1] * 4.0), letter, height=5.0, anchor="mc", owner=owner))
    elif child["kind"] == "auxiliary":
        aux = child["aux"]
        d, p = aux_directions(aux)
        (x1, y1), (x2, y2) = (to_paper(tuple(aux["p1"])), to_paper(tuple(aux["p2"])))  # type: ignore[arg-type]
        mid = ((x1 + x2) / 2, (y1 + y2) / 2)
        look = p if drawing.get("projection", "first") == "third" else (-p[0], -p[1])  # towards the viewer: the arrow comes from there
        tail = (mid[0] + look[0] * 16.0, mid[1] + look[1] * 16.0)
        head = (mid[0] + look[0] * 3.0, mid[1] + look[1] * 3.0)
        out.append(P.line("CENTER", tail, head, width=0.5, owner=owner))
        out.append(P.arrow_head(head, (-look[0], -look[1]), 3.0, 0.9, layer="CENTER", owner=owner))
        out.append(P.text("TEXT", (tail[0] + look[0] * 4.0, tail[1] + look[1] * 4.0), letter, height=5.0, anchor="mc", owner=owner))
    else:
        detail = child["detail"]
        c = to_paper(tuple(detail["center"]))  # type: ignore[arg-type]
        r = float(detail["radius"]) * scale
        out.append(P.circle("VISIBLE", c, r, width=0.25, owner=owner))
        k = math.sqrt(0.5)
        out.append(P.text("TEXT", (c[0] + (r + 4.0) * k, c[1] + (r + 4.0) * k), letter, height=5.0, anchor="mc", owner=owner))
    return out


# -- border and title block ---------------------------------------------------------------------------------------


def _rect(layer: str, x0: float, y0: float, x1: float, y1: float, width: float, owner: str = "") -> Prim:
    return P.poly(layer, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], closed=True, width=width, owner=owner)


def _projection_symbol(x: float, y: float, first_angle: bool) -> list[Prim]:
    """ISO 5456-2 projection symbol (a truncated cone and its end view); (x, y) is the middle left of the symbol."""
    cone = [P.poly("BORDER", [(0, -4), (0, 4), (10, 2), (10, -2)], closed=True, width=0.35)]
    cone = [replace(p, pts=tuple((x + px, y + py) for px, py in p.pts)) for p in cone]
    cone.append(P.line("CENTER", (x - 2, y), (x + 12, y), style="center", width=0.18))
    rings = [P.circle("BORDER", (0, 0), 4, width=0.35), P.circle("BORDER", (0, 0), 2, width=0.35)]
    gap = 7.0
    if first_angle:
        cx = x + 10 + gap + 4
        cone_prims = cone
    else:
        cx = x + 4
        shift = 8 + gap
        cone_prims = [replace(p, pts=tuple((px + shift, py) for px, py in p.pts)) for p in cone]
    ring_prims = [replace(p, pts=((cx, y),)) for p in rings]
    ring_prims.append(P.line("CENTER", (cx - 6, y), (cx + 6, y), style="center", width=0.18))
    ring_prims.append(P.line("CENTER", (cx, y - 6), (cx, y + 6), style="center", width=0.18))
    return cone_prims + ring_prims


def _title_block(drawing: dict[str, Any], sheet: dict[str, Any]) -> list[Prim]:
    x0, y0, x1, y1 = title_block_box(sheet)
    title = drawing.get("title", {})
    scale_text = title.get("scale") or format_scale(float(sheet.get("scale", 1.0)))
    values = {key: str(title.get(key, "")) for key in TITLE_FIELDS}
    values["scale"] = scale_text
    row = TITLE_HEIGHT / 3
    out = [_rect("BORDER", x0, y0, x1, y1, 0.7)]
    out.append(P.line("BORDER", (x0, y0 + row), (x1, y0 + row), width=0.35))
    out.append(P.line("BORDER", (x0, y0 + 2 * row), (x1, y0 + 2 * row), width=0.35))
    top_split, c1, c2 = x0 + 120.0, x0 + 70.0, x0 + 120.0
    out.append(P.line("BORDER", (top_split, y0 + 2 * row), (top_split, y1), width=0.35))
    for x in (c1, c2):
        out.append(P.line("BORDER", (x, y0), (x, y0 + 2 * row), width=0.35))
    cells = [
        ("company", x0, y0 + 2 * row, top_split),
        ("number", top_split, y0 + 2 * row, x1),
        ("name", x0, y0 + row, c1),
        ("material", c1, y0 + row, c2),
        ("scale", c2, y0 + row, x1),
        ("author", x0, y0, c1),
        ("date", c1, y0, c2),
    ]
    for key, cx0, cy0, _cx1 in cells:
        out.append(P.text("TEXT", (cx0 + 1.2, cy0 + row - 1.0), TITLE_LABELS[key], height=2.2, anchor="tl"))
        if values[key]:
            out.append(P.text("TEXT", (cx0 + 2.0, cy0 + 1.8), values[key], height=4.0, anchor="bl"))
    out += _projection_symbol(c2 + 8.0, y0 + row / 2, drawing.get("projection", "first") == "first")
    return out


# -- tables ---------------------------------------------------------------------------------------------------------


def table_data(drawing: dict[str, Any], table: dict[str, Any], source: ModelSource) -> tuple[list[float], list[list[str]]]:
    if table.get("kind") == "bom":
        from shincad.drawing.bom_options import table_data as bom_table_data

        return bom_table_data(drawing, table, source)
    if table.get("kind") == "wire_list":
        from shincad.drawing.harness import WIRE_COLUMNS, wire_table

        return [w for _h, w in WIRE_COLUMNS], wire_table(source)
    if table.get("kind") == "hole":
        return hole_table_data(drawing, table, source)
    if table.get("kind") == "cutlist":
        from shincad.drawing.cutlist_table import CUTLIST_COLUMNS, cutlist_table

        return [w for _h, w in CUTLIST_COLUMNS], cutlist_table(source)
    if table.get("kind") == "bend":
        from shincad.drawing.flat_view import BEND_COLUMNS, bend_table

        return [w for _h, w in BEND_COLUMNS], bend_table(source)
    columns = table.get("columns", [])
    widths = [float(c[1]) for c in columns]
    count = len(widths)
    cells = [[str(v) for v in row][:count] + [""] * (count - len(row)) for row in table.get("rows", [])]
    return widths, [[str(c[0]) for c in columns]] + cells


def table_box(drawing: dict[str, Any], table: dict[str, Any], source: ModelSource) -> tuple[float, float, float, float]:
    widths, rows = table_data(drawing, table, source)
    w, h = sum(widths), ROW_HEIGHT * len(rows)
    px, py = table["pos"]
    anchor = table.get("anchor", "br")
    if anchor == "br":
        return (px - w, py, px, py + h)
    if anchor == "tr":
        return (px - w, py - h, px, py)
    return (px, py - h, px + w, py)  # top-left anchor


def _table_prims(drawing: dict[str, Any], table: dict[str, Any], source: ModelSource) -> list[Prim]:
    widths, rows = table_data(drawing, table, source)
    x0, y0, x1, y1 = table_box(drawing, table, source)
    owner = f"table:{table['id']}"
    out = [_rect("TABLE", x0, y0, x1, y1, 0.5, owner)]
    for i in range(1, len(rows)):
        y = y1 - ROW_HEIGHT * i
        out.append(P.line("TABLE", (x0, y), (x1, y), width=0.25 if i > 1 else 0.5, owner=owner))
    x = x0
    for w in widths[:-1]:
        x += w
        out.append(P.line("TABLE", (x, y0), (x, y1), width=0.25, owner=owner))
    for r, row in enumerate(rows):
        cx = x0
        for w, cell in zip(widths, row):
            out.append(P.text("TEXT", (cx + 1.5, y1 - ROW_HEIGHT * (r + 1) + 2.0), cell, height=3.5, anchor="bl", owner=owner))
            cx += w
    return out


# -- the sheet ----------------------------------------------------------------------------------------------------


def render_sheet(
    drawing_or_document: Any, sheet_id: str | None = None, source: ModelSource | None = None, *, edit_format: bool = False
) -> SheetRender:
    """All primitives of one sheet (the first sheet when ``sheet_id`` is None); the dimensions follow the document's 文件屬性.

    ``edit_format`` renders only the border and the sheet format, with every format item selectable and the linked
    properties shown as typed (編輯圖頁格式)."""
    token = annotate_style.use_style(drawing_or_document)
    try:
        return _render_sheet(drawing_or_document, sheet_id, source, edit_format)
    finally:
        annotate_style.reset_style(token)


def _sheet_block(drawing: dict[str, Any], sheet: dict[str, Any], source: ModelSource, result: SheetRender, edit: bool) -> list[Prim]:
    """The title block: the sheet's format when it has one, else the original fixed block."""
    if not sheet.get("format"):
        return _title_block(drawing, sheet)
    from shincad.drawing import sheet_format

    prims, images = sheet_format.format_prims(drawing, sheet, source, edit)
    result.images.update(images)
    spot = sheet["format"].get("projection")
    if spot is not None:
        cx, cy = sheet_format.border_corner(sheet)
        prims += _projection_symbol(cx + float(spot[0]), cy + float(spot[1]), drawing.get("projection", "first") == "first")
    return prims


def _render_sheet(drawing_or_document: Any, sheet_id: str | None, source: ModelSource | None, edit_format: bool = False) -> SheetRender:
    drawing = drawing_or_document if isinstance(drawing_or_document, dict) else get_drawing(drawing_or_document)
    sheets = drawing["sheets"]
    sheet = sheets[0] if sheet_id is None else item_by_id(drawing, "sheets", sheet_id)
    if source is None:
        source = source_for(drawing)
    width, height = sheet_dimensions(sheet)
    result = SheetRender(sheet, width, height)
    bx0, by0, bx1, by1 = border_rect(sheet)
    result.prims.append(_rect("BORDER", bx0, by0, bx1, by1, 0.7, "frame"))
    result.prims.extend(_sheet_block(drawing, sheet, source, result, edit_format))
    if edit_format:
        return result
    if source.error and drawing.get("model", {}).get("kind") != "none":
        result.problems.append(source.error)
    views = [v for v in drawing.get("views", []) if v.get("sheet") == sheet["id"]]
    geometries: dict[str, ViewGeometry] = {}
    for view in views:
        geometry = compute_view(drawing, view, source)
        geometries[view["id"]] = geometry
        if geometry.error:
            if geometry.error not in result.problems:
                result.problems.append(f"視圖 {view.get('name', view['id'])}：{geometry.error}")
            continue
        fills = None
        if view.get("display") == "shaded":
            from shincad.drawing import shading

            fills = shading.view_fills(drawing, view, source, geometry.frame)
        prims, box = _view_prims(drawing, view, geometry, fills)
        result.prims.extend(replace(p, group=view["id"]) for p in prims)
        if box is not None:
            result.view_boxes[view["id"]] = box
    for view in views:
        if view.get("kind") in ("section", "detail", "auxiliary") and view.get("parent") in geometries and not geometries[view["parent"]].error:
            parent = item_by_id(drawing, "views", view["parent"])
            if parent.get("sheet") == sheet["id"]:
                result.prims.extend(replace(p, group=parent["id"]) for p in _parent_marks(drawing, view, parent, geometries[parent["id"]]))
    on_sheet = {v["id"]: v for v in views}
    for dim in drawing.get("dimensions", []):
        view = on_sheet.get(dim.get("view"))
        if view is None or view["id"] not in geometries or geometries[view["id"]].error:
            continue
        to_paper, scale = view_transform(drawing, view, geometries[view["id"]])
        effective, dangling = resolve_dimension(drawing, dim, view, source)
        layer = "DANGLING" if dangling else None
        if dangling:
            result.dangling[f"dim:{dim['id']}"] = dangling
        result.prims.extend(
            replace(p, group=view["id"], **({"layer": layer} if layer else {})) for p in dim_prims(effective, to_paper, scale)
        )
        entity_dim = effective
        if effective["type"] in ("horizontal", "vertical", "aligned") and break_map(view, scale).active:
            # the entity is measured on the drawn (shortened) points, so a broken view needs the true value as literal text
            entity_dim = {**effective, "text": dim_base_text(effective)}
        entity = dim_entity(entity_dim, to_paper, scale)
        if entity is not None:
            result.dim_entities.append(replace(entity, layer=layer or entity.layer))
    for mark in drawing.get("marks", []):
        view = on_sheet.get(mark.get("view"))
        if view is None or view["id"] not in geometries or geometries[view["id"]].error:
            continue
        to_paper, scale = view_transform(drawing, view, geometries[view["id"]])
        effective, dangling = resolve_mark(drawing, mark, view, source)
        if dangling:
            result.dangling[f"mark:{mark['id']}"] = dangling
        result.prims.extend(
            replace(p, group=view["id"], **({"layer": "DANGLING"} if dangling else {})) for p in mark_prims(effective, to_paper, scale)
        )
    for balloon in drawing.get("balloons", []):
        view = on_sheet.get(balloon.get("view"))
        if view is None or view["id"] not in geometries or geometries[view["id"]].error:
            continue
        to_paper, _scale = view_transform(drawing, view, geometries[view["id"]])
        result.prims.extend(replace(p, group=view["id"]) for p in balloon_prims(balloon, to_paper))
    for note in drawing.get("notes", []):
        if note.get("sheet") != sheet["id"]:
            continue
        height_mm = float(note.get("height", 3.5))
        for i, text_line in enumerate(str(note.get("text", "")).split("\n")):
            px, py = note["pos"]
            result.prims.append(P.text("TEXT", (px, py - i * height_mm * 1.5), text_line, height=height_mm, anchor="tl", owner=f"note:{note['id']}"))
    for anno in drawing.get("annotations", []):
        view = on_sheet.get(anno.get("view"))
        if view is None or view["id"] not in geometries or geometries[view["id"]].error:
            continue
        to_paper, scale = view_transform(drawing, view, geometries[view["id"]])
        result.prims.extend(replace(p, group=view["id"]) for p in anno_prims(anno, to_paper, scale))
    for item in drawing.get("sketch_items", []):  # 工程圖草圖
        from shincad.drawing.dsketch import dsketch_prims

        if item.get("view"):
            view = on_sheet.get(item["view"])
            if view is None or view["id"] not in geometries or geometries[view["id"]].error:
                continue
            to_paper, scale = view_transform(drawing, view, geometries[view["id"]])
            result.prims.extend(replace(p, group=view["id"]) for p in dsketch_prims(item, to_paper, scale))
        elif item.get("sheet") == sheet["id"]:
            result.prims.extend(dsketch_prims(item, lambda p: p, 1.0))
    for table in drawing.get("tables", []):
        if table.get("sheet") == sheet["id"]:
            result.prims.extend(_table_prims(drawing, table, source))
            view = on_sheet.get(table.get("view")) if table.get("kind") == "hole" else None
            if view is not None and view["id"] in geometries and not geometries[view["id"]].error:
                to_paper, scale = view_transform(drawing, view, geometries[view["id"]])
                result.prims.extend(replace(p, group=view["id"]) for p in hole_overlay_prims(drawing, table, view, source, to_paper, scale))
    from shincad.drawing.layers import apply_layers

    apply_layers(drawing, result)
    return result
