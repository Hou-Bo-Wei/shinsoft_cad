"""DXF export of a drawing sheet (R2000, millimetres, paper scale 1:1) with one layer per kind of content."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from shincad.drawing.prims import LAYERS, Prim, SheetRender
from shincad.drawing.render import render_sheet

__all__ = ["export_dxf", "write_dxf"]

_LINETYPES = {"continuous": "CONTINUOUS", "dashed": "DASHED", "center": "CENTER"}
_LINEWEIGHTS = (0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100, 106, 120, 140, 158, 200, 211)
_ANCHORS = {
    "bl": "BOTTOM_LEFT", "bc": "BOTTOM_CENTER", "br": "BOTTOM_RIGHT",
    "ml": "MIDDLE_LEFT", "mc": "MIDDLE_CENTER", "mr": "MIDDLE_RIGHT",
    "tl": "TOP_LEFT", "tc": "TOP_CENTER", "tr": "TOP_RIGHT",
}


def _weight(width: float) -> int:
    target = width * 100.0
    return min(_LINEWEIGHTS, key=lambda w: abs(w - target))


def write_dxf(render: SheetRender, path: str | Path) -> tuple[Path, dict[str, int]]:
    """Write the primitives of one rendered sheet; returns the file and the number of entities per layer."""
    import ezdxf
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new("R2000", setup=True)
    doc.units = ezdxf.units.MM
    doc.styles.add("SHINCAD", font="simsun.ttc")
    for name, (_label, color) in LAYERS.items():
        doc.layers.add(name, color=color)
    msp = doc.modelspace()
    counts: dict[str, int] = {name: 0 for name in LAYERS}

    def attribs(prim: Prim) -> dict[str, Any]:
        out: dict[str, Any] = {"layer": prim.layer, "lineweight": _weight(prim.width)}
        if prim.style != "continuous":
            out["linetype"] = _LINETYPES[prim.style]
        return out

    for prim in render.prims:
        kind = prim.kind
        if kind == "line":
            msp.add_line(prim.pts[0], prim.pts[1], dxfattribs=attribs(prim))
        elif kind == "poly":
            msp.add_lwpolyline(list(prim.pts), close=prim.closed, dxfattribs=attribs(prim))
        elif kind == "circle":
            msp.add_circle(prim.pts[0], prim.r, dxfattribs=attribs(prim))
        elif kind == "arc":
            end = prim.a1 if abs(prim.a1 - prim.a0) > 1e-9 else prim.a0 + 360.0
            msp.add_arc(prim.pts[0], prim.r, prim.a0, end, dxfattribs=attribs(prim))
        elif kind == "solid":
            a, b, c = prim.pts[:3]
            msp.add_solid([a, b, c, c], dxfattribs={"layer": prim.layer})
        elif kind == "text":
            if not prim.text:
                continue
            entity = msp.add_text(prim.text, height=prim.height, dxfattribs={"layer": prim.layer, "style": "SHINCAD", "rotation": prim.rotation})
            entity.set_placement(prim.pts[0], align=getattr(TextEntityAlignment, _ANCHORS[prim.anchor]))
        else:
            continue
        counts[prim.layer] = counts.get(prim.layer, 0) + 1
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(target)
    return target, counts


def export_dxf(drawing: dict[str, Any], path: str | Path, sheet_id: str | None = None) -> tuple[Path, dict[str, int]]:
    """Render ``sheet_id`` (default: the first sheet) and write it to ``path``."""
    render = render_sheet(drawing, sheet_id)
    return write_dxf(render, path)
