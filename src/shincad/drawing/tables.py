"""Hole tables (孔表), revision tables (修訂表) and general tables (一般表格) of a drawing sheet.

A table is a record of ``drawing["tables"]``. ``hole`` tables are computed from the part's hole features (or, without
any, from the round holes seen in the view); ``revision`` and ``general`` tables just hold their ``columns``
(``[header, width]``) and ``rows`` of text cells, which the user edits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from shincad.drawing import prims as P
from shincad.drawing.feature_dims import ViewContext, _hole_info, _round_curve_at, fmt
from shincad.drawing.model import item_by_id, resolve_frame
from shincad.drawing.prims import Prim
from shincad.drawing.source import ModelSource
from shincad.drawing.views import compute_view

Vec2 = tuple[float, float]

__all__ = [
    "HOLE_COLUMNS",
    "REVISION_COLUMNS",
    "HoleEntry",
    "default_hole_origin",
    "hole_entries",
    "hole_overlay_prims",
    "hole_table_data",
    "next_revision",
]

HOLE_COLUMNS = [("標籤", 16.0), ("X 位置", 24.0), ("Y 位置", 24.0), ("尺寸", 58.0)]
REVISION_COLUMNS = [("版次", 14.0), ("說明", 70.0), ("日期", 26.0), ("核准", 22.0)]
TABLE_KIND_LABELS = {"bom": "材料明細表", "wire_list": "電線清單", "hole": "孔表", "revision": "修訂表", "general": "一般表格"}


@dataclass(frozen=True)
class HoleEntry:
    tag: str
    centre: Vec2  # view coordinates
    radius: float
    size: str


def default_hole_origin(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> Vec2:
    """The lower-left corner of what the view draws (view coordinates)."""
    geometry = compute_view(drawing, view, source)
    box = geometry.bbox() if not geometry.error else None
    return (box[0], box[1]) if box else (0.0, 0.0)


def _feature_holes(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource, ctx: ViewContext) -> list[tuple[Vec2, float, str]]:
    part = source.part
    found: list[tuple[Vec2, float, str]] = []
    if part is None:
        return found
    for feature in part.features:
        status = part.statuses.get(feature.id)
        if feature.type != "hole" or feature.suppressed or status is None or status.state != "ok":
            continue
        info = _hole_info(source, part, feature)
        if info is None:
            continue
        axis = info["axis"]
        if abs(axis[0] * ctx.frame.eye[0] + axis[1] * ctx.frame.eye[1] + axis[2] * ctx.frame.eye[2]) < 1.0 - 1e-6:
            continue
        size = " ".join(line for line in info["lines"])
        for c3 in info["centres"]:
            centre = ctx.to_view(c3)
            radius = _round_curve_at(ctx, centre, info["diameter"] / 2, info["outer"] / 2)
            if radius is not None:
                found.append((centre, info["diameter"] / 2, size))
    return found


def _circle_holes(ctx: ViewContext) -> list[tuple[Vec2, float, str]]:
    seen: list[tuple[Vec2, float, str]] = []
    for curve in ctx.geometry.visible:
        if curve[0] != "circle":
            continue
        centre, radius = curve[1], curve[2]
        if any(math.dist(centre, c) < 1e-3 and abs(radius - r) < 1e-3 for c, r, _s in seen):
            continue
        seen.append((centre, radius, f"Ø{fmt(2 * radius)}"))
    return seen


def hole_entries(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> list[HoleEntry]:
    """The holes of ``view`` with their tags: A1, A2 ... for the first size, B1 ... for the next (SolidWorks 孔表)."""
    geometry = compute_view(drawing, view, source)
    if geometry.error:
        return []
    ctx = ViewContext(view, resolve_frame(drawing, view), source.center, geometry)
    holes = _feature_holes(drawing, view, source, ctx) or _circle_holes(ctx)
    groups: dict[str, list[tuple[Vec2, float]]] = {}
    for centre, radius, size in holes:
        groups.setdefault(size, []).append((centre, radius))
    out: list[HoleEntry] = []
    for index, (size, members) in enumerate(groups.items()):
        letter = chr(ord("A") + index) if index < 26 else f"Z{index - 25}"
        for number, (centre, radius) in enumerate(sorted(members, key=lambda m: (round(m[0][0], 3), round(m[0][1], 3))), start=1):
            out.append(HoleEntry(f"{letter}{number}", centre, radius, size))
    return out


def hole_table_data(drawing: dict[str, Any], table: dict[str, Any], source: ModelSource) -> tuple[list[float], list[list[str]]]:
    widths = [w for _h, w in HOLE_COLUMNS]
    rows = [[h for h, _w in HOLE_COLUMNS]]
    try:
        view = item_by_id(drawing, "views", table.get("view", ""))
    except KeyError:
        return widths, rows + [["（視圖已不存在）", "", "", ""]]
    ox, oy = table.get("origin") or default_hole_origin(drawing, view, source)
    for entry in hole_entries(drawing, view, source):
        rows.append([entry.tag, fmt(entry.centre[0] - ox), fmt(entry.centre[1] - oy), entry.size])
    return widths, rows


def hole_overlay_prims(
    drawing: dict[str, Any], table: dict[str, Any], view: dict[str, Any], source: ModelSource, to_paper, scale: float  # type: ignore[no-untyped-def]
) -> list[Prim]:
    """The tag next to every hole and the origin marker, drawn in the view the table refers to."""
    owner = f"table:{table['id']}"
    out: list[Prim] = []
    for entry in hole_entries(drawing, view, source):
        cx, cy = to_paper(entry.centre)
        r = entry.radius * scale
        out.append(P.text("TEXT", (cx + r * 0.72 + 0.8, cy + r * 0.72 + 0.8), entry.tag, height=3.0, anchor="bl", owner=owner))
    ox, oy = table.get("origin") or default_hole_origin(drawing, view, source)
    px, py = to_paper((ox, oy))
    out.append(P.line("DIMENSIONS", (px - 5.0, py), (px + 5.0, py), owner=owner))
    out.append(P.line("DIMENSIONS", (px, py - 5.0), (px, py + 5.0), owner=owner))
    out.append(P.circle("DIMENSIONS", (px, py), 1.4, owner=owner))
    out.append(P.text("TEXT", (px + 1.5, py + 1.5), "0,0", height=2.5, anchor="bl", owner=owner))
    return out


def next_revision(rows: list[list[str]]) -> str:
    """The next revision letter after the last row's: A, B, C ... (a digit sequence continues numerically)."""
    last = rows[-1][0].strip() if rows and rows[-1] else ""
    if not last:
        return "A"
    if last.isdigit():
        return str(int(last) + 1)
    if len(last) == 1 and last.isalpha():
        return chr(ord(last.upper()) + 1) if last.upper() < "Z" else "AA"
    return "A"
