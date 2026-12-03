"""圖層 (layers) of a drawing: name, colour, line type, visible and print flags; items are assigned to a layer.

``drawing["layers"]`` is a list of ``{"name", "color": "#rrggbb", "linetype", "visible", "print"}``. An item (dimension,
centre mark, note, balloon, symbol, table, drawing-sketch entity) joins a layer with a ``"layer": name`` field; the sheet
renderer then moves its primitives onto that layer, so the DXF export writes real layers and the PDF export leaves out the
layers that do not print. Hidden layers are not drawn at all. Items without a layer keep the built-in layers of
:data:`shincad.drawing.prims.LAYERS`.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandSpec
from shincad.drawing import commands as C
from shincad.drawing.prims import LAYERS, SheetRender

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = [
    "LAYER_LINETYPES", "OWNER_COLLECTIONS", "apply_layers", "layer_names", "next_item_id", "printable", "specs", "user_layers",
]

LAYER_LINETYPES = ("continuous", "dashed", "center")
LAYER_LINETYPE_LABELS = {"continuous": "實線", "dashed": "虛線", "center": "中心線"}
#: Owner prefix of a primitive -> the ``drawing_data`` list holding the item.
OWNER_COLLECTIONS = {
    "dim": "dimensions", "mark": "marks", "note": "notes", "balloon": "balloons", "anno": "annotations", "table": "tables",
    "dsk": "sketch_items",
}
_BAD_CHARS = re.compile(r'[<>/\\":;?*|=,`]')
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def user_layers(drawing: dict[str, Any]) -> list[dict[str, Any]]:
    return drawing.setdefault("layers", [])


def layer_names(drawing: dict[str, Any]) -> list[str]:
    return [layer["name"] for layer in drawing.get("layers", [])]


def next_item_id(items: list[dict[str, Any]], prefix: str) -> str:
    """``prefix`` + the next number not used in ``items`` (own ids: the document's counters do not know these lists)."""
    used = {str(i.get("id", "")) for i in items}
    n = 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


def _find(drawing: dict[str, Any], name: str) -> dict[str, Any]:
    for layer in drawing.get("layers", []):
        if layer["name"] == name:
            return layer
    raise CommandError(f"找不到圖層「{name}」（可用：{'、'.join(layer_names(drawing)) or '尚未建立圖層'}）")


def _check_name(drawing: dict[str, Any], name: str, *, current: str = "") -> str:
    name = str(name).strip()
    if not name or len(name) > 40 or _BAD_CHARS.search(name):
        raise CommandError('圖層名稱必須是 1～40 字元，不可含 < > / \\ " : ; ? * | = , 這些符號')
    if name.upper() in LAYERS:
        raise CommandError(f"「{name}」是內建圖層的名稱，請換一個")
    if name != current and name in layer_names(drawing):
        raise CommandError(f"已經有名為「{name}」的圖層")
    return name


def _color(value: Any) -> str:
    text = str(value).strip()
    if not _HEX.fullmatch(text):
        raise CommandError("圖層顏色必須是 #RRGGBB 的寫法，例如 #ff0000")
    return text.lower()


def _linetype(value: Any) -> str:
    if value not in LAYER_LINETYPES:
        raise CommandError(f"線型必須是 {'、'.join(LAYER_LINETYPES)}")
    return str(value)


# -- applying ---------------------------------------------------------------------------------------------------------------


def _owner_layer_map(drawing: dict[str, Any], defined: dict[str, dict[str, Any]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for prefix, name in OWNER_COLLECTIONS.items():
        for item in drawing.get(name, []):
            layer = item.get("layer")
            if layer and layer in defined and item.get("id"):
                out[f"{prefix}:{item['id']}"] = layer
    return out


def apply_layers(drawing: dict[str, Any], result: SheetRender) -> None:
    """Move the primitives of assigned items to their layer (linetype of the layer) and drop those of hidden layers."""
    defined = {layer["name"]: layer for layer in drawing.get("layers", [])}
    result.layers = {name: {k: v for k, v in layer.items() if k != "name"} for name, layer in defined.items()}
    if not defined:
        return
    owners = _owner_layer_map(drawing, defined)
    if not owners:
        return
    prims = []
    hidden_owners = {owner for owner, name in owners.items() if not defined[name].get("visible", True)}
    for prim in result.prims:
        name = owners.get(prim.owner)
        if name is None:
            prims.append(prim)
            continue
        if prim.owner in hidden_owners:
            continue
        layer = defined[name]
        style = layer.get("linetype", "continuous")
        prims.append(replace(prim, layer=name, style=style if style != "continuous" and prim.kind != "text" else prim.style))
    result.prims = prims
    for entity_index, entity in enumerate(result.dim_entities):
        name = owners.get(entity.owner)
        if name is not None:
            result.dim_entities[entity_index] = replace(entity, layer=name)
    result.dim_entities = [e for e in result.dim_entities if e.owner not in hidden_owners]


def printable(render: SheetRender) -> SheetRender:
    """A copy of ``render`` without the primitives of layers whose 列印 flag is off (for PDF)."""
    silent = {name for name, layer in render.layers.items() if not layer.get("print", True)}
    if not silent:
        return render
    return replace(render, prims=[p for p in render.prims if p.layer not in silent], dim_entities=[e for e in render.dim_entities if e.layer not in silent])


# -- commands ---------------------------------------------------------------------------------------------------------------


def _cmd_layer_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    layer = {
        "name": _check_name(drawing, params["name"]), "color": _color(params.get("color", "#000000")),
        "linetype": _linetype(params.get("linetype", "continuous")), "visible": bool(params.get("visible", True)),
        "print": bool(params.get("print", True)),
    }
    user_layers(drawing).append(layer)
    return {"name": layer["name"]}


def _cmd_layer_edit(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    layer = _find(drawing, params["name"])
    old = layer["name"]
    if params.get("new_name") is not None:
        layer["name"] = _check_name(drawing, params["new_name"], current=old)
        for name in OWNER_COLLECTIONS.values():
            for item in drawing.get(name, []):
                if item.get("layer") == old:
                    item["layer"] = layer["name"]
    if params.get("color") is not None:
        layer["color"] = _color(params["color"])
    if params.get("linetype") is not None:
        layer["linetype"] = _linetype(params["linetype"])
    for key in ("visible", "print"):
        if params.get(key) is not None:
            layer[key] = bool(params[key])
    return {"name": layer["name"]}


def _cmd_layer_delete(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    layer = _find(drawing, params["name"])
    cleared = 0
    for name in OWNER_COLLECTIONS.values():
        for item in drawing.get(name, []):
            if item.get("layer") == layer["name"]:
                item.pop("layer")
                cleared += 1
    user_layers(drawing).remove(layer)
    return {"released_items": cleared}


def find_item(drawing: dict[str, Any], owner: str) -> dict[str, Any]:
    """The item an owner string like ``dim:dim3`` stands for; CommandError (zh-TW) when it is unknown."""
    prefix, _, item_id = str(owner).partition(":")
    name = OWNER_COLLECTIONS.get(prefix)
    if name is None or not item_id:
        raise CommandError(f"項目 {owner!r} 不能指定圖層（可用的寫法：{'、'.join(p + ':id' for p in OWNER_COLLECTIONS)}）")
    for item in drawing.get(name, []):
        if item.get("id") == item_id:
            return item
    raise CommandError(f"找不到項目 {owner!r}")


def _cmd_layer_assign(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    layer = params["layer"]
    if layer:
        _find(drawing, layer)
    items = [find_item(drawing, owner) for owner in params["items"]]
    for item in items:
        if layer:
            item["layer"] = layer
        else:
            item.pop("layer", None)
    return {"assigned": len(items), "layer": layer}


def specs() -> list[CommandSpec]:
    layer_name = {"type": "string", "minLength": 1, "description": "圖層名稱"}
    color = {"type": "string", "description": "顏色 #RRGGBB（螢幕與 DXF 圖層顏色；DXF 取最接近的 AutoCAD 色號）"}
    linetype = {"type": "string", "enum": list(LAYER_LINETYPES), "description": "線型：continuous 實線、dashed 虛線、center 中心線（該圖層上的項目都用這個線型）"}
    visible = {"type": "boolean", "description": "是否顯示（關閉後該圖層上的項目不畫，也不輸出）"}
    printing = {"type": "boolean", "description": "是否列印（關閉＝PDF 不輸出；DXF 圖層標成不列印；螢幕仍顯示）"}

    def spec(name: str, description: str, label: str, schema: dict, handler) -> CommandSpec:  # type: ignore[no-untyped-def]
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, drawing_only=True)

    return [
        spec(
            "layer_add",
            "新增工程圖圖層（名稱、顏色、線型、顯示、列印）。名稱不可與內建圖層（VISIBLE、HIDDEN、DIMENSIONS…）相同。用 layer_assign 把尺寸、註解、符號等項目放進圖層。",
            "新增圖層",
            C._schema("name", name=layer_name, color=color, linetype=linetype, visible=visible, print=printing),
            _cmd_layer_add,
        ),
        spec(
            "layer_edit", "修改圖層：new_name 改名（已指定的項目跟著改）、color、linetype、visible、print。", "編輯圖層",
            C._schema("name", name=layer_name, new_name={"type": "string", "minLength": 1}, color=color, linetype=linetype, visible=visible, print=printing),
            _cmd_layer_edit,
        ),
        spec(
            "layer_delete", "刪除圖層；放在這個圖層上的項目回到預設圖層。", "刪除圖層", C._schema("name", name=layer_name), _cmd_layer_delete,
        ),
        spec(
            "layer_assign",
            "把項目指定到圖層（layer 為空字串＝回到預設圖層）。items 是項目的 owner 字串：dim:尺寸id、mark:符號線id、note:註解id、balloon:零件號球id、"
            "anno:符號標註id（含熔接符號）、table:表格id、dsk:工程圖草圖圖元id。",
            "指定圖層",
            C._schema(
                "items", "layer", items={"type": "array", "minItems": 1, "items": {"type": "string"}, "description": "項目，例如 [\"dim:dim1\", \"note:note2\"]"},
                layer={"type": "string", "description": "圖層名稱；空字串＝取消指定"},
            ),
            _cmd_layer_assign,
        ),
    ]
