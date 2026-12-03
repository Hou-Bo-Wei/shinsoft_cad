"""DXF export of a sheet-metal flat pattern (平板型式): outline layer, bend lines and bend notes."""

from __future__ import annotations

import math
from pathlib import Path

import cadquery as cq

from shincad.core.sheetmetal_features import SheetMetalError

__all__ = ["BEND_LAYER", "FORMING_LAYER", "NOTE_LAYER", "OUTLINE_LAYER", "export_flat_pattern_dxf"]

OUTLINE_LAYER = "OUTLINE"
BEND_LAYER = "BEND"
NOTE_LAYER = "BEND_NOTES"
FORMING_LAYER = "FORMING"
_CURVE_SAMPLES = 32


def _arc_angles(edge: cq.Edge) -> tuple[tuple[float, float], float, float, float]:
    """Centre, radius and (start, end) angles in degrees, counter-clockwise from start to end."""
    centre = edge.arcCenter()
    radius = edge.radius()
    start, middle, end = edge.positionAt(0.0), edge.positionAt(0.5), edge.positionAt(1.0)

    def angle(p: cq.Vector) -> float:
        return math.degrees(math.atan2(p.y - centre.y, p.x - centre.x))

    a0, a1 = angle(start), angle(end)
    cross = (start.x - centre.x) * (middle.y - centre.y) - (start.y - centre.y) * (middle.x - centre.x)
    if cross < 0:  # the edge runs clockwise: the counter-clockwise arc goes from its end to its start
        a0, a1 = a1, a0
    return (centre.x, centre.y), radius, a0 % 360.0, a1 % 360.0


def _add_edge(modelspace, edge: cq.Edge, dx: float, dy: float) -> int:  # type: ignore[no-untyped-def]
    attribs = {"layer": OUTLINE_LAYER}
    kind = edge.geomType()
    if kind == "LINE":
        a, b = edge.startPoint(), edge.endPoint()
        modelspace.add_line((a.x + dx, a.y + dy), (b.x + dx, b.y + dy), dxfattribs=attribs)
        return 1
    if kind == "CIRCLE":
        (cx, cy), radius, a0, a1 = _arc_angles(edge)
        if edge.IsClosed():
            modelspace.add_circle((cx + dx, cy + dy), radius, dxfattribs=attribs)
        else:
            modelspace.add_arc((cx + dx, cy + dy), radius, a0, a1, dxfattribs=attribs)
        return 1
    points = [edge.positionAt(i / _CURVE_SAMPLES) for i in range(_CURVE_SAMPLES + 1)]
    modelspace.add_lwpolyline([(p.x + dx, p.y + dy) for p in points], dxfattribs=attribs)
    return 1


def export_flat_pattern_dxf(flat, path: str | Path, *, note_height: float | None = None) -> dict:  # type: ignore[no-untyped-def]
    """Write ``flat`` (a ``kernel.sheetmetal.FlatPattern``) to a DXF file; returns a summary.

    Layers: ``OUTLINE`` (outer contour and holes, lines/arcs/circles), ``BEND`` (one line per bend at the
    middle of its strip, dashed) and ``BEND_NOTES`` (text such as 「上 90° R1」 on each bend line). The
    pattern is shifted so that its lower-left corner is at the origin; units are mm.
    """
    import ezdxf
    from ezdxf import units
    from ezdxf.enums import TextEntityAlignment

    boxes = [face.BoundingBox() for face in flat.outline]
    if not boxes:
        raise SheetMetalError("展平圖樣是空的，沒有東西可以輸出")
    dx = -min(b.xmin for b in boxes)
    dy = -min(b.ymin for b in boxes)
    doc = ezdxf.new("R2010", setup=True)
    doc.units = units.MM
    doc.layers.add(OUTLINE_LAYER, color=7)
    doc.layers.add(BEND_LAYER, color=1, linetype="DASHED")
    doc.layers.add(NOTE_LAYER, color=3)
    doc.layers.add(FORMING_LAYER, color=5)
    modelspace = doc.modelspace()
    outline_entities = 0
    for face in flat.outline:
        for wire in [face.outerWire(), *face.innerWires()]:
            for edge in wire.Edges():
                outline_entities += _add_edge(modelspace, edge, dx, dy)
    length, width = flat.bounding_box
    height = note_height if note_height is not None else max(1.0, min(5.0, min(length, width) / 20.0))
    for bend in flat.bends:
        (x0, y0), (x1, y1) = bend.start, bend.end
        modelspace.add_line((x0 + dx, y0 + dy), (x1 + dx, y1 + dy), dxfattribs={"layer": BEND_LAYER})
        angle = math.degrees(math.atan2(y1 - y0, x1 - x0))
        if angle > 90 or angle <= -90:
            angle += 180.0
        text = modelspace.add_text(
            bend.note, height=height, rotation=angle, dxfattribs={"layer": NOTE_LAYER}
        )
        text.set_placement(
            ((x0 + x1) / 2.0 + dx, (y0 + y1) / 2.0 + dy), align=TextEntityAlignment.BOTTOM_CENTER
        )
    # forming tools (成形工具): footprint outline, centre cross and name; the sheet around them is not formed
    for mark in getattr(flat, "marks", []):
        modelspace.add_lwpolyline(
            [(x + dx, y + dy) for x, y in mark.outline], close=True, dxfattribs={"layer": FORMING_LAYER}
        )
        xs, ys = [p[0] for p in mark.outline], [p[1] for p in mark.outline]
        arm = max(max(xs) - min(xs), max(ys) - min(ys)) * 0.35
        cx, cy = mark.center
        modelspace.add_line((cx - arm + dx, cy + dy), (cx + arm + dx, cy + dy), dxfattribs={"layer": FORMING_LAYER})
        modelspace.add_line((cx + dx, cy - arm + dy), (cx + dx, cy + arm + dy), dxfattribs={"layer": FORMING_LAYER})
        text = modelspace.add_text(mark.label, height=height * 0.8, dxfattribs={"layer": FORMING_LAYER})
        text.set_placement((cx + dx, max(ys) + height * 0.4 + dy), align=TextEntityAlignment.BOTTOM_CENTER)
    target = Path(path)
    try:
        doc.saveas(str(target))
    except OSError as exc:
        raise SheetMetalError(f"無法寫入 DXF 檔 {target}：{exc}") from None
    return {
        "path": str(target),
        "outline_entities": outline_entities,
        "bends": len(flat.bends),
        "forming_marks": len(getattr(flat, "marks", [])),
        "length": length,
        "width": width,
    }
