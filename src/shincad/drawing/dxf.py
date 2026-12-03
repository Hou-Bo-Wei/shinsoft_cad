"""DXF export of a drawing sheet (R2000, millimetres, paper scale 1:1) with one layer per kind of content."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from shincad.drawing.prims import LAYERS, DimEntity, Prim, SheetRender
from shincad.drawing.render import render_sheet

__all__ = ["export_dxf", "write_dxf"]

_LINETYPES = {"continuous": "CONTINUOUS", "dashed": "DASHED", "center": "CENTER"}
_LINEWEIGHTS = (0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100, 106, 120, 140, 158, 200, 211)
_ANCHORS = {
    "bl": "BOTTOM_LEFT", "bc": "BOTTOM_CENTER", "br": "BOTTOM_RIGHT",
    "ml": "MIDDLE_LEFT", "mc": "MIDDLE_CENTER", "mr": "MIDDLE_RIGHT",
    "tl": "TOP_LEFT", "tc": "TOP_CENTER", "tr": "TOP_RIGHT",
}


def nearest_aci(color: str) -> int:
    """The AutoCAD colour index closest to ``#rrggbb`` (indices 1..255)."""
    from ezdxf.colors import DXF_DEFAULT_COLORS

    r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)

    def distance(index: int) -> int:
        rgb = DXF_DEFAULT_COLORS[index]
        return (r - (rgb >> 16 & 255)) ** 2 + (g - (rgb >> 8 & 255)) ** 2 + (b - (rgb & 255)) ** 2

    return min(range(1, 256), key=distance)


def _weight(width: float) -> int:
    target = width * 100.0
    return min(_LINEWEIGHTS, key=lambda w: abs(w - target))


#: The dimension style the DIMENSION entities use: the look of our own drawn dimensions (3.5 mm text above the line, 3 mm arrows).
DIMSTYLE = "SHINCAD"
_DIMSTYLE = {
    "dimtxt": 3.5, "dimasz": 3.0, "dimexo": 1.0, "dimexe": 2.0, "dimgap": 0.8, "dimtad": 1, "dimtih": 0, "dimtoh": 0,
    "dimzin": 8, "dimdec": 2, "dimadec": 2, "dimtxsty": "SHINCAD", "dimscale": 1.0,
}


def _add_dimension(msp: Any, entity: DimEntity) -> None:
    """One DIMENSION entity (rendered, so viewers without the dimension engine show its block) or a callout."""
    attribs = {"layer": entity.layer}
    override = {"dimlfac": 1.0 / entity.scale} if entity.kind != "angular" and entity.scale > 0 else {}
    common = {"dimstyle": DIMSTYLE, "override": override, "text": entity.text, "dxfattribs": attribs}
    if entity.kind == "linear":
        msp.add_linear_dim(base=entity.base, p1=entity.pts[0], p2=entity.pts[1], angle=entity.angle, **common).render()
    elif entity.kind == "aligned":
        msp.add_aligned_dim(p1=entity.pts[0], p2=entity.pts[1], distance=entity.offset, **common).render()
    elif entity.kind == "diameter":
        msp.add_diameter_dim(center=entity.pts[0], radius=entity.radius, angle=entity.angle, **common).render()
    elif entity.kind == "radius":
        msp.add_radius_dim(center=entity.pts[0], radius=entity.radius, angle=entity.angle, **common).render()
    elif entity.kind == "angular":
        msp.add_angular_dim_3p(base=entity.base, center=entity.pts[0], p1=entity.pts[1], p2=entity.pts[2], **common).render()
    elif entity.kind == "callout":
        tip, place, end = entity.pts
        msp.add_leader([tip, place, end], dimstyle=DIMSTYLE, dxfattribs=attribs)
        mtext = msp.add_mtext(
            "\\P".join(entity.lines),
            dxfattribs={**attribs, "style": "SHINCAD", "char_height": 3.5, "attachment_point": 8, "insert": ((place[0] + end[0]) / 2, place[1] + 1.2)},
        )
        mtext.dxf.width = max(abs(end[0] - place[0]), 1.0)


def _add_image(doc: Any, msp: Any, prim: Prim, render: SheetRender, folder: Path) -> None:
    """An IMAGE entity for a sheet-format picture; the file is written next to the DXF (``<name>_<key>.<ext>``)."""
    from shincad.drawing.sheet_format import image_pixel_size

    entry = render.images.get(prim.text)
    if entry is None:
        return
    data, name = entry
    size = image_pixel_size(data)
    if size is None:
        return
    folder.mkdir(parents=True, exist_ok=True)
    suffix = Path(name).suffix.lower() or ".png"
    file_name = f"logo_{prim.text.replace(':', '_')}{suffix}"
    (folder / file_name).write_bytes(data)
    definition = doc.add_image_def(filename=file_name, size_in_pixel=size)
    (x0, y0), (x1, y1) = prim.pts
    msp.add_image(definition, insert=(x0, y0), size_in_units=(abs(x1 - x0), abs(y1 - y0)), rotation=0, dxfattribs={"layer": prim.layer})


def write_dxf(render: SheetRender, path: str | Path) -> tuple[Path, dict[str, int]]:
    """Write the primitives of one rendered sheet; returns the file and the number of entities per layer."""
    import ezdxf
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new("R2000", setup=True)
    doc.units = ezdxf.units.MM
    doc.styles.add("SHINCAD", font="simsun.ttc")
    doc.dimstyles.new(DIMSTYLE, dxfattribs=_DIMSTYLE)
    for name, (_label, color) in LAYERS.items():
        doc.layers.add(name, color=color)
    for name, layer in render.layers.items():  # 圖層: the user's layers with their colour, line type and print flag
        entry = doc.layers.add(name, color=nearest_aci(layer.get("color", "#000000")), linetype=_LINETYPES.get(layer.get("linetype", "continuous"), "CONTINUOUS"))
        if not layer.get("print", True):
            entry.dxf.plot = 0
        if not layer.get("visible", True):
            entry.off()
    target = Path(path)
    target_dir = target.parent
    msp = doc.modelspace()
    counts: dict[str, int] = {name: 0 for name in LAYERS}
    counts.update({name: 0 for name in render.layers})

    def attribs(prim: Prim) -> dict[str, Any]:
        out: dict[str, Any] = {"layer": prim.layer, "lineweight": _weight(prim.width)}
        if prim.style != "continuous":
            out["linetype"] = _LINETYPES[prim.style]
        return out

    dim_owners = {e.owner for e in render.dim_entities}  # drawn as DIMENSION entities below, not as loose lines
    for entity in render.dim_entities:
        _add_dimension(msp, entity)
        counts[entity.layer] = counts.get(entity.layer, 0) + 1
    for prim in render.prims:
        if prim.owner in dim_owners:
            continue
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
        elif kind == "fill":  # 塗彩: one SOLID per triangle in the nearest grey of the AutoCAD palette
            grey = 250 + min(5, int(sum(int(prim.text[i:i + 2], 16) for i in (1, 3, 5)) / 3 / 255 * 6))
            for i in range(0, len(prim.pts) - 2, 3):
                a, b, c = prim.pts[i:i + 3]
                msp.add_solid([a, b, c, c], dxfattribs={"layer": prim.layer, "color": grey})
        elif kind == "image":
            _add_image(doc, msp, prim, render, target_dir)
        elif kind == "text":
            if not prim.text:
                continue
            entity = msp.add_text(prim.text, height=prim.height, dxfattribs={"layer": prim.layer, "style": "SHINCAD", "rotation": prim.rotation})
            entity.set_placement(prim.pts[0], align=getattr(TextEntityAlignment, _ANCHORS[prim.anchor]))
        else:
            continue
        counts[prim.layer] = counts.get(prim.layer, 0) + 1
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(target)
    return target, counts


def export_dxf(drawing: dict[str, Any], path: str | Path, sheet_id: str | None = None) -> tuple[Path, dict[str, int]]:
    """Render ``sheet_id`` (default: the first sheet) and write it to ``path``."""
    render = render_sheet(drawing, sheet_id)
    return write_dxf(render, path)
