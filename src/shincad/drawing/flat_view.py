"""The 平板型式 (flat pattern) drawing view of a sheet-metal part, with its bend lines and bend notes table (Wave AA).

A ``flat`` view is the unfolded sheet metal seen from above: the outline and the cut-outs as continuous lines, one centre
line per bend labelled ``B1``, ``B2`` ... and a ``bend`` table (彎折表) that lists direction, angle and inside radius of each.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError
from shincad.drawing.model import STANDARD_SCALES, collection, format_scale, parse_scale, view_scale
from shincad.drawing.source import ModelSource, source_for
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Frame, _edge_curve

if TYPE_CHECKING:
    from shincad.core.document import Document
    from shincad.drawing.views import ViewGeometry

__all__ = ["BEND_COLUMNS", "add_flat_view", "bend_rows", "bend_table", "flat_geometry", "flat_pattern_of"]

#: (header, width mm)
BEND_COLUMNS = (("彎折", 16.0), ("方向", 16.0), ("角度", 22.0), ("內半徑", 22.0), ("展開量 BA", 28.0))


def flat_pattern_of(source: ModelSource):  # type: ignore[no-untyped-def]
    """The flat pattern of the sheet-metal part of ``source`` (KernelError, zh-TW, when it has none)."""
    from shincad.core.sheetmetal_commands import cached_flat_pattern
    from shincad.core.sheetmetal_features import SheetMetalError

    if source.part is None:
        raise KernelError("只有鈑金零件的工程圖可以做平板型式")
    try:
        return cached_flat_pattern(source.part)
    except SheetMetalError as exc:
        raise KernelError(str(exc)) from None


def _ordered_bends(flat):  # type: ignore[no-untyped-def]
    """Bends in a stable reading order (left to right, then bottom to top) with their tags."""
    bends = sorted(flat.bends, key=lambda b: (round((b.start[0] + b.end[0]) / 2, 3), round((b.start[1] + b.end[1]) / 2, 3)))
    return [(f"B{i + 1}", b) for i, b in enumerate(bends)]


def _pattern_centre(flat) -> tuple[float, float]:  # type: ignore[no-untyped-def]
    boxes = [f.BoundingBox() for f in flat.outline]
    return ((min(b.xmin for b in boxes) + max(b.xmax for b in boxes)) / 2, (min(b.ymin for b in boxes) + max(b.ymax for b in boxes)) / 2)


def flat_geometry(source: ModelSource, frame: Frame, origin: Any) -> "ViewGeometry":
    """Outline + cut-outs as visible curves, bend centre lines in ``bend_lines`` and the ``B<n>`` tags as labels."""
    from shincad.drawing.views import ViewGeometry

    flat = flat_pattern_of(source)
    cx, cy = _pattern_centre(flat)
    geometry = ViewGeometry(frame, origin)
    seen: set[tuple] = set()
    for face in flat.outline:
        for edge in face.Edges():
            for curve in _edge_curve(edge, 0.05):
                shifted = _shift(curve, cx, cy)
                key = _curve_key(shifted)
                if key not in seen:  # an edge shared by two outline faces is drawn once
                    seen.add(key)
                    geometry.visible.append(shifted)
    for tag, bend in _ordered_bends(flat):
        a, b = (bend.start[0] - cx, bend.start[1] - cy), (bend.end[0] - cx, bend.end[1] - cy)
        geometry.bend_lines.append((a, b))
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if angle > 90.0 or angle <= -90.0:
            angle += 180.0
        geometry.labels.append((mid, f"{tag} {bend.note}", angle))
    return geometry


def _shift(curve, dx: float, dy: float):  # type: ignore[no-untyped-def]
    kind = curve[0]
    if kind == "line":
        return ("line", (curve[1][0] - dx, curve[1][1] - dy), (curve[2][0] - dx, curve[2][1] - dy))
    if kind == "poly":
        return ("poly", tuple((p[0] - dx, p[1] - dy) for p in curve[1]))
    if kind == "circle":
        return ("circle", (curve[1][0] - dx, curve[1][1] - dy), curve[2])
    return ("arc", (curve[1][0] - dx, curve[1][1] - dy), curve[2], curve[3], curve[4])


def _curve_key(curve) -> tuple:  # type: ignore[no-untyped-def]
    kind = curve[0]
    if kind == "line":
        ends = sorted([(round(curve[1][0], 4), round(curve[1][1], 4)), (round(curve[2][0], 4), round(curve[2][1], 4))])
        return ("line", ends[0], ends[1])
    if kind == "poly":
        pts = tuple((round(p[0], 4), round(p[1], 4)) for p in curve[1])
        return ("poly",) + min(pts, pts[::-1])
    return (kind,) + tuple(round(v, 4) if isinstance(v, float) else tuple(round(x, 4) for x in v) for v in curve[1:])


# -- bend notes table -------------------------------------------------------------------------------------------------------


def bend_rows(source: ModelSource) -> list[list[str]]:
    """Bend table rows without the header: tag, direction, angle, inside radius, bend allowance."""
    try:
        flat = flat_pattern_of(source)
    except KernelError:
        return []
    return [
        [tag, "上" if b.direction == "up" else "下", f"{b.angle:.4g}°", f"R{b.inner_radius:.4g}", f"{b.allowance:.3f}"]
        for tag, b in _ordered_bends(flat)
    ]


def bend_table(source: ModelSource) -> list[list[str]]:
    """The bend notes table as text rows, header first; two final rows give the thickness, K-factor and the pattern size."""
    rows = [[h for h, _w in BEND_COLUMNS]] + bend_rows(source)
    try:
        flat = flat_pattern_of(source)
    except KernelError:
        return rows
    length, width = flat.bounding_box
    rows.append(["板厚", f"{flat.thickness:.4g}", "K", f"{flat.k_factor:.3g}", ""])
    rows.append(["展開", f"{length:.2f}", "x", f"{width:.2f}", "mm"])
    return rows


# -- command ---------------------------------------------------------------------------------------------------------------


def add_flat_view(document: "Document", drawing: dict[str, Any], params: dict) -> dict[str, Any]:
    """Add a flat pattern view (and the bend table) to a sheet."""
    from shincad.drawing.render import TITLE_HEIGHT, border_rect

    source = source_for(drawing)
    if source.shape is None:
        raise CommandError(source.error or "這份工程圖沒有指定零件或組合件")
    try:
        flat = flat_pattern_of(source)
    except KernelError as exc:
        raise CommandError(str(exc)) from None
    if params.get("sheet_id"):
        sheet = next((s for s in drawing["sheets"] if s["id"] == params["sheet_id"]), None)
        if sheet is None:
            raise CommandError(f"找不到圖頁 {params['sheet_id']!r}")
    else:
        sheet = drawing["sheets"][0]
    length, width = flat.bounding_box
    bx0, by0, bx1, by1 = border_rect(sheet)
    with_table = bool(params.get("with_bend_table", True))
    area = (bx0 + 15.0, by0 + TITLE_HEIGHT + 20.0, bx1 - 15.0, by1 - 15.0)
    if params.get("scale") is not None:
        try:
            scale = parse_scale(params["scale"])
        except ValueError as exc:
            raise CommandError(str(exc)) from None
    else:
        avail_w = area[2] - area[0] - (sum(w for _h, w in BEND_COLUMNS) + 10.0 if with_table else 0.0)
        avail_h = area[3] - area[1]
        scale = next((s for s in STANDARD_SCALES if length * s <= avail_w and width * s <= avail_h), STANDARD_SCALES[-1])
        scale = min(scale, 1.0)
    view = {
        "id": document.new_id("view"), "sheet": sheet["id"], "kind": "flat", "name": "平板型式", "orientation": "top",
        "position": [0.0, 0.0], "scale": scale, "display": "hidden_removed", "tangent": False,
    }
    if params.get("position") is not None:
        pos = params["position"]
        view["position"] = [float(pos[0]), float(pos[1])]
    else:
        left = area[0] + (length * scale) / 2 + 5.0
        view["position"] = [max(left, (area[0] + area[2]) / 2 - (sum(w for _h, w in BEND_COLUMNS) / 2 if with_table else 0.0)), (area[1] + area[3]) / 2]
    collection(drawing, "views").append(view)
    out: dict[str, Any] = {
        "view_id": view["id"], "sheet_id": sheet["id"], "scale": format_scale(view_scale(drawing, view)),
        "bends": len(flat.bends), "size": [round(length, 4), round(width, 4)],
    }
    if with_table:
        table = {
            "id": document.new_id("table"), "sheet": sheet["id"], "kind": "bend", "view": view["id"],
            "pos": [bx1, by0 + TITLE_HEIGHT], "anchor": "br",
        }
        collection(drawing, "tables").append(table)
        out["table_id"] = table["id"]
    return out
