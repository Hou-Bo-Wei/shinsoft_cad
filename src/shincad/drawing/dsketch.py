"""工程圖草圖 (drawing sketch): plain 2D entities drawn on a sheet or inside a view (line, rectangle, circle, arc, text, hatch).

``drawing["sketch_items"]`` holds ``{"id": "dskN", "kind", "sheet" | "view", ...}``. An entity with a ``view`` is in the
view's model coordinates (it moves, scales and follows the view); one with only a ``sheet`` is in paper millimetres.
Text heights, line widths and hatch spacing are always paper millimetres.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable

from shincad.core.commands import CommandError, CommandSpec
from shincad.drawing import commands as C
from shincad.drawing import geom2d
from shincad.drawing import prims as P
from shincad.drawing.layers import next_item_id
from shincad.drawing.prims import Prim

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["HATCH_DEFAULTS", "KINDS", "KIND_LABELS", "dsketch_prims", "item_summary", "specs"]

Vec2 = tuple[float, float]
KINDS = ("line", "rect", "circle", "arc", "text", "hatch")
KIND_LABELS = {"line": "直線", "rect": "矩形", "circle": "圓", "arc": "圓弧", "text": "文字", "hatch": "填充範圍"}
HATCH_DEFAULTS = {"angle": 45.0, "spacing": 3.0}
_STYLES = ("continuous", "dashed", "center")
_WIDTH = 0.35


def _ngon(center: Vec2, radius: float, count: int = 72) -> list[Vec2]:
    return [(center[0] + radius * math.cos(2 * math.pi * i / count), center[1] + radius * math.sin(2 * math.pi * i / count)) for i in range(count + 1)]


def _rect_points(p1: Any, p2: Any) -> list[Vec2]:
    (x1, y1), (x2, y2) = p1, p2
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def dsketch_prims(item: dict[str, Any], to_paper: Callable[[Vec2], Vec2], scale: float = 1.0) -> list[Prim]:
    """The primitives of one sketch entity. ``to_paper`` maps its coordinates to the sheet, ``scale`` is the view scale (1 on a sheet)."""
    owner = f"dsk:{item['id']}"
    kind = item.get("kind")
    style = item.get("style", "continuous")
    layer = "VISIBLE"
    if kind == "line":
        return [P.line(layer, to_paper(tuple(item["p1"])), to_paper(tuple(item["p2"])), style=style, width=_WIDTH, owner=owner)]  # type: ignore[arg-type]
    if kind == "rect":
        return [P.poly(layer, [to_paper(p) for p in _rect_points(item["p1"], item["p2"])], closed=True, style=style, width=_WIDTH, owner=owner)]
    if kind == "circle":
        return [P.circle(layer, to_paper(tuple(item["center"])), float(item["radius"]) * scale, style=style, width=_WIDTH, owner=owner)]  # type: ignore[arg-type]
    if kind == "arc":
        return [P.arc(layer, to_paper(tuple(item["center"])), float(item["radius"]) * scale, float(item["start"]), float(item["end"]), style=style, width=_WIDTH, owner=owner)]  # type: ignore[arg-type]
    if kind == "text":
        return [P.text("TEXT", to_paper(tuple(item["pos"])), str(item.get("text", "")), height=float(item.get("height", 3.5)), anchor=item.get("anchor", "bl"), owner=owner)]  # type: ignore[arg-type]
    if kind == "hatch":
        if item.get("pts"):
            loop = [to_paper(tuple(p)) for p in item["pts"]]  # type: ignore[arg-type]
        else:
            loop = [to_paper(p) for p in _ngon(tuple(item["center"]), float(item["radius"]))]  # type: ignore[arg-type]
        out = [P.poly(layer, loop, closed=True, width=_WIDTH, owner=owner)]
        closed = loop + [loop[0]]
        for a, b in geom2d.hatch_lines([closed], float(item.get("spacing", 3.0)), float(item.get("angle", 45.0))):
            out.append(P.line("HATCH", a, b, width=0.18, owner=owner))
        return out
    return []


def item_summary(item: dict[str, Any]) -> str:
    label = KIND_LABELS.get(item.get("kind", ""), "草圖")
    if item.get("kind") == "text":
        return f"草圖文字：{str(item.get('text', ''))[:12]}"
    return f"草圖{label}"


# -- commands -----------------------------------------------------------------------------------------------------------


def _geometry(kind: str, params: dict) -> dict[str, Any]:
    """The geometry fields of ``kind`` from the command parameters (CommandError, zh-TW, when something is missing)."""
    pt = C._point

    def need(*names: str) -> None:
        missing = [n for n in names if params.get(n) is None]
        if missing:
            raise CommandError(f"{KIND_LABELS[kind]}需要參數 {'、'.join(missing)}")

    if kind in ("line", "rect"):
        need("p1", "p2")
        a, b = pt(params["p1"], "p1"), pt(params["p2"], "p2")
        if math.dist(a, b) < 1e-6 or (kind == "rect" and (abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6)):
            raise CommandError("兩個點太近或重合，畫不出圖元")
        return {"p1": a, "p2": b}
    if kind in ("circle", "arc"):
        need("center", "radius")
        radius = float(params["radius"])
        if radius <= 0:
            raise CommandError("半徑必須大於 0")
        out: dict[str, Any] = {"center": pt(params["center"], "center"), "radius": radius}
        if kind == "arc":
            need("start", "end")
            out["start"], out["end"] = float(params["start"]), float(params["end"])
            if abs((out["end"] - out["start"]) % 360.0) < 1e-6:
                raise CommandError("圓弧的起點與終點角度相同；要整圓請用圓")
        return out
    if kind == "text":
        need("position", "text")
        if not str(params["text"]).strip():
            raise CommandError("文字不可為空")
        return {"pos": pt(params["position"], "position"), "text": str(params["text"]), "height": float(params.get("height", 3.5)), "anchor": params.get("anchor", "bl")}
    need_either = params.get("points") or (params.get("center") is not None and params.get("radius") is not None)
    if not need_either:
        raise CommandError("填充範圍需要 points（至少 3 個點的封閉多邊形）或 center＋radius（圓形範圍）")
    out = {"angle": float(params.get("angle", HATCH_DEFAULTS["angle"])), "spacing": float(params.get("spacing", HATCH_DEFAULTS["spacing"]))}
    if out["spacing"] <= 0.2:
        raise CommandError("填充線間距必須大於 0.2 mm")
    if params.get("points"):
        points = [pt(p, "points") for p in params["points"]]
        if len(points) < 3:
            raise CommandError("填充範圍至少要 3 個點")
        out["pts"] = points
    else:
        if float(params["radius"]) <= 0:
            raise CommandError("半徑必須大於 0")
        out["center"], out["radius"] = pt(params["center"], "center"), float(params["radius"])
    return out


def _cmd_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    kind = params["kind"]
    if kind not in KINDS:
        raise CommandError(f"圖元種類必須是 {'、'.join(KINDS)}")
    fields: dict[str, Any] = {"kind": kind, **_geometry(kind, params)}
    if params.get("style") is not None:
        if params["style"] not in _STYLES:
            raise CommandError(f"線型必須是 {'、'.join(_STYLES)}")
        fields["style"] = params["style"]
    if params.get("view_id"):
        C._lookup(drawing, "views", params["view_id"])
        fields["view"] = params["view_id"]
    else:
        fields["sheet"] = C._sheet(drawing, params.get("sheet_id"))["id"]
    items = drawing.setdefault("sketch_items", [])
    item = {"id": next_item_id(items, "dsk"), **fields}
    items.append(item)
    return {"item_id": item["id"]}


def _item(drawing: dict[str, Any], item_id: str) -> dict[str, Any]:
    for item in drawing.get("sketch_items", []):
        if item["id"] == item_id:
            return item
    raise CommandError(f"找不到工程圖草圖圖元 {item_id!r}")


def _cmd_edit(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    item = _item(drawing, params["item_id"])
    kind = item["kind"]
    if params.get("move") is not None:  # translate by a vector (the GUI drag)
        dx, dy = C._point(params["move"], "move")
        for key in ("p1", "p2", "center", "pos"):
            if key in item:
                item[key] = [item[key][0] + dx, item[key][1] + dy]
        if "pts" in item:
            item["pts"] = [[p[0] + dx, p[1] + dy] for p in item["pts"]]
    merged = {**{"position": item.get("pos"), "points": item.get("pts")}, **item, **{k: v for k, v in params.items() if v is not None and k != "move"}}
    geometry_keys = ("p1", "p2", "center", "radius", "start", "end", "position", "text", "height", "points")
    if kind != "hatch" or any(params.get(k) is not None for k in ("points", "center", "radius")):
        geometry = _geometry(kind, merged) if any(params.get(k) is not None for k in (*geometry_keys, "angle", "spacing")) else {}
        for key in ("pos", "pts", "p1", "p2", "center", "radius", "start", "end", "text", "height", "anchor", "angle", "spacing"):
            if key in geometry:
                item[key] = geometry[key]
    else:  # a hatch whose outline stays: only the fill lines change
        geometry = _geometry(kind, merged)  # validates the spacing
        item["angle"], item["spacing"] = geometry["angle"], geometry["spacing"]
    if params.get("style") is not None:
        if params["style"] not in _STYLES:
            raise CommandError(f"線型必須是 {'、'.join(_STYLES)}")
        item["style"] = params["style"]
    return {"item_id": item["id"]}


def _cmd_delete(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    drawing["sketch_items"].remove(_item(drawing, params["item_id"]))
    return {}


def specs() -> list[CommandSpec]:
    pt = {**C._VEC2, "description": "座標 [x, y]：在視圖裡是視圖模型座標（mm，隨視圖移動），在圖紙上是圖紙座標（mm）"}

    def spec(name: str, description: str, label: str, schema: dict, handler) -> CommandSpec:  # type: ignore[no-untyped-def]
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, drawing_only=True)

    return [
        spec(
            "drawing_sketch_add",
            "在工程圖上畫 2D 草圖圖元：kind=line（p1、p2）、rect（p1、p2 對角）、circle（center、radius）、arc（center、radius、start、end 角度，逆時針）、"
            "text（position、text、height 預設 3.5）、hatch 填充範圍（points 封閉多邊形，或 center＋radius；angle、spacing 為填充線角度與圖紙間距 mm）。"
            "給 view_id＝畫在視圖裡（座標是視圖模型座標，圖元跟著視圖移動、縮放）；否則畫在圖紙（sheet_id 省略＝第一張）上，座標是圖紙 mm。回傳 data.item_id。",
            "工程圖草圖",
            C._schema(
                "kind", kind={"type": "string", "enum": list(KINDS)}, view_id=C._VIEW_ID, sheet_id=C._SHEET_ID, p1=pt, p2=pt, center=pt,
                radius={"type": "number", "exclusiveMinimum": 0}, start={"type": "number"}, end={"type": "number"}, position=pt,
                text={"type": "string"}, height={"type": "number", "minimum": 0.5, "maximum": 50},
                anchor={"type": "string", "enum": ["bl", "bc", "br", "ml", "mc", "mr", "tl", "tc", "tr"]},
                points={"type": "array", "items": C._VEC2, "minItems": 3}, angle={"type": "number"}, spacing={"type": "number", "minimum": 0.3},
                style={"type": "string", "enum": list(_STYLES)},
            ),
            _cmd_add,
        ),
        spec(
            "drawing_sketch_edit",
            "修改工程圖草圖圖元：改幾何參數（同 drawing_sketch_add 的欄位）、style 線型、填充的 angle／spacing，或 move＝[dx, dy] 整個平移（座標系同圖元）。",
            "編輯工程圖草圖",
            C._schema(
                "item_id", item_id={"type": "string", "description": "草圖圖元 id（dskN）"}, move=pt, p1=pt, p2=pt, center=pt, radius={"type": "number", "exclusiveMinimum": 0},
                start={"type": "number"}, end={"type": "number"}, position=pt, text={"type": "string"}, height={"type": "number", "minimum": 0.5},
                points={"type": "array", "items": C._VEC2, "minItems": 3}, angle={"type": "number"}, spacing={"type": "number", "minimum": 0.3},
                style={"type": "string", "enum": list(_STYLES)},
            ),
            _cmd_edit,
        ),
        spec("drawing_sketch_delete", "刪除工程圖草圖圖元。", "刪除工程圖草圖", C._schema("item_id", item_id={"type": "string"}), _cmd_delete),
    ]
