"""Drawing symbols drawn with plain primitives: surface finish (表面粗糙度), geometric tolerance frames (幾何公差) and
datum feature symbols (基準特徵符號). They export to PDF and DXF like every other primitive.

Annotations are records of ``drawing["annotations"]``; their points are in the view's model coordinates (``pos``,
``target``) and follow the view, while the symbols themselves have a fixed paper size (text 3.5 mm).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from shincad.drawing import prims as P
from shincad.drawing.prims import Prim, Vec2

__all__ = [
    "ANNOTATION_KINDS",
    "GDT_LABELS",
    "GDT_SYMBOLS",
    "MACHINING_LABELS",
    "MODIFIER_LABELS",
    "anno_prims",
    "annotation_summary",
    "gdt_frame_width",
    "surface_finish_layout",
]

DIM = "DIMENSIONS"
TEXT_H = 3.5
FRAME_H = 7.0

ANNOTATION_KINDS = {"surface_finish": "表面粗糙度", "gdt": "幾何公差", "datum": "基準特徵符號"}
MACHINING_LABELS = {"any": "基本符號（加工方式不限）", "required": "需去除材料加工", "prohibited": "不去除材料"}
MODIFIER_LABELS = {"": "無", "M": "最大實體（MMC）", "L": "最小實體（LMC）"}
GDT_LABELS = {
    "straightness": "真直度", "flatness": "平面度", "circularity": "真圓度", "cylindricity": "圓柱度",
    "line_profile": "線輪廓度", "surface_profile": "面輪廓度", "angularity": "傾斜度", "perpendicularity": "垂直度",
    "parallelism": "平行度", "position": "位置度", "concentricity": "同心度", "symmetry": "對稱度",
    "circular_runout": "圓偏轉度", "total_runout": "總偏轉度",
}
GDT_SYMBOLS = tuple(GDT_LABELS)


# -- small helpers -------------------------------------------------------------------------------------------------------------


def _rotate(p: Vec2, angle_deg: float) -> Vec2:
    a = math.radians(angle_deg)
    return (p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a))


def _fmt(value: Any) -> str:
    return str(value).strip()


# -- surface finish --------------------------------------------------------------------------------------------------------------


def _surface_texts(anno: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    ra = _fmt(anno.get("ra", ""))
    if ra:
        lines.append(f"Ra {ra}")
    method = _fmt(anno.get("method", ""))
    if method:
        lines.append(method)
    lay = _fmt(anno.get("lay", ""))
    if lay:
        lines.append(lay)
    allowance = _fmt(anno.get("allowance", ""))
    if allowance:
        lines.append(allowance)
    return lines


#: ISO 1302 / CNS proportions for text height 3.5: short leg 5 high, long leg 10.5 high, both 60 degrees to the surface.
_SF_SHORT = 5.0
_SF_LONG = 10.5
_SF_TAN = math.tan(math.radians(60.0))
_SF_LEADER = 7.0  # extension line from the surface to the symbol that cannot sit on it


def surface_finish_layout(angle: float) -> tuple[float, bool]:
    """``(turn in degrees, on_leader)`` of a symbol on a surface whose outward normal points at ``angle`` degrees.

    The symbol turns with the surface as long as its texts stay readable from the bottom or from the right of the
    sheet (turn between -45 and 90 degrees); surfaces facing down or right get an extension line instead and the
    symbol stands upright at its end, its tip touching the line.
    """
    turn = (float(angle) - 90.0 + 180.0) % 360.0 - 180.0
    if -45.0 - 1e-9 <= turn <= 90.0 + 1e-9:
        return turn, False
    return 0.0, True


def _surface_finish_prims(anno: dict[str, Any], to_paper: Callable[[Vec2], Vec2], owner: str) -> list[Prim]:
    """The symbol: tip on the surface (or on its extension line), outside the material, long leg up-right.

    Basic: the two legs; 需去除材料: the closed triangle; 不去除材料: the legs with a circle. A horizontal bar
    carries the texts (Ra under it, the other indications above it); everything turns with the surface within the readable range.
    """
    pos = to_paper(tuple(anno["pos"]))  # type: ignore[arg-type]
    angle = float(anno.get("angle", 90.0))
    k = float(anno.get("size", 1.0))
    turn, on_leader = surface_finish_layout(angle)
    out: list[Prim] = []
    tip = pos
    if on_leader:
        n = (math.cos(math.radians(angle)), math.sin(math.radians(angle)))
        reach = _SF_LEADER
        if n[1] < -0.2:  # the symbol stands upright above its tip: on a surface facing down it must clear the surface
            reach = min(20.0, max(reach, (_SF_LONG + 1.5) / -n[1]))
        corner = (pos[0] + n[0] * reach * k, pos[1] + n[1] * reach * k)
        tip = (corner[0] + 3.2 * k, corner[1])
        shelf_end = (tip[0] + 6.5 * k, corner[1])
        out.append(P.poly(DIM, [pos, corner, shelf_end], width=0.25, owner=owner))

    def at(local: Vec2) -> Vec2:
        r = _rotate((local[0] * k, local[1] * k), turn)
        return (tip[0] + r[0], tip[1] + r[1])

    machining = anno.get("machining", "required")
    lines = _surface_texts(anno)
    width = max((P.text_width(line, TEXT_H) for line in lines), default=0.0)
    short_top = (-_SF_SHORT / _SF_TAN, _SF_SHORT)
    long_top = (_SF_LONG / _SF_TAN, _SF_LONG)
    if machining == "required":
        right_top = (_SF_SHORT / _SF_TAN, _SF_SHORT)
        out.append(P.poly(DIM, [at(short_top), at((0.0, 0.0)), at(right_top)], width=0.35, owner=owner))
        bar_from, bar_y, text_x = short_top, _SF_SHORT, right_top[0] + 1.0  # the bar closes the triangle
        bar_end = right_top[0] + 1.0 + width + 1.0
        draw_bar = True
    else:
        out.append(P.poly(DIM, [at(short_top), at((0.0, 0.0)), at(long_top)], width=0.35, owner=owner))
        if machining == "prohibited":
            out.append(P.circle(DIM, at((0.0, 3.8)), 1.7 * k, width=0.35, owner=owner))
        bar_from, bar_y, text_x = long_top, _SF_LONG, long_top[0] + 1.0
        bar_end = long_top[0] + 1.0 + width + 1.0
        draw_bar = bool(lines)
    if draw_bar:
        bar_end = max(bar_end, bar_from[0] + 5.0)
        out.append(P.line(DIM, at(bar_from), at((bar_end, bar_y)), width=0.35, owner=owner))
    for i, line in enumerate(lines):
        if i == 0:  # Ra hangs under the bar, right of the legs
            local = (text_x, bar_y - 0.8 - TEXT_H)
        else:  # the other indications stack above the bar, away from the material
            local = (text_x, bar_y + 0.8 + (i - 1) * TEXT_H * 1.25)
        out.append(P.text("TEXT", at(local), line, height=TEXT_H * k, rotation=turn, anchor="bl", owner=owner))
    return out


# -- geometric tolerance ----------------------------------------------------------------------------------------------------------


def _modifier_width(modifier: str) -> float:
    return 4.2 if modifier in ("M", "L") else 0.0


def _datum_entries(anno: dict[str, Any]) -> list[tuple[str, str]]:
    out = []
    for entry in anno.get("datums", [])[:3]:
        if isinstance(entry, str):
            label, modifier = entry, ""
        else:
            label, modifier = str(entry.get("label", "")), str(entry.get("modifier", ""))
        if label:
            out.append((label, modifier))
    return out


def _tolerance_text(anno: dict[str, Any]) -> str:
    return ("Ø" if anno.get("diameter") else "") + _fmt(anno.get("tolerance", ""))


def gdt_frame_cells(anno: dict[str, Any]) -> list[float]:
    """Widths of the cells of a feature control frame: symbol, tolerance, then one per datum."""
    tolerance = P.text_width(_tolerance_text(anno), TEXT_H) + _modifier_width(str(anno.get("modifier", ""))) + 3.0
    cells = [FRAME_H, max(tolerance, FRAME_H)]
    for label, modifier in _datum_entries(anno):
        cells.append(max(FRAME_H, P.text_width(label, TEXT_H) + _modifier_width(modifier) + 3.0))
    return cells


def gdt_frame_width(anno: dict[str, Any]) -> float:
    return sum(gdt_frame_cells(anno))


def _modifier(cx: float, cy: float, letter: str, owner: str) -> list[Prim]:
    return [P.circle(DIM, (cx, cy), 1.5, owner=owner), P.text("TEXT", (cx, cy), letter, height=1.9, anchor="mc", owner=owner)]


def _arrow(a: Vec2, b: Vec2, owner: str, head: float = 1.8) -> list[Prim]:
    return [P.line(DIM, a, b, owner=owner), P.arrow_head(b, (b[0] - a[0], b[1] - a[1]), head, 0.6, owner=owner)]


def _glyph(symbol: str, cx: float, cy: float, owner: str) -> list[Prim]:
    """The characteristic symbol centred on (cx, cy), about 4 mm across."""

    def pt(x: float, y: float) -> Vec2:
        return (cx + x, cy + y)

    def ln(x0: float, y0: float, x1: float, y1: float) -> Prim:
        return P.line(DIM, pt(x0, y0), pt(x1, y1), owner=owner)

    if symbol == "straightness":
        return [ln(-2.0, 0.0, 2.0, 0.0)]
    if symbol == "flatness":
        return [P.poly(DIM, [pt(-1.6, -1.0), pt(2.0, -1.0), pt(1.6, 1.0), pt(-2.0, 1.0)], closed=True, owner=owner)]
    if symbol == "circularity":
        return [P.circle(DIM, pt(0, 0), 1.8, owner=owner)]
    if symbol == "cylindricity":
        u = (0.447, 0.894)
        n = (0.894, -0.447)
        out = [P.circle(DIM, pt(0, 0), 1.5, owner=owner)]
        for sign in (1, -1):
            ox, oy = n[0] * 1.5 * sign, n[1] * 1.5 * sign
            out.append(ln(ox - u[0] * 2.0, oy - u[1] * 2.0, ox + u[0] * 2.0, oy + u[1] * 2.0))
        return out
    if symbol in ("line_profile", "surface_profile"):
        out = [P.arc(DIM, pt(0, -1.0), 2.6, 15.0, 165.0, owner=owner)]
        if symbol == "surface_profile":
            a0, a1 = math.radians(15.0), math.radians(165.0)
            out.append(ln(2.6 * math.cos(a0), -1.0 + 2.6 * math.sin(a0), 2.6 * math.cos(a1), -1.0 + 2.6 * math.sin(a1)))
        return out
    if symbol == "angularity":
        return [ln(-2.0, -1.4, 2.0, -1.4), ln(-2.0, -1.4, 1.4, 1.6)]
    if symbol == "perpendicularity":
        return [ln(-2.0, -1.6, 2.0, -1.6), ln(0.0, -1.6, 0.0, 1.8)]
    if symbol == "parallelism":
        return [ln(-1.9, -1.6, -0.1, 1.6), ln(0.1, -1.6, 1.9, 1.6)]
    if symbol == "position":
        return [P.circle(DIM, pt(0, 0), 1.6, owner=owner), ln(-2.7, 0.0, 2.7, 0.0), ln(0.0, -2.7, 0.0, 2.7)]
    if symbol == "concentricity":
        return [P.circle(DIM, pt(0, 0), 1.0, owner=owner), P.circle(DIM, pt(0, 0), 2.0, owner=owner)]
    if symbol == "symmetry":
        return [ln(-1.6, 1.3, 1.6, 1.3), ln(-2.3, 0.0, 2.3, 0.0), ln(-1.6, -1.3, 1.6, -1.3)]
    if symbol == "circular_runout":
        return _arrow(pt(-1.8, -1.8), pt(1.9, 1.9), owner, 2.2)
    if symbol == "total_runout":
        out = _arrow(pt(-2.4, -1.5), pt(0.7, 1.6), owner, 2.0) + _arrow(pt(-0.6, -1.9), pt(2.5, 1.2), owner, 2.0)
        out.append(ln(-0.9, 0.0, 0.9, -0.3))
        return out
    return []


def _gdt_prims(anno: dict[str, Any], to_paper: Callable[[Vec2], Vec2], owner: str) -> list[Prim]:
    x0, yc = to_paper(tuple(anno["pos"]))  # type: ignore[arg-type]
    cells = gdt_frame_cells(anno)
    total = sum(cells)
    y0, y1 = yc - FRAME_H / 2, yc + FRAME_H / 2
    out = [P.poly(DIM, [(x0, y0), (x0 + total, y0), (x0 + total, y1), (x0, y1)], closed=True, owner=owner)]
    x = x0
    for width in cells[:-1]:
        x += width
        out.append(P.line(DIM, (x, y0), (x, y1), owner=owner))
    out.extend(_glyph(str(anno.get("symbol", "position")), x0 + cells[0] / 2, yc, owner))
    # tolerance cell
    tol_text = _tolerance_text(anno)
    tx = x0 + cells[0] + 1.5
    out.append(P.text("TEXT", (tx, yc), tol_text, height=TEXT_H, anchor="ml", owner=owner))
    modifier = str(anno.get("modifier", ""))
    if modifier in ("M", "L"):
        out.extend(_modifier(tx + P.text_width(tol_text, TEXT_H) + 2.2, yc, modifier, owner))
    # datum cells
    cx = x0 + cells[0] + cells[1]
    for (label, mod), width in zip(_datum_entries(anno), cells[2:]):
        out.append(P.text("TEXT", (cx + 1.5, yc), label, height=TEXT_H, anchor="ml", owner=owner))
        if mod in ("M", "L"):
            out.extend(_modifier(cx + 1.5 + P.text_width(label, TEXT_H) + 2.2, yc, mod, owner))
        cx += width
    target = anno.get("target")
    if target:
        tip = to_paper(tuple(target))  # type: ignore[arg-type]
        start = (x0, yc) if tip[0] < x0 + total / 2 else (x0 + total, yc)
        out.extend(_arrow(start, tip, owner, 2.4))
    return out


# -- datum feature -----------------------------------------------------------------------------------------------------------------


def _datum_prims(anno: dict[str, Any], to_paper: Callable[[Vec2], Vec2], owner: str) -> list[Prim]:
    cx, cy = to_paper(tuple(anno["pos"]))  # type: ignore[arg-type]
    half = FRAME_H / 2
    out = [
        P.poly(DIM, [(cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half)], closed=True, owner=owner),
        P.text("TEXT", (cx, cy), _fmt(anno.get("label", "A")), height=TEXT_H, anchor="mc", owner=owner),
    ]
    target = anno.get("target")
    tip = to_paper(tuple(target)) if target else (cx, cy - half - 8.0)  # type: ignore[arg-type]
    d = (cx - tip[0], cy - tip[1])
    n = math.hypot(*d)
    if n < half + 1e-6:
        return out
    u = (d[0] / n, d[1] / n)
    base = (tip[0] + u[0] * 3.2, tip[1] + u[1] * 3.2)
    side = (-u[1] * 1.7, u[0] * 1.7)
    out.append(P.solid(DIM, [tip, (base[0] + side[0], base[1] + side[1]), (base[0] - side[0], base[1] - side[1])], owner=owner))
    reach = half / max(abs(u[0]), abs(u[1]), 1e-9)  # where the line meets the box
    out.append(P.line(DIM, base, (cx - u[0] * reach, cy - u[1] * reach), owner=owner))
    return out


# -- entry points --------------------------------------------------------------------------------------------------------------------


def anno_prims(anno: dict[str, Any], to_paper: Callable[[Vec2], Vec2], scale: float = 1.0) -> list[Prim]:
    """The primitives of one annotation record (``to_paper`` maps its view's model coordinates to the sheet)."""
    owner = f"anno:{anno['id']}"
    kind = anno.get("kind")
    if kind == "surface_finish":
        return _surface_finish_prims(anno, to_paper, owner)
    if kind == "gdt":
        return _gdt_prims(anno, to_paper, owner)
    if kind == "datum":
        return _datum_prims(anno, to_paper, owner)
    if kind == "weld":
        from shincad.drawing.weld_symbols import weld_prims

        return weld_prims(anno, to_paper, scale)
    return []


def annotation_summary(anno: dict[str, Any]) -> str:
    """A short zh-TW label of an annotation for the feature tree."""
    kind = anno.get("kind")
    if kind == "surface_finish":
        ra = _fmt(anno.get("ra", ""))
        return f"表面粗糙度{(' Ra ' + ra) if ra else ''}"
    if kind == "gdt":
        label = GDT_LABELS.get(str(anno.get("symbol")), "幾何公差")
        return f"{label} {_tolerance_text(anno)}"
    if kind == "datum":
        return f"基準特徵 {_fmt(anno.get('label', ''))}"
    if kind == "weld":
        from shincad.drawing.weld_symbols import weld_summary

        return weld_summary(anno)
    return "符號標註"
