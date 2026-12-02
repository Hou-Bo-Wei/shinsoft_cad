"""The flattened wire harness of an assembly as a drawing view, with its wire list table."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from shincad.assembly.routing_outputs import flatten_layout, wire_rows
from shincad.assembly.routing_solve import solve_routing
from shincad.core.commands import CommandError
from shincad.drawing.model import STANDARD_SCALES, collection, format_scale, parse_scale, view_scale
from shincad.drawing.render import ROW_HEIGHT, TITLE_HEIGHT, border_rect
from shincad.drawing.source import ModelSource, source_for
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Frame

if TYPE_CHECKING:
    from shincad.core.document import Document
    from shincad.drawing.views import ViewGeometry

__all__ = ["WIRE_COLUMNS", "add_harness", "flat_harness", "wire_table"]

#: (header, width mm)
WIRE_COLUMNS = (("編號", 16.0), ("規格", 24.0), ("顏色", 16.0), ("從", 42.0), ("至", 42.0), ("長度 mm", 20.0))
_NODE_RADIUS = 1.5


def flat_harness(source: ModelSource, frame: Frame, origin: Any) -> "ViewGeometry":
    """The harness laid flat: one line per branch at its true length, lengths and wire numbers as labels."""
    from shincad.drawing.views import ViewGeometry

    assembly = source.assembly
    if assembly is None:
        raise KernelError("只有組合件工程圖可以攤平佈線")
    result = solve_routing(assembly)
    positions, branches = flatten_layout(assembly, result)
    if not branches:
        raise KernelError("組合件沒有可攤平的佈線（請先在組合件建立佈線）")
    xs = [float(p[0]) for p in positions.values()]
    ys = [float(p[1]) for p in positions.values()]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

    def at(p) -> tuple[float, float]:  # type: ignore[no-untyped-def]
        return (float(p[0]) - cx, float(p[1]) - cy)

    geometry = ViewGeometry(frame, origin)
    for branch in branches:
        a, b = at(positions[branch.a]), at(positions[branch.b])
        geometry.visible.append(("line", a, b))
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if angle > 90 or angle < -90:
            angle += 180
        label = f"{branch.length:.1f}" + (f" [{', '.join(branch.wires)}]" if branch.wires else "")
        geometry.labels.append((mid, label, angle))
    for key, pos in positions.items():
        geometry.visible.append(("circle", at(pos), _NODE_RADIUS))
        name = result.labels.get(key, "")
        if key[0] == "cp" and name:
            x, y = at(pos)
            geometry.labels.append(((x + 6.0, y + 3.0), name, 0.0))
    return geometry


def wire_table(source: ModelSource) -> list[list[str]]:
    """Wire list as text rows, header first (編號 規格 顏色 從 至 長度)."""
    rows = [[h for h, _w in WIRE_COLUMNS]]
    if source.assembly is None:
        return rows
    result = solve_routing(source.assembly)
    for r in wire_rows(source.assembly, result):
        rows.append([
            r["number"], r["spec"], r["color"], f"{r['from_component']}.{r['from_pin']}", f"{r['to_component']}.{r['to_pin']}",
            "" if r["length"] is None else f"{r['length']:.1f}",
        ])
    return rows


def add_harness(document: "Document", drawing: dict[str, Any], params: dict) -> dict[str, Any]:
    """Add the flattened harness view (and the wire list table) to a new or an existing sheet."""
    source = source_for(drawing)
    if source.assembly is None:
        raise CommandError(source.error or "只有組合件工程圖可以攤平佈線")
    result = solve_routing(source.assembly)
    positions, branches = flatten_layout(source.assembly, result)
    if not branches:
        raise CommandError("組合件沒有可攤平的佈線（請先在組合件建立佈線）")
    if params.get("new_sheet", True):
        last = drawing["sheets"][-1]
        sheet = {"id": document.new_id("sheet"), "name": "攤平佈線", "size": last["size"], "orientation": "landscape", "scale": 1.0}
        drawing["sheets"].append(sheet)
    else:
        sheet = next((s for s in drawing["sheets"] if s["id"] == params.get("sheet_id")), drawing["sheets"][0])
    xs = [float(p[0]) for p in positions.values()]
    ys = [float(p[1]) for p in positions.values()]
    width, height = max(xs) - min(xs) + 40.0, max(ys) - min(ys) + 40.0
    bx0, by0, bx1, by1 = border_rect(sheet)
    with_table = bool(params.get("with_wire_list", True))
    table_h = len(wire_table(source)) * ROW_HEIGHT if with_table else 0.0
    bottom = by0 + (TITLE_HEIGHT + table_h if with_table else TITLE_HEIGHT) + 10.0
    area = (bx0 + 15.0, bottom, bx1 - 15.0, by1 - 15.0)
    if params.get("scale") is not None:
        try:
            scale = parse_scale(params["scale"])
        except ValueError as exc:
            raise CommandError(str(exc)) from None
    else:
        scale = next((s for s in STANDARD_SCALES if width * s <= area[2] - area[0] and height * s <= area[3] - area[1]), STANDARD_SCALES[-1])
        scale = min(scale, 1.0)
    sheet["scale"] = scale
    view = {
        "id": document.new_id("view"), "sheet": sheet["id"], "kind": "harness", "name": "攤平佈線",
        "position": [(area[0] + area[2]) / 2, (area[1] + area[3]) / 2], "scale": None, "display": "hidden_removed", "tangent": False,
    }
    collection(drawing, "views").append(view)
    out = {"view_id": view["id"], "sheet_id": sheet["id"], "scale": format_scale(view_scale(drawing, view))}
    if with_table:
        table = {"id": document.new_id("table"), "sheet": sheet["id"], "kind": "wire_list", "pos": [bx1, by0 + TITLE_HEIGHT], "anchor": "br"}
        collection(drawing, "tables").append(table)
        out["table_id"] = table["id"]
    return out
