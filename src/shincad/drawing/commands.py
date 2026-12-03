"""Drawing commands (undoable, schema-validated, shared by the drawing window and the AI assistant).

They work on a document that holds a drawing (``Document.drawing_data``, see ``shincad.drawing.model``).
Views refer to the model by orientation only; geometry is computed (and cached) by ``shincad.drawing.views``.
"""

from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.drawing import geom2d
from shincad.drawing.annotate import measure
from shincad.drawing.model import (
    DIM_TYPES,
    DISPLAY_MODES,
    ORIENTATIONS,
    ORIENTATION_LABELS,
    SHEET_SIZES,
    STANDARD_SCALES,
    TITLE_FIELDS,
    collection,
    format_scale,
    get_drawing,
    item_by_id,
    next_letter,
    orientation_frame,
    parse_scale,
    projected_frame,
    resolve_frame,
    aux_directions,
    section_arrow,
    sheet_dimensions,
    view_scale,
)
from shincad.drawing.anchors import Dangling, attach_circle, attach_edges, attach_length, attach_points, resolve_attach
from shincad.drawing.model_items import auto_placement, model_dimensions, ref_key
from shincad.drawing.resolve import _shifted as shifted_placement
from shincad.drawing.render import MARGIN_LEFT, MARGIN_OTHER, TITLE_HEIGHT, border_rect
from shincad.drawing.source import ModelSource, source_for
from shincad.drawing.views import compute_view, view_extent, view_source

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]

GAP = 25.0  # paper mm between neighbouring views
_VEC2 = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}


# ---------------------------------------------------------------------------
# helpers


def _drawing(document: "Document") -> dict[str, Any]:
    try:
        return get_drawing(document)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _lookup(drawing: dict[str, Any], name: str, item_id: str) -> dict[str, Any]:
    try:
        return item_by_id(drawing, name, item_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _sheet(drawing: dict[str, Any], sheet_id: str | None) -> dict[str, Any]:
    return _lookup(drawing, "sheets", sheet_id) if sheet_id else drawing["sheets"][0]


def _point(value: Any, what: str) -> list[float]:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value)
    ):
        raise CommandError(f"{what}必須是 [x, y] 兩個數字")
    return [float(value[0]), float(value[1])]


def _source(drawing: dict[str, Any], *, need_shape: bool = True) -> ModelSource:
    source = source_for(drawing)
    if need_shape and source.shape is None:
        raise CommandError(source.error or "這份工程圖沒有指定零件或組合件")
    return source


def _scale_value(value: Any) -> float:
    try:
        return parse_scale(value)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _new_view(document: "Document", drawing: dict[str, Any], sheet: dict[str, Any], kind: str, **fields: Any) -> dict[str, Any]:
    view = {
        "id": document.new_id("view"),
        "sheet": sheet["id"],
        "kind": kind,
        "name": "",
        "position": [0.0, 0.0],
        "scale": None,
        "display": "hidden_removed",
        "tangent": False,
        **fields,
    }
    collection(drawing, "views").append(view)
    return view


def _children(drawing: dict[str, Any], view_id: str) -> list[dict[str, Any]]:
    return [v for v in drawing["views"] if v.get("parent") == view_id]


def _extent_paper(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> tuple[float, float]:
    w, h = view_extent(view_source(drawing, view, source), resolve_frame(drawing, view))
    s = view_scale(drawing, view)
    return (w * s, h * s)


def _free_area(sheet: dict[str, Any]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = border_rect(sheet)
    return (x0 + 10.0, y0 + TITLE_HEIGHT + 10.0, x1 - 10.0, y1 - 10.0)


def _enforce_alignment(drawing: dict[str, Any], view: dict[str, Any]) -> None:
    """Keep a projected / section view aligned with its parent (and follow the parent's moves down the tree)."""
    kind = view.get("kind")
    parent = None
    if kind in ("projected", "section", "auxiliary") and view.get("parent"):
        parent = _lookup(drawing, "views", view["parent"])
    if parent is not None:
        px, py = parent["position"]
        x, y = view["position"]
        if kind == "projected":
            if view["direction"] in ("up", "down"):
                x = px
            else:
                y = py
        else:
            a = section_arrow(view["section"]) if kind == "section" else aux_directions(view["aux"])[1]
            t = (x - px) * a[0] + (y - py) * a[1]
            x, y = px + a[0] * t, py + a[1] * t
        view["position"] = [x, y]
    for child in _children(drawing, view["id"]):
        _enforce_alignment(drawing, child)


def _recentre_auxiliary(drawing: dict[str, Any], view: dict[str, Any]) -> None:
    """Put an auxiliary view on the side of its parent that its ``flip`` says (after the user flipped it)."""
    parent = _lookup(drawing, "views", view["parent"])
    source = source_for(drawing)
    p = aux_directions(view["aux"])[1]
    if source.shape is not None:
        pw, ph = _extent_paper(drawing, parent, source)
        aw, ah = _extent_paper(drawing, view, source)
        reach = abs(p[0]) * (pw / 2 + aw / 2) + abs(p[1]) * (ph / 2 + ah / 2) + GAP
    else:
        reach = 60.0
    px, py = parent["position"]
    view["position"] = [px + p[0] * reach, py + p[1] * reach]
    _enforce_alignment(drawing, view)


def _remove_views(drawing: dict[str, Any], view_id: str) -> list[str]:
    """Delete a view, its descendants and everything attached to them; returns the removed view ids."""
    ids = [view_id]
    for child in _children(drawing, view_id):
        ids.extend(_remove_views(drawing, child["id"]))
    drawing["views"] = [v for v in drawing["views"] if v["id"] != view_id]
    for key in ("dimensions", "marks", "balloons", "annotations", "tables", "sketch_items"):
        drawing[key] = [item for item in drawing.get(key, []) if item.get("view") != view_id]
    return ids


# ---------------------------------------------------------------------------
# drawing and sheets


def _cmd_drawing_info(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    source = source_for(drawing)
    return {
        "model": {**drawing.get("model", {}), "error": source.error},
        "projection": drawing.get("projection", "first"),
        "title": dict(drawing.get("title", {})),
        "sheets": [
            {"id": s["id"], "name": s["name"], "size": s["size"], "orientation": s["orientation"], "scale": format_scale(s["scale"])}
            for s in drawing["sheets"]
        ],
        "views": [
            {
                "id": v["id"], "sheet": v["sheet"], "kind": v["kind"], "name": v.get("name", ""),
                "orientation": v.get("orientation"), "parent": v.get("parent"), "position": v["position"],
                "scale": format_scale(view_scale(drawing, v)), "display": v.get("display"),
            }
            for v in drawing["views"]
        ],
        "dimensions": [{"id": d["id"], "view": d["view"], "type": d["type"], "source": d.get("source", "manual")} for d in drawing["dimensions"]],
        "notes": [{"id": n["id"], "text": n["text"]} for n in drawing["notes"]],
        "annotations": [{"id": a["id"], "view": a.get("view"), "kind": a.get("kind")} for a in drawing.get("annotations", [])],
        "tables": [{"id": t["id"], "kind": t["kind"], "sheet": t["sheet"]} for t in drawing["tables"]],
        "layers": [{"name": layer["name"], "color": layer.get("color"), "linetype": layer.get("linetype"), "visible": layer.get("visible", True), "print": layer.get("print", True)} for layer in drawing.get("layers", [])],
        "sketch_items": [{"id": i["id"], "kind": i["kind"], "view": i.get("view"), "sheet": i.get("sheet")} for i in drawing.get("sketch_items", [])],
        "sheet_formats": {s["id"]: (s["format"].get("name", "自訂") if s.get("format") else None) for s in drawing["sheets"]},
    }


def _cmd_drawing_properties(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    if params.get("projection") is not None:
        drawing["projection"] = params["projection"]
    title = drawing.setdefault("title", {})
    for key in TITLE_FIELDS:
        if params.get(key) is not None:
            title[key] = str(params[key])
    return {"projection": drawing["projection"], "title": dict(title)}


def _cmd_sheet_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    last = drawing["sheets"][-1]
    sheet = {
        "id": document.new_id("sheet"),
        "name": params.get("name") or f"圖頁{len(drawing['sheets']) + 1}",
        "size": params.get("size", last["size"]),
        "orientation": params.get("orientation", last["orientation"]),
        "scale": _scale_value(params["scale"]) if params.get("scale") is not None else float(last["scale"]),
    }
    drawing["sheets"].append(sheet)
    return {"sheet_id": sheet["id"]}


def _cmd_sheet_edit(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    sheet = _lookup(drawing, "sheets", params["sheet_id"])
    for key in ("name", "size", "orientation"):
        if params.get(key) is not None:
            sheet[key] = params[key]
    if params.get("scale") is not None:
        sheet["scale"] = _scale_value(params["scale"])
    return {"sheet_id": sheet["id"]}


def _cmd_sheet_delete(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    sheet = _lookup(drawing, "sheets", params["sheet_id"])
    if len(drawing["sheets"]) == 1:
        raise CommandError("工程圖至少要有一張圖頁")
    for view in [v for v in drawing["views"] if v["sheet"] == sheet["id"]]:
        if any(v["id"] == view["id"] for v in drawing["views"]):
            _remove_views(drawing, view["id"])
    drawing["notes"] = [n for n in drawing["notes"] if n.get("sheet") != sheet["id"]]
    drawing["tables"] = [t for t in drawing["tables"] if t.get("sheet") != sheet["id"]]
    drawing["sketch_items"] = [i for i in drawing.get("sketch_items", []) if i.get("sheet") != sheet["id"]]
    drawing["sheets"].remove(sheet)
    return {}


# ---------------------------------------------------------------------------
# views


def _check_exploded(drawing: dict[str, Any], params: dict, fields: dict[str, Any]) -> None:
    """Copy the 「以爆炸狀態顯示」 option into a new model view's fields (assembly drawings only)."""
    if not params.get("exploded"):
        return
    if _source(drawing, need_shape=False).assembly is None:
        raise CommandError("只有組合件工程圖可以用爆炸狀態顯示")
    fields["exploded"] = True


def _cmd_view_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    sheet = _sheet(drawing, params.get("sheet_id"))
    source = _source(drawing)
    fields: dict[str, Any] = {
        "orientation": params["orientation"],
        "name": params.get("name") or ORIENTATION_LABELS[params["orientation"]],
        "display": params.get("display", "hidden_removed"),
        "tangent": bool(params.get("tangent", False)),
    }
    for key in ("tangent_style", "threads"):  # Wave AL: per-view display options (only stored when given)
        if params.get(key) is not None:
            fields[key] = params[key]
    if params.get("scale") is not None:
        fields["scale"] = _scale_value(params["scale"])
    _check_exploded(drawing, params, fields)
    view = _new_view(document, drawing, sheet, "model", **fields)
    if params.get("position") is not None:
        view["position"] = _point(params["position"], "position")
    else:
        x0, y0, x1, y1 = _free_area(sheet)
        view["position"] = [(x0 + x1) / 2, (y0 + y1) / 2]
    return {"view_id": view["id"], "scale": format_scale(view_scale(drawing, view))}


def _fit_scale(drawing: dict[str, Any], source: ModelSource, sheet: dict[str, Any], with_iso: bool) -> float:
    first = drawing.get("projection", "first") == "first"
    frames = {name: orientation_frame(name) for name in ("front", "top", "right", "iso")}
    fw, fh = view_extent(source, frames["front"])
    tw, th = view_extent(source, frames["top"])
    rw, rh = view_extent(source, frames["right"])
    iw, ih = view_extent(source, frames["iso"])
    x0, y0, x1, y1 = _free_area(sheet)
    avail_w, avail_h = x1 - x0, y1 - y0
    del first
    for scale in STANDARD_SCALES:
        cluster_w = (fw + rw) * scale + GAP
        cluster_h = (fh + th) * scale + GAP
        total_w = cluster_w + (GAP + iw * scale if with_iso else 0.0)
        total_h = max(cluster_h, ih * scale if with_iso else 0.0)
        if total_w <= avail_w and total_h <= avail_h:
            return scale
    return STANDARD_SCALES[-1]


def _cmd_view_standard_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    sheet = _sheet(drawing, params.get("sheet_id"))
    source = _source(drawing)
    with_iso = bool(params.get("with_iso", True))
    scale = _scale_value(params["scale"]) if params.get("scale") is not None else _fit_scale(drawing, source, sheet, with_iso)
    sheet["scale"] = scale
    first = drawing.get("projection", "first") == "first"
    display = params.get("display", "hidden_removed")
    flags: dict[str, Any] = {}
    _check_exploded(drawing, params, flags)
    front = _new_view(document, drawing, sheet, "model", orientation="front", name="前視", scale=None, display=display, **flags)
    top = _new_view(document, drawing, sheet, "projected", parent=front["id"], direction="down" if first else "up", name="上視", display=display)
    right = _new_view(document, drawing, sheet, "projected", parent=front["id"], direction="left" if first else "right", name="右視", display=display)
    iso = _new_view(document, drawing, sheet, "model", orientation="iso", name="等角視", display=display, **flags) if with_iso else None
    fw, fh = _extent_paper(drawing, front, source)
    tw, th = _extent_paper(drawing, top, source)
    rw, rh = _extent_paper(drawing, right, source)
    iw, ih = _extent_paper(drawing, iso, source) if iso is not None else (0.0, 0.0)
    x0, y0, x1, y1 = _free_area(sheet)
    cluster_w, cluster_h = fw + rw + GAP, fh + th + GAP
    iso_w = iw + GAP if iso is not None else 0.0
    left = x0 + max(0.0, (x1 - x0 - cluster_w - iso_w) / 2)
    bottom = y0 + max(0.0, (y1 - y0 - cluster_h) / 2)
    if first:  # top below the front view, the right view on the left of it
        rx = left + rw / 2
        fx = left + rw + GAP + fw / 2
        fy = bottom + th + GAP + fh / 2
        top["position"] = [fx, bottom + th / 2]
    else:
        fx = left + fw / 2
        rx = left + fw + GAP + rw / 2
        fy = bottom + fh / 2
        top["position"] = [fx, bottom + fh + GAP + th / 2]
    front["position"] = [fx, fy]
    right["position"] = [rx, fy]
    out = {"front": front["id"], "top": top["id"], "right": right["id"], "scale": format_scale(scale)}
    if iso is not None:
        iso["position"] = [left + cluster_w + GAP + iw / 2, y0 + (y1 - y0) - ih / 2 - (y1 - y0 - cluster_h) / 2 if ih < (y1 - y0) else (y0 + y1) / 2]
        out["iso"] = iso["id"]
    return out


def _cmd_view_projected_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    parent = _lookup(drawing, "views", params["parent_id"])
    if parent["kind"] == "detail":
        raise CommandError("細部放大圖不能當投影視圖的來源")
    source = _source(drawing)
    sheet = _lookup(drawing, "sheets", parent["sheet"])
    direction = params["direction"]
    labels = {"up": "上方", "down": "下方", "left": "左方", "right": "右方"}
    view = _new_view(document, drawing, sheet, "projected", parent=parent["id"], direction=direction, display=parent.get("display", "hidden_removed"), tangent=parent.get("tangent", False))
    frame = projected_frame(resolve_frame(drawing, parent), direction, drawing.get("projection", "first"))
    view["name"] = params.get("name") or f"投影視圖（{labels[direction]}）"
    del frame
    pw, ph = _extent_paper(drawing, parent, source)
    cw, ch = _extent_paper(drawing, view, source)
    px, py = parent["position"]
    gap = GAP
    default = {
        "up": [px, py + ph / 2 + ch / 2 + gap],
        "down": [px, py - ph / 2 - ch / 2 - gap],
        "left": [px - pw / 2 - cw / 2 - gap, py],
        "right": [px + pw / 2 + cw / 2 + gap, py],
    }[direction]
    view["position"] = _point(params["position"], "position") if params.get("position") is not None else default
    _enforce_alignment(drawing, view)
    return {"view_id": view["id"]}


def _section_from(params: dict, flip: bool, key: str = "path", aligned: bool = False) -> dict[str, Any]:
    """The ``section`` record of ``p1``/``p2`` or of a polyline ``path`` (偏移剖面: cutting segments joined by perpendicular jogs)."""
    from shincad.drawing.model import section_steps

    raw = params.get(key)
    if raw is not None:
        path = [_point(p, f"{key} 的每個點") for p in raw]
        if len(path) < 2:
            raise CommandError("剖面線至少要有兩個點")
    else:
        if params.get("p1") is None or params.get("p2") is None:
            raise CommandError("請給剖面線的 p1 與 p2，或偏移剖面的 path")
        path = [_point(params["p1"], "p1"), _point(params["p2"], "p2")]
    if len(path) == 2 and math.dist(path[0], path[1]) < 1e-6:
        raise CommandError("剖面線的兩個端點不可相同")
    if aligned:
        if len(path) < 3:
            raise CommandError("對齊剖面的剖面線至少要三個點：起點、旋轉中心（可有多個）、終點")
        for a, b in zip(path, path[1:]):
            if math.dist(a, b) < 1e-6:
                raise CommandError("對齊剖面的剖面線不可有重合的相鄰兩點")
        section = {"p1": path[0], "p2": path[-1], "flip": flip, "path": path, "aligned": True}
        return section
    if len(path) > 2:
        try:
            section_steps([(p[0], p[1]) for p in path], flip)
        except ValueError as exc:
            raise CommandError(str(exc)) from None
    section: dict[str, Any] = {"p1": path[0], "p2": path[-1], "flip": flip}
    if len(path) > 2:
        section["path"] = path
    return section


def _hatch_from(params: dict) -> dict[str, float]:
    hatch: dict[str, float] = {}
    if params.get("hatch_angle") is not None:
        hatch["angle"] = float(params["hatch_angle"])
    if params.get("hatch_spacing") is not None:
        if float(params["hatch_spacing"]) < 0.5:
            raise CommandError("剖面線間距不可小於 0.5 mm")
        hatch["spacing"] = float(params["hatch_spacing"])
    return hatch


def _cmd_view_section_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    parent = _lookup(drawing, "views", params["parent_id"])
    if parent["kind"] in ("detail", "section"):
        raise CommandError("只能在模型視角或投影視圖上做剖面")
    source = _source(drawing)
    section = _section_from(params, bool(params.get("flip", False)))
    sheet = _lookup(drawing, "sheets", parent["sheet"])
    letter = next_letter(drawing)
    fields: dict[str, Any] = {}
    hatch = _hatch_from(params)
    if hatch:
        fields["hatch"] = hatch
    view = _new_view(
        document, drawing, sheet, "section", parent=parent["id"], section=section, label=letter,
        name=params.get("name") or f"剖面 {letter}-{letter}", display="hidden_removed", **fields,
    )
    geometry = compute_view(drawing, view, source)
    if geometry.error:
        _remove_views(drawing, view["id"])
        raise CommandError(geometry.error)
    pw, ph = _extent_paper(drawing, parent, source)
    sw, sh = _extent_paper(drawing, view, source)
    a = section_arrow(section)
    reach = abs(a[0]) * (pw / 2 + sw / 2) + abs(a[1]) * (ph / 2 + sh / 2) + GAP
    px, py = parent["position"]
    view["position"] = _point(params["position"], "position") if params.get("position") is not None else [px + a[0] * reach, py + a[1] * reach]
    _enforce_alignment(drawing, view)
    return {"view_id": view["id"], "label": letter}


def _cmd_view_detail_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    parent = _lookup(drawing, "views", params["parent_id"])
    source = _source(drawing)
    center = _point(params["center"], "center")
    radius = float(params["radius"])
    sheet = _lookup(drawing, "sheets", parent["sheet"])
    letter = next_letter(drawing)
    scale = _scale_value(params["scale"]) if params.get("scale") is not None else view_scale(drawing, parent) * 2.0
    view = _new_view(
        document, drawing, sheet, "detail", parent=parent["id"], detail={"center": center, "radius": radius}, label=letter,
        name=params.get("name") or f"詳細 {letter}", scale=scale, display=parent.get("display", "hidden_removed"),
        tangent=parent.get("tangent", False),
    )
    geometry = compute_view(drawing, view, source)
    if geometry.error:
        _remove_views(drawing, view["id"])
        raise CommandError(geometry.error)
    pw, ph = _extent_paper(drawing, parent, source)
    px, py = parent["position"]
    view["position"] = (
        _point(params["position"], "position") if params.get("position") is not None
        else [px + pw / 2 + radius * scale + GAP, py + ph / 2 - radius * scale]
    )
    return {"view_id": view["id"], "label": letter}


def _cmd_view_edit(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    view = _lookup(drawing, "views", params["view_id"])
    for key in ("name", "tangent", "tangent_style", "threads"):
        if params.get(key) is not None:
            view[key] = params[key]
    if params.get("tangent_style") is not None:
        view["tangent"] = params["tangent_style"] != "removed"  # keep the older flag in step for code that only reads it
    if params.get("display") is not None:
        view["display"] = params["display"]
    if params.get("scale") is not None:
        view["scale"] = _scale_value(params["scale"])
    if params.get("orientation") is not None:
        if view["kind"] != "model":
            raise CommandError("只有模型視角可以改視角方向")
        view["orientation"] = params["orientation"]
    if params.get("flip") is not None:
        if view["kind"] == "auxiliary":
            view["aux"]["flip"] = bool(params["flip"])
            _recentre_auxiliary(drawing, view)
        elif view["kind"] != "section":
            raise CommandError("只有剖面視圖與輔助視圖可以反向")
        else:
            view["section"]["flip"] = bool(params["flip"])
    if params.get("horizontal") is not None:
        if view["kind"] != "auxiliary":
            raise CommandError("只有輔助視圖可以「旋轉到水平」")
        view["aux"]["horizontal"] = bool(params["horizontal"])
        _recentre_auxiliary(drawing, view)
    if params.get("section_line") is not None or params.get("section_path") is not None:
        if view["kind"] != "section":
            raise CommandError("只有剖面視圖有剖面線")
        if params.get("section_path") is not None:
            view["section"] = _section_from(
                {"path": params["section_path"]}, bool(view["section"].get("flip")), aligned=bool(view["section"].get("aligned"))
            )
        elif view["section"].get("aligned"):
            raise CommandError("對齊剖面請用 section_path 改剖面線的點（至少三個：起點、旋轉中心、終點）")
        else:
            view["section"] = _section_from(
                {"p1": params["section_line"][0], "p2": params["section_line"][1]}, bool(view["section"].get("flip"))
            )
    if params.get("hatch_angle") is not None or params.get("hatch_spacing") is not None:
        if view["kind"] != "section":
            raise CommandError("只有剖面視圖有剖面線（影線）")
        view["hatch"] = {**view.get("hatch", {}), **_hatch_from(params)}
    if params.get("detail_circle") is not None:
        if view["kind"] != "detail":
            raise CommandError("只有細部放大圖有放大圓")
        view["detail"] = {"center": _point(params["detail_circle"]["center"], "center"), "radius": float(params["detail_circle"]["radius"])}
    if params.get("exploded") is not None:
        if view["kind"] != "model":
            raise CommandError("投影、剖面與細部視圖跟隨來源視圖的爆炸狀態，請改來源的模型視角")
        if params["exploded"] and source_for(drawing).assembly is None:
            raise CommandError("只有組合件工程圖可以用爆炸狀態顯示")
        view["exploded"] = bool(params["exploded"])
        if not view["exploded"]:
            view.pop("exploded")
    if params.get("position") is not None:
        view["position"] = _point(params["position"], "position")
    _enforce_alignment(drawing, view)
    if view["kind"] == "section" and params.get("section_line") is None and params.get("section_path") is None and params.get("position") is None and params.get("flip") is not None:
        parent = _lookup(drawing, "views", view["parent"])
        source = source_for(drawing)
        if source.shape is not None:
            pw, ph = _extent_paper(drawing, parent, source)
            sw, sh = _extent_paper(drawing, view, source)
            a = section_arrow(view["section"])
            reach = abs(a[0]) * (pw / 2 + sw / 2) + abs(a[1]) * (ph / 2 + sh / 2) + GAP
            view["position"] = [parent["position"][0] + a[0] * reach, parent["position"][1] + a[1] * reach]
    return {"view_id": view["id"]}


def _cmd_view_delete(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    _lookup(drawing, "views", params["view_id"])
    return {"removed": _remove_views(drawing, params["view_id"])}


# ---------------------------------------------------------------------------
# dimensions and symbols


def _view_box(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> tuple[float, float, float, float]:
    geometry = compute_view(drawing, view, source)
    box = geometry.bbox() if not geometry.error else None
    return box or (-10.0, -10.0, 10.0, 10.0)


_PTS_NEEDED = {"horizontal": 2, "vertical": 2, "aligned": 2, "diameter": 1, "radius": 1, "angle": 3, "callout": 1}


def _cmd_dimension_import_model(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    source = _source(drawing)
    if source.part is None:
        raise CommandError("模型項目只能從零件匯入（組合件工程圖請用手動尺寸）")
    if params.get("view_id"):
        views = [_lookup(drawing, "views", params["view_id"])]
    else:
        views = list(drawing["views"])
    added = updated = removed = 0
    dimensions = collection(drawing, "dimensions")
    for view in views:
        if view["kind"] not in ("model", "projected"):
            continue
        fresh = model_dimensions(drawing, view, source)
        existing = {
            ref_key(d["ref"]): d
            for d in dimensions
            if d.get("view") == view["id"] and d.get("source") == "model" and isinstance(d.get("ref"), dict)
        }
        seen: set[tuple] = set()
        for dim in fresh:
            key = ref_key(dim["ref"])
            seen.add(key)
            old = existing.get(key)
            if old is not None:
                # keep where the user put it: the placement moves with the geometry, then the baseline is renewed
                old["placement"] = shifted_placement(old["placement"], old["pts"], dim["pts"])
                old.update({"type": dim["type"], "pts": dim["pts"]})
                for field_name in ("radius", "lines"):
                    if dim.get(field_name) is None:
                        old.pop(field_name, None)
                    else:
                        old[field_name] = dim[field_name]
                updated += 1
            else:
                dimensions.append({"id": document.new_id("dim"), "view": view["id"], "source": "model", "text": "", "auto": True, **dim})
                added += 1
        for key, old in existing.items():
            if key not in seen:
                dimensions.remove(old)
                removed += 1
    _declutter(drawing, {v["sheet"] for v in views}, params.get("view_id"))
    return {"added": added, "updated": updated, "removed": removed}


def _declutter(drawing: dict[str, Any], sheet_ids: set[str], view_id: str | None = None) -> int:
    """Greedy collision-free placement of the automatically placed dimensions (``layout.declutter_sheet``); returns how many moved."""
    from shincad.drawing.layout import declutter_sheet

    source = source_for(drawing)
    if source.shape is None:
        return 0
    moved = 0
    for sheet_id in sorted(sheet_ids):
        for dim_id, placement in declutter_sheet(drawing, sheet_id, source, view_id).items():
            dim = _lookup(drawing, "dimensions", dim_id)
            if math.dist(dim["placement"], placement) > 1e-6:
                dim["placement"] = [placement[0], placement[1]]
                moved += 1
    return moved


def _cmd_dimension_declutter(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    if params.get("view_id"):
        view = _lookup(drawing, "views", params["view_id"])
        sheets = {view["sheet"]}
    else:
        sheets = {_sheet(drawing, params.get("sheet_id"))["id"]} if params.get("sheet_id") else {s["id"] for s in drawing["sheets"]}
    return {"moved": _declutter(drawing, sheets, params.get("view_id"))}


def _cmd_dimension_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    view = _lookup(drawing, "views", params["view_id"])
    kind = params["type"]
    pts = [_point(p, "pts 的每個點") for p in params.get("pts", [])]
    if len(pts) != _PTS_NEEDED[kind]:
        raise CommandError(f"{kind} 尺寸需要 {_PTS_NEEDED[kind]} 個點（pts）")
    dim: dict[str, Any] = {"id": document.new_id("dim"), "view": view["id"], "type": kind, "pts": pts, "source": "manual", "text": params.get("text", "")}
    if kind in ("diameter", "radius"):
        if params.get("radius") is None or float(params["radius"]) <= 0:
            raise CommandError("直徑／半徑尺寸需要大於 0 的 radius")
        dim["radius"] = float(params["radius"])
    if kind == "angle" and (math.dist(pts[0], pts[1]) < 1e-9 or math.dist(pts[0], pts[2]) < 1e-9):
        raise CommandError("角度尺寸的頂點不可與端點重合")
    if kind in ("horizontal", "vertical", "aligned") and math.dist(pts[0], pts[1]) < 1e-9:
        raise CommandError("尺寸的兩個點不可重合")
    if params.get("placement") is not None:
        dim["placement"] = _point(params["placement"], "placement")
    else:
        dim["auto"] = True
        source = _source(drawing, need_shape=False)
        box = _view_box(drawing, view, source) if source.shape is not None else (-50.0, -50.0, 50.0, 50.0)
        stacks: dict[str, int] = {}
        existing = sum(1 for d in drawing["dimensions"] if d.get("view") == view["id"] and d["type"] == kind)
        stacks["top"] = stacks["bottom"] = stacks["right"] = stacks["left"] = stacks["aligned"] = existing
        stacks["circ"] = existing
        dim["placement"] = auto_placement(dim, box, view_scale(drawing, view), stacks)
    _attach(drawing, view, dim, params.get("edge", ""))
    drawing["dimensions"].append(dim)
    return {"dimension_id": dim["id"], "value": round(measure(dim), 6), "attached": "attach" in dim}


def _model_for(drawing: dict[str, Any], view: dict[str, Any]) -> ModelSource | None:
    """The model as ``view`` shows it, when it has geometry a dimension can be tied to (a part or an assembly)."""
    source = source_for(drawing)
    if source.shape is None or (source.part is None and source.assembly is None) or view.get("kind") in ("harness", "flat"):
        return None
    return view_source(drawing, view, source)


def _attach(drawing: dict[str, Any], view: dict[str, Any], dim: dict[str, Any], on_edges: str = "") -> bool:
    """Tie a manual dimension to the model: its points to the vertices / circle centres / edges they lie on (all or nothing).

    ``on_edges``: the dimension was picked on edges (SolidWorks 選邊) so it stays tied to those edges rather than to
    the vertices at their ends: ``length`` = the points are the two ends of one edge, ``between`` = a distance or an
    angle between edges.
    """
    dim.pop("attach", None)
    source = _model_for(drawing, view)
    if source is None:
        return False
    frame = resolve_frame(drawing, view)
    points = [tuple(p) for p in dim["pts"]]
    attach: dict[str, Any] | None = None
    if dim["type"] in ("diameter", "radius"):
        anchor = attach_circle(source, frame, points[0], float(dim["radius"]))  # type: ignore[arg-type]
        attach = {"anchors": [anchor]} if anchor is not None else None
    elif dim["type"] != "callout":
        attach = None
        if on_edges == "length" and len(points) == 2:
            anchors = attach_length(source, frame, points[0], points[1])  # type: ignore[arg-type]
            attach = {"anchors": anchors} if anchors is not None else None
        elif on_edges == "between":
            attach = attach_edges(source, frame, dim["type"], points)  # type: ignore[arg-type]
        if attach is None:
            anchors = attach_points(source, frame, points)  # type: ignore[arg-type]
            attach = {"anchors": anchors} if anchors is not None else attach_edges(source, frame, dim["type"], points)  # type: ignore[arg-type]
    if attach is None:
        return False
    dim["attach"] = attach
    if attach.get("mode"):
        # the points an edge dimension measures are derived from its edges: make them the baseline right away
        try:
            dim["pts"] = [list(p) for p in resolve_attach(source, frame, attach)[0]]
        except Dangling:
            dim.pop("attach")
            return False
    return True


def _cmd_dimension_edit(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    dim = _lookup(drawing, "dimensions", params["dimension_id"])
    if params.get("placement") is not None:
        dim["placement"] = _point(params["placement"], "placement")
        dim.pop("auto", None)  # placed by hand now: the automatic layout leaves it alone
    if params.get("text") is not None:
        dim["text"] = params["text"]
    if params.get("pts") is not None:
        pts = [_point(p, "pts 的每個點") for p in params["pts"]]
        if len(pts) != _PTS_NEEDED[dim["type"]]:
            raise CommandError(f"{dim['type']} 尺寸需要 {_PTS_NEEDED[dim['type']]} 個點")
        dim["pts"] = pts
        dim["source"] = "manual"
        dim.pop("ref", None)
        _attach(drawing, _lookup(drawing, "views", dim["view"]), dim)
    return {"dimension_id": dim["id"], "value": round(measure(dim), 6)}


def _cmd_dimension_reattach(document: "Document", params: dict) -> dict:
    """Re-pick a dangling dimension: attach it to the geometry now lying at ``pts`` (default: where it was last drawn)."""
    drawing = _drawing(document)
    dim = _lookup(drawing, "dimensions", params["dimension_id"])
    view = _lookup(drawing, "views", dim["view"])
    if dim.get("type") == "callout":
        raise CommandError("孔、倒角等標註請用「匯入模型項目」重新產生")
    probe = {**dim}
    if params.get("pts") is not None:
        probe["pts"] = [_point(p, "pts 的每個點") for p in params["pts"]]
        if len(probe["pts"]) != _PTS_NEEDED[dim["type"]]:
            raise CommandError(f"{dim['type']} 尺寸需要 {_PTS_NEEDED[dim['type']]} 個點")
    if params.get("radius") is not None:
        probe["radius"] = float(params["radius"])
    if not _attach(drawing, view, probe):
        raise CommandError("在這個位置找不到模型的頂點或圓心，無法重新吸附；請用 pts 指定視圖上的點")
    dim.update({"pts": probe["pts"], "attach": probe["attach"], "source": "manual"})
    if "radius" in probe:
        dim["radius"] = probe["radius"]
    dim.pop("ref", None)
    return {"dimension_id": dim["id"], "value": round(measure(dim), 6)}


def _cmd_dimension_delete(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    dim = _lookup(drawing, "dimensions", params["dimension_id"])
    drawing["dimensions"].remove(dim)
    return {}


def _cmd_center_mark_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    view = _lookup(drawing, "views", params["view_id"])
    marks = collection(drawing, "marks")
    added: list[str] = []

    def exists(centre: list[float]) -> bool:
        return any(m["view"] == view["id"] and m["kind"] == "center_mark" and math.dist(m["center"], centre) < 1e-3 for m in marks)

    def add(centre: list[float], radius: float) -> None:
        if not exists(centre):
            mark = {"id": document.new_id("mark"), "view": view["id"], "kind": "center_mark", "center": centre, "radius": radius}
            model = _model_for(drawing, view)
            if model is not None:
                anchor = attach_circle(model, resolve_frame(drawing, view), (centre[0], centre[1]), radius)
                if anchor is not None:
                    mark["attach"] = {"anchors": [anchor]}
            marks.append(mark)
            added.append(mark["id"])

    if params.get("center") is not None:
        if params.get("radius") is None:
            raise CommandError("指定中心位置時要同時給 radius")
        add(_point(params["center"], "center"), float(params["radius"]))
    else:
        source = _source(drawing)
        geometry = compute_view(drawing, view, source)
        if geometry.error:
            raise CommandError(geometry.error)
        for curve in geometry.visible:
            if curve[0] == "circle":
                add([curve[1][0], curve[1][1]], curve[2])
    return {"mark_ids": added}


def _cmd_centerline_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    view = _lookup(drawing, "views", params["view_id"])
    p1, p2 = _point(params["p1"], "p1"), _point(params["p2"], "p2")
    if math.dist(p1, p2) < 1e-9:
        raise CommandError("中心線的兩個端點不可相同")
    mark = {"id": document.new_id("mark"), "view": view["id"], "kind": "centerline", "p1": p1, "p2": p2}
    collection(drawing, "marks").append(mark)
    return {"mark_id": mark["id"]}


def _cmd_mark_delete(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    mark = _lookup(drawing, "marks", params["mark_id"])
    drawing["marks"].remove(mark)
    return {}


# ---------------------------------------------------------------------------
# notes, balloons and tables


def _cmd_note_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    sheet = _sheet(drawing, params.get("sheet_id"))
    note = {
        "id": document.new_id("note"), "sheet": sheet["id"], "text": params["text"],
        "pos": _point(params["position"], "position"), "height": float(params.get("height", 3.5)),
    }
    collection(drawing, "notes").append(note)
    return {"note_id": note["id"]}


def _cmd_note_edit(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    note = _lookup(drawing, "notes", params["note_id"])
    if params.get("text") is not None:
        note["text"] = params["text"]
    if params.get("position") is not None:
        note["pos"] = _point(params["position"], "position")
    if params.get("height") is not None:
        note["height"] = float(params["height"])
    return {"note_id": note["id"]}


def _cmd_note_delete(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    drawing["notes"].remove(_lookup(drawing, "notes", params["note_id"]))
    return {}


def _bom_item_for(source: ModelSource, path: str) -> int | None:
    from shincad.drawing.bom import bom_rows

    for row in bom_rows(source):
        if row["path"] == path:
            return int(row["item"])
    return None


def _component_target(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource, component) -> list[float]:  # type: ignore[no-untyped-def]
    frame = resolve_frame(drawing, view)
    shown = view_source(drawing, view, source)  # the exploded view shows the components where the explosion put them
    placed = next((c for c in shown.components if c.id == component.id), component)
    x, y = frame.to_view(placed.center, shown.center)
    return [x, y]


def _balloon_position(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource, target: list[float], index: int) -> list[float]:
    box = _view_box(drawing, view, source)
    scale = view_scale(drawing, view)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    d = (target[0] - cx, target[1] - cy)
    n = math.hypot(*d)
    d = (1.0, 1.0) if n < 1e-9 else (d[0] / n, d[1] / n)
    reach = math.hypot(box[2] - box[0], box[3] - box[1]) / 2 + (14.0 + 4.0 * (index % 3)) / scale
    return [cx + d[0] * reach, cy + d[1] * reach]


def _cmd_balloon_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    view = _lookup(drawing, "views", params["view_id"])
    source = _source(drawing)
    item = params.get("item")
    target = _point(params["target"], "target") if params.get("target") is not None else None
    if params.get("component_id"):
        component = next((c for c in source.components if c.id == params["component_id"]), None)
        if component is None:
            raise CommandError(f"組合件裡沒有零組件 {params['component_id']!r}")
        item = _bom_item_for(source, component.path) if item is None else item
        if target is None:
            target = _component_target(drawing, view, source, component)
    if target is None or item is None:
        raise CommandError("零件號球需要 item（項次）與 target，或給 component_id")
    count = sum(1 for b in drawing["balloons"] if b["view"] == view["id"])
    pos = _point(params["position"], "position") if params.get("position") is not None else _balloon_position(drawing, view, source, target, count)
    balloon = {"id": document.new_id("balloon"), "view": view["id"], "item": int(item), "target": target, "pos": pos}
    drawing["balloons"].append(balloon)
    return {"balloon_id": balloon["id"], "item": balloon["item"]}


def _cmd_balloon_auto_add(document: "Document", params: dict) -> dict:
    from shincad.drawing.balloon_layout import layout_around, stack_groups
    from shincad.drawing.bom import bom_rows

    drawing = _drawing(document)
    view = _lookup(drawing, "views", params["view_id"])
    source = _source(drawing)
    if not source.components:
        raise CommandError("只有組合件工程圖才有零件號球")
    layout = params.get("layout", "around")
    done = {b["item"] for b in drawing["balloons"] if b["view"] == view["id"]}
    done |= {int(i) for b in drawing["balloons"] if b["view"] == view["id"] for i in b.get("stack") or []}
    rows, targets = [], []
    for row in bom_rows(source):
        if row["item"] in done:
            continue
        component = next(c for c in source.components if c.path == row["path"])
        rows.append(row)
        targets.append(tuple(_component_target(drawing, view, source, component)))
    scale = view_scale(drawing, view)
    groups = stack_groups(targets, scale) if params.get("stack") else [[i] for i in range(len(rows))]
    heads = [targets[g[0]] for g in groups]
    if layout == "radial":
        positions = [_balloon_position(drawing, view, source, list(t), i) for i, t in enumerate(heads)]
    else:
        positions = [list(p) for p in layout_around(_view_box(drawing, view, source), scale, list(heads))]
    added: list[str] = []
    for group, target, pos in zip(groups, heads, positions):
        balloon = {"id": document.new_id("balloon"), "view": view["id"], "item": rows[group[0]]["item"], "target": list(target), "pos": list(pos)}
        if len(group) > 1:
            balloon["stack"] = [rows[i]["item"] for i in group[1:]]
        drawing["balloons"].append(balloon)
        added.append(balloon["id"])
    return {"balloon_ids": added}


def _cmd_balloon_edit(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    balloon = _lookup(drawing, "balloons", params["balloon_id"])
    if params.get("position") is not None:
        balloon["pos"] = _point(params["position"], "position")
    if params.get("target") is not None:
        balloon["target"] = _point(params["target"], "target")
    if params.get("item") is not None:
        balloon["item"] = int(params["item"])
    if params.get("stack") is not None:  # 堆疊零件號球: extra item numbers drawn as more balloons on the same leader
        if params["stack"]:
            balloon["stack"] = [int(i) for i in params["stack"]]
        else:
            balloon.pop("stack", None)
    return {"balloon_id": balloon["id"]}


def _cmd_balloon_delete(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    drawing["balloons"].remove(_lookup(drawing, "balloons", params["balloon_id"]))
    return {}


def _cmd_bom_add(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    sheet = _sheet(drawing, params.get("sheet_id"))
    source = _source(drawing)
    if not source.components:
        raise CommandError("材料明細表只能用在組合件工程圖")
    x0, y0, x1, y1 = border_rect(sheet)
    pos = _point(params["position"], "position") if params.get("position") is not None else [x1, y0 + TITLE_HEIGHT]
    table = {"id": document.new_id("table"), "sheet": sheet["id"], "kind": "bom", "pos": pos, "anchor": "br"}
    collection(drawing, "tables").append(table)
    return {"table_id": table["id"]}


def _cmd_table_edit(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    table = _lookup(drawing, "tables", params["table_id"])
    if params.get("position") is not None:
        table["pos"] = _point(params["position"], "position")
    return {"table_id": table["id"]}


def _cmd_table_delete(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    drawing["tables"].remove(_lookup(drawing, "tables", params["table_id"]))
    return {}


# ---------------------------------------------------------------------------
# harness (flattened wire harness of an assembly drawing)


def _cmd_harness_view_add(document: "Document", params: dict) -> dict:
    from shincad.drawing.harness import add_harness

    drawing = _drawing(document)
    return add_harness(document, drawing, params)


# ---------------------------------------------------------------------------
# flat pattern (平板型式) of a sheet-metal part


def _cmd_flat_view_add(document: "Document", params: dict) -> dict:
    from shincad.drawing.flat_view import add_flat_view

    drawing = _drawing(document)
    return add_flat_view(document, drawing, params)


# ---------------------------------------------------------------------------
# export


def _cmd_drawing_export_dxf(document: "Document", params: dict) -> dict:
    from shincad.drawing.dxf import export_dxf

    drawing = _drawing(document)
    try:
        path, counts = export_dxf(drawing, params["path"], params.get("sheet_id"))
    except (OSError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    return {"path": str(path), "entities": counts}


# ---------------------------------------------------------------------------
# registration


def _schema(*required: str, **properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


_SHEET_ID = {"type": "string", "description": "圖頁 id（省略＝第一張圖頁）"}
_VIEW_ID = {"type": "string", "description": "視圖 id（可用 drawing_info 查詢）"}
_POSITION = {**_VEC2, "description": "位置 [x, y]：圖紙座標（mm），原點在圖紙左下角，視圖的位置是它的中心（模型外框中心的投影點）"}
_DISPLAY = {"type": "string", "enum": list(DISPLAY_MODES), "description": "顯示樣式：hidden_removed 移除隱藏線、hidden_dashed 隱藏線以虛線顯示、wireframe 線架構（全部畫成實線）、shaded 帶邊線塗彩（模型視角／投影視圖／輔助視圖的面塗上明暗，邊線畫在上面）"}
_TANGENT_STYLE = {"type": "string", "enum": ["visible", "dashed", "removed"], "description": "相切邊線：visible 實線顯示、dashed 虛線顯示、removed 移除（優先於 tangent）"}
_THREADS = {"type": "boolean", "description": "是否顯示裝飾螺紋（ISO 6410 細線；預設 true）"}
_SCALE = {"type": ["string", "number"], "description": "比例，例如 \"1:2\"、\"2:1\" 或 0.5（省略＝沿用圖頁比例）"}


def _specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any, **flags: bool) -> CommandSpec:
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, drawing_only=True, **flags)

    title_props = {
        "company": {"type": "string", "description": "標題欄的公司"},
        "name": {"type": "string", "description": "標題欄的名稱"},
        "number": {"type": "string", "description": "標題欄的圖號"},
        "material": {"type": "string", "description": "標題欄的材質"},
        "scale": {"type": "string", "description": "標題欄的比例文字（空字串＝自動用圖頁比例）"},
        "date": {"type": "string", "description": "標題欄的日期"},
        "author": {"type": "string", "description": "標題欄的繪圖者"},
    }
    return [
        spec("drawing_info", "回傳工程圖的內容摘要：模型檔、投影法、標題欄、圖頁、視圖（id、種類、位置、比例）、尺寸與註解。", "工程圖資訊", _schema(), _cmd_drawing_info),
        spec(
            "drawing_properties",
            "修改工程圖的投影法與標題欄。projection：first（第一角法，CNS／ISO 預設）或 third（第三角法）；"
            "company 公司、name 名稱、number 圖號、material 材質、scale 比例文字、date 日期、author 繪圖者。",
            "工程圖屬性",
            _schema(projection={"type": "string", "enum": ["first", "third"], "description": "投影法：first 第一角（CNS／ISO）、third 第三角"}, **title_props),
            _cmd_drawing_properties,
        ),
        spec(
            "sheet_add", "新增圖頁。size：A0～A4；orientation：landscape（橫）或 portrait（直）；scale：比例；name：名稱。回傳 data.sheet_id。", "新增圖頁",
            _schema(
                name={"type": "string"}, size={"type": "string", "enum": list(SHEET_SIZES)},
                orientation={"type": "string", "enum": ["landscape", "portrait"]}, scale=_SCALE,
            ),
            _cmd_sheet_add,
        ),
        spec(
            "sheet_edit", "修改圖頁的名稱、紙張大小、方向、預設比例（沒有自己比例的視圖會跟著變）。", "修改圖頁",
            _schema(
                "sheet_id", sheet_id={"type": "string", "description": "圖頁 id"}, name={"type": "string"},
                size={"type": "string", "enum": list(SHEET_SIZES)}, orientation={"type": "string", "enum": ["landscape", "portrait"]}, scale=_SCALE,
            ),
            _cmd_sheet_edit,
        ),
        spec("sheet_delete", "刪除圖頁（含頁上的視圖與註解；至少要留一張）。", "刪除圖頁", _schema("sheet_id", sheet_id={"type": "string"}), _cmd_sheet_delete),
        spec(
            "view_add",
            "模型視角：在圖頁上放一個模型的視圖。orientation：front 前視、back 後視、left 左視、right 右視、top 上視、bottom 下視、iso 等角視。"
            "視圖用隱藏線運算（OCC HLR）產生，顯示樣式 display 可選移除隱藏線、虛線顯示隱藏線、線架構；tangent 是否顯示相切邊線。回傳 data.view_id。",
            "模型視角",
            _schema(
                "orientation", sheet_id=_SHEET_ID, orientation={"type": "string", "enum": list(ORIENTATIONS)}, position=_POSITION,
                scale=_SCALE, display=_DISPLAY, tangent={"type": "boolean", "description": "是否顯示相切邊線"}, name={"type": "string"},
                tangent_style=_TANGENT_STYLE, threads=_THREADS,
                exploded={"type": "boolean", "description": "以爆炸狀態顯示（只用於組合件工程圖；採用組合件的爆炸視圖步驟；投影、剖面、細部視圖跟隨來源視圖）"},
            ),
            _cmd_view_add,
        ),
        spec(
            "view_standard_add",
            "標準三視圖：一次建立前視（基準）、上視、右視（兩者是前視的投影視圖，依投影法排列：第一角法上視在前視下方、右視在前視左方；第三角法相反）"
            "與等角視，並自動選用能放進圖紙的比例。回傳 data 內各視圖 id 與比例。",
            "標準三視圖",
            _schema(
                sheet_id=_SHEET_ID, scale=_SCALE, with_iso={"type": "boolean", "description": "是否加等角視（預設 true）"}, display=_DISPLAY,
                exploded={"type": "boolean", "description": "以爆炸狀態顯示（只用於組合件工程圖；採用組合件的爆炸視圖步驟；投影、剖面、細部視圖跟隨來源視圖）"},
            ),
            _cmd_view_standard_add,
        ),
        spec(
            "view_projected_add",
            "投影視圖：由父視圖往某個方向投影出新視圖，永遠與父視圖對齊（移動時只能沿對齊軸）。direction：up、down、left、right（圖紙上的相對位置，視圖內容依投影法決定）。",
            "投影視圖",
            _schema("parent_id", "direction", parent_id=_VIEW_ID, direction={"type": "string", "enum": ["up", "down", "left", "right"]}, position=_POSITION, name={"type": "string"}),
            _cmd_view_projected_add,
        ),
        spec(
            "view_section_add",
            "剖面視圖：在父視圖上用剖面線（p1、p2，父視圖的模型座標 mm）切開模型，箭頭指向保留的那一側（flip 反向），剖面處畫剖面線。"
            "偏移剖面：改給 path（折線點，父視圖模型座標）——第一段與最後一段是切割線段，中間用與它們垂直的轉折線段接起來，"
            "例如 [[-40,0],[-10,0],[-10,15],[40,15]]（先在 y=0 切到 x=-10，轉折到 y=15 再切到 x=40）；每一段都必須與第一段平行或垂直，並沿第一段方向依序前進。"
            "hatch_angle（剖面線角度，預設 45 度）與 hatch_spacing（間距 mm，預設 3）可調整剖面線。"
            "會在父視圖上標出剖面線與字母（A-A）。回傳 data.view_id 與 label。",
            "剖面視圖",
            _schema(
                "parent_id", parent_id=_VIEW_ID, p1={**_VEC2, "description": "剖面線起點（父視圖模型座標 mm）；偏移剖面請改用 path"},
                p2={**_VEC2, "description": "剖面線終點"}, path={"type": "array", "items": _VEC2, "minItems": 2, "description": "偏移剖面的折線（父視圖模型座標 mm），取代 p1、p2"},
                flip={"type": "boolean", "description": "反向（保留另一側）"}, position=_POSITION, name={"type": "string"},
                hatch_angle={"type": "number", "description": "剖面線角度（度，預設 45）"},
                hatch_spacing={"type": "number", "minimum": 0.5, "description": "剖面線間距（圖紙 mm，預設 3）"},
            ),
            _cmd_view_section_add,
        ),
        spec(
            "view_detail_add",
            "細部放大圖：圈出父視圖的一塊圓形範圍（center 圓心、radius 半徑，父視圖模型座標 mm），用較大的比例另外畫出來。回傳 data.view_id 與 label。",
            "細部放大圖",
            _schema(
                "parent_id", "center", "radius", parent_id=_VIEW_ID, center={**_VEC2, "description": "圓心（父視圖模型座標 mm）"},
                radius={"type": "number", "exclusiveMinimum": 0, "description": "圓半徑 mm"}, scale=_SCALE, position=_POSITION, name={"type": "string"},
            ),
            _cmd_view_detail_add,
        ),
        spec(
            "view_edit",
            "修改視圖：position（移動；投影／剖面視圖會維持與父視圖對齊）、scale、display、tangent、name；"
            "模型視角可改 orientation；輔助視圖可改 flip、horizontal（旋轉到水平）；剖面視圖可改 flip、section_line=[[x,y],[x,y]]、section_path（偏移剖面折線或對齊剖面的點）、hatch_angle、hatch_spacing；細部放大圖可改 detail_circle={center, radius}。",
            "編輯視圖",
            _schema(
                "view_id", view_id=_VIEW_ID, position=_POSITION, scale=_SCALE, display=_DISPLAY, tangent={"type": "boolean"},
                tangent_style=_TANGENT_STYLE, threads=_THREADS,
                name={"type": "string"}, orientation={"type": "string", "enum": list(ORIENTATIONS)}, flip={"type": "boolean"},
section_line={"type": "array", "items": _VEC2, "minItems": 2, "maxItems": 2},
                horizontal={"type": "boolean", "description": "輔助視圖的「旋轉到水平」：true＝參考邊呈水平；false＝跟著參考邊傾斜"},
                section_path={"type": "array", "items": _VEC2, "minItems": 2, "description": "偏移剖面的折線（父視圖模型座標 mm）"},
                hatch_angle={"type": "number", "description": "剖面線角度（度）"},
                hatch_spacing={"type": "number", "minimum": 0.5, "description": "剖面線間距（圖紙 mm）"},
                detail_circle={"type": "object", "properties": {"center": _VEC2, "radius": {"type": "number", "exclusiveMinimum": 0}}, "required": ["center", "radius"]},
                exploded={"type": "boolean", "description": "以爆炸狀態顯示（只用於組合件工程圖；採用組合件的爆炸視圖步驟；投影、剖面、細部視圖跟隨來源視圖）"},
            ),
            _cmd_view_edit,
        ),
        spec("view_delete", "刪除視圖（含由它產生的投影、剖面、細部視圖，以及這些視圖上的尺寸與符號）。", "刪除視圖", _schema("view_id", view_id=_VIEW_ID), _cmd_view_delete),
        spec(
            "dimension_import_model",
            "模型項目：把零件草圖的尺寸（距離、水平／垂直距離、直徑、半徑、角度、邊距離）與伸長深度匯入視圖——只匯入落在該視圖平面上的草圖；"
            "另外匯入孔標註（Ø6 通孔、Ø6 ▽10、柱孔／錐孔第二行，孔排列時加 4X）、圓角半徑 R3、倒角 C1 或 1 x 45°、薄殼壁厚、拔模角度——"
            "這幾種每個特徵只放在第一個能看到真實大小的視圖。view_id 省略＝所有模型／投影視圖。"
            "匯入的尺寸會隨模型變動自動更新位置與數值；對應特徵被刪除時顯示為「懸置」（橄欖色）。再次匯入會更新既有的模型尺寸（保留位置），已不存在的刪除。",
            "模型項目",
            _schema(view_id=_VIEW_ID),
            _cmd_dimension_import_model,
        ),
        spec(
            "dimension_add",
            "智慧型尺寸：在視圖上加尺寸（從動尺寸，只量測不驅動模型）。座標都是該視圖的模型座標 mm。type：horizontal／vertical／aligned 要 2 個點；"
            "diameter／radius 要 1 個點（圓心）與 radius；angle 要 3 個點（頂點、第一邊上一點、第二邊上一點）。"
            "點落在模型的頂點、圓心或邊線上時，尺寸會記住模型的邊（兩條平行邊的距離、邊長、兩邊夾角、圓弧半徑／直徑），模型改變時自動跟著走；組合件工程圖則記住零組件加零件上的邊。placement：尺寸線／文字的位置（省略則自動排在視圖外）。回傳 data.dimension_id 與量測值。",
            "智慧型尺寸",
            _schema(
                "view_id", "type", view_id=_VIEW_ID, type={"type": "string", "enum": list(DIM_TYPES)},
                pts={"type": "array", "items": _VEC2, "description": "量測點（視圖模型座標 mm）"},
                radius={"type": "number", "exclusiveMinimum": 0, "description": "圓／弧半徑（直徑、半徑尺寸用）"},
                placement={**_VEC2, "description": "尺寸線或文字的位置（視圖模型座標 mm）"}, text={"type": "string", "description": "取代文字，<DIM> 代表量測值"},
                edge={
                    "type": "string", "enum": ["length", "between"],
                    "description": "像 SolidWorks 直接點邊線：length＝兩個量測點是同一條邊的兩端（邊長），尺寸綁在那條邊上；"
                    "between＝兩條邊之間的距離（第二點是第一點在另一條邊上的垂足）或夾角，尺寸綁在那兩條邊上。邊線還在，尺寸就不會懸置（省略＝綁在頂點上）",
                },
            ),
            _cmd_dimension_add,
        ),
        spec(
            "dimension_edit", "修改尺寸：placement 移動尺寸線／文字；text 取代文字（<DIM> 代表量測值，空字串＝還原）；pts 改量測點。", "編輯尺寸",
            _schema("dimension_id", dimension_id={"type": "string"}, placement=_VEC2, text={"type": "string"}, pts={"type": "array", "items": _VEC2}),
            _cmd_dimension_edit,
        ),
        spec(
            "dimension_reattach",
            "重新吸附：把「懸置」（參照的模型邊已不存在）的尺寸重新綁到模型。pts 省略＝綁到尺寸最後顯示位置上的頂點／圓心；"
            "也可用 pts（視圖模型座標）指定新的量測點。孔標註等模型項目請改用 dimension_import_model。",
            "重新吸附尺寸",
            _schema("dimension_id", dimension_id={"type": "string"}, pts={"type": "array", "items": _VEC2}, radius={"type": "number", "exclusiveMinimum": 0}),
            _cmd_dimension_reattach,
        ),
        spec(
            "dimension_declutter",
            "自動排開：把自動放置的尺寸與孔／圓角／倒角標註（匯入的模型項目、沒指定 placement 的尺寸）重新排位，"
            "避開視圖線條與彼此重疊；手動拖曳或指定 placement 的尺寸不會被移動。view_id 或 sheet_id 限定範圍（省略＝全部圖頁）。回傳 data.moved 移動的數量。",
            "自動排開標註",
            _schema(view_id=_VIEW_ID, sheet_id=_SHEET_ID),
            _cmd_dimension_declutter,
        ),
        spec("dimension_delete", "刪除尺寸。", "刪除尺寸", _schema("dimension_id", dimension_id={"type": "string"}), _cmd_dimension_delete),
        spec(
            "center_mark_add",
            "中心符號線：在視圖的圓上畫十字中心符號。省略 center 則替視圖中所有完整的圓自動加上；也可指定 center（視圖模型座標）與 radius。回傳 data.mark_ids。",
            "中心符號線",
            _schema("view_id", view_id=_VIEW_ID, center=_VEC2, radius={"type": "number", "exclusiveMinimum": 0}),
            _cmd_center_mark_add,
        ),
        spec(
            "centerline_add", "中心線：在視圖上畫一條中心線（點劃線），從 p1 到 p2（視圖模型座標 mm），兩端各多伸出一小段。", "中心線",
            _schema("view_id", "p1", "p2", view_id=_VIEW_ID, p1=_VEC2, p2=_VEC2), _cmd_centerline_add,
        ),
        spec("mark_delete", "刪除中心符號線或中心線。", "刪除符號線", _schema("mark_id", mark_id={"type": "string"}), _cmd_mark_delete),
        spec(
            "note_add", "註解：在圖頁上加文字（可含換行）。position 是文字左上角的圖紙座標 mm。回傳 data.note_id。", "註解",
            _schema("text", "position", sheet_id=_SHEET_ID, text={"type": "string", "minLength": 1}, position=_POSITION, height={"type": "number", "exclusiveMinimum": 0, "description": "字高 mm（預設 3.5）"}),
            _cmd_note_add,
        ),
        spec(
            "note_edit", "修改註解的文字、位置或字高。", "編輯註解",
            _schema("note_id", note_id={"type": "string"}, text={"type": "string", "minLength": 1}, position=_POSITION, height={"type": "number", "exclusiveMinimum": 0}),
            _cmd_note_edit,
        ),
        spec("note_delete", "刪除註解。", "刪除註解", _schema("note_id", note_id={"type": "string"}), _cmd_note_delete),
        spec(
            "balloon_add",
            "零件號球（組合件工程圖）：給 component_id 就自動帶入項次（材料明細表的編號）與目標點（零組件投影後的中心）；"
            "也可手動給 item 與 target。position 是號球位置（視圖模型座標，省略＝自動排在視圖外）。回傳 data.balloon_id。",
            "零件號球",
            _schema(
                "view_id", view_id=_VIEW_ID, component_id={"type": "string", "description": "組合件的零組件 id"}, item={"type": "integer", "minimum": 1},
                target={**_VEC2, "description": "引線指向的位置（視圖模型座標 mm）"}, position=_VEC2,
            ),
            _cmd_balloon_add,
        ),
        spec(
            "balloon_auto_add",
            "替視圖補上材料明細表每個項次的零件號球（已有的略過）。layout：around（預設）依零組件的方位排在視圖外圍一圈、號球不重疊，radial 從視圖中心往外放射；"
            "stack＝true 時，在視圖上靠得很近（6 mm 內）的零組件合併成一組堆疊號球（共用一條引線，例如螺栓、墊圈、螺帽）。回傳 data.balloon_ids。",
            "自動零件號球",
            _schema("view_id", view_id=_VIEW_ID, layout={"type": "string", "enum": ["around", "radial"]}, stack={"type": "boolean", "description": "把很靠近的零組件合成堆疊號球"}),
            _cmd_balloon_auto_add,
        ),
        spec(
            "balloon_edit", "移動零件號球或改項次。", "編輯零件號球",
            _schema(
                "balloon_id", balloon_id={"type": "string"}, position=_VEC2, target=_VEC2, item={"type": "integer", "minimum": 1},
                stack={"type": "array", "items": {"type": "integer", "minimum": 1}, "description": "堆疊的其他項次（依序往外疊在第一個號球旁）；空陣列＝取消堆疊"},
            ), _cmd_balloon_edit,
        ),
        spec("balloon_delete", "刪除零件號球。", "刪除零件號球", _schema("balloon_id", balloon_id={"type": "string"}), _cmd_balloon_delete),
        spec(
            "bom_add", "材料明細表：依組合件的零組件（同一個零件檔合併，數量累計）產生項次、零件名稱、數量、檔案的表格。position 是表格右下角的圖紙座標（省略＝標題欄上方靠右）。回傳 data.table_id。",
            "材料明細表", _schema(sheet_id=_SHEET_ID, position=_POSITION), _cmd_bom_add,
        ),
        spec("table_edit", "移動表格（position 是右下角或左上角，依表格而定）。", "移動表格", _schema("table_id", table_id={"type": "string"}, position=_POSITION), _cmd_table_edit),
        spec("table_delete", "刪除表格。", "刪除表格", _schema("table_id", table_id={"type": "string"}), _cmd_table_delete),
        spec(
            "harness_view_add",
            "攤平佈線：把組合件的電氣線束攤平成 2D 線束圖（各分支依實際長度畫成直線並標長度）放到工程圖上，並附電線清單表（編號、規格、顏色、從、至、長度）。"
            "只能用在組合件工程圖。new_sheet（預設 true）會新增一張圖頁放它們。回傳 data.view_id、table_id、sheet_id。",
            "攤平佈線視圖",
            _schema(sheet_id=_SHEET_ID, new_sheet={"type": "boolean", "description": "是否新增一張圖頁（預設 true）"}, scale=_SCALE, with_wire_list={"type": "boolean", "description": "是否附電線清單表（預設 true）"}),
            _cmd_harness_view_add,
        ),
        spec(
            "flat_view_add",
            "平板型式：把鈑金零件的展開圖（外形與孔、每道彎折的中心線標 B1、B2…並註明方向／角度／半徑）放到工程圖上，並附彎折表（彎折、方向、角度、內半徑、展開量 BA、板厚與展開尺寸）。"
            "只能用在鈑金零件的工程圖。sheet_id 省略＝第一張圖頁，scale 省略＝自動選能放得下的比例，position 是視圖中心在圖紙上的座標。"
            "回傳 data.view_id、table_id、sheet_id、bends（彎折數）、size（展開長寬）。",
            "平板型式視圖",
            _schema(
                sheet_id=_SHEET_ID, scale=_SCALE, position=_POSITION,
                with_bend_table={"type": "boolean", "description": "是否附彎折表（預設 true）"},
            ),
            _cmd_flat_view_add,
        ),
        spec(
            "drawing_export_dxf",
            "把圖頁匯出成 DXF（R2000，單位 mm，1:1 紙張尺寸）：圖層 VISIBLE 可見線、HIDDEN 隱藏線、CENTER 中心線、DIMENSIONS 尺寸、HATCH 剖面線、TEXT 文字、BORDER 圖框、TABLE 表格。"
            "尺寸輸出成真正的 DIMENSION 實體（線性／對齊／半徑／直徑／角度，尺寸樣式 SHINCAD，AutoCAD 類軟體可直接編輯數值），孔／圓角／倒角標註輸出成 LEADER 加 MTEXT。",
            "匯出 DXF",
            _schema("path", path={"type": "string", "minLength": 1, "description": "輸出的 .dxf 檔完整路徑"}, sheet_id=_SHEET_ID),
            _cmd_drawing_export_dxf, touches_files=True,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    """Register the drawing commands (idempotent)."""
    from shincad.drawing import (
        annotation_commands, bom_options, cutlist_table, dsketch, layers, sheet_format, view_commands, weld_symbols,
    )

    wave_al = [*sheet_format.specs(), *layers.specs(), *dsketch.specs(), *weld_symbols.specs(), *bom_options.specs()]
    for command in [*_specs(), *view_commands.specs(), *annotation_commands.specs(), *cutlist_table.specs(), *wave_al]:
        try:
            registry.register(command)
        except DuplicateCommandError:
            pass
