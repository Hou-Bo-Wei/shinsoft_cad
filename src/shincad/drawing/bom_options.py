"""材料明細表選項 (BOM options) of a drawing table: layout (top level / parts only / indented), editable columns and custom columns.

A BOM table (``kind: "bom"``) without ``table["bom"]`` is the original four-column table. With options::

    table["bom"] = {"mode": "top" | "parts" | "indented",
                    "columns": [{"key": "item" | "name" | "qty" | "description" | "material" | "file" | "custom:<name>", "title": ..., "width": mm}],
                    "values": {"<part path>": {"<column key>": "text"}}}

The rows come from :func:`shincad.assembly.bom.build_bom`; ``values`` holds typed cells (custom columns, or overrides of
description / material / name), keyed by the row's file path.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandSpec
from shincad.drawing import commands as C

if TYPE_CHECKING:
    from shincad.core.document import Document
    from shincad.drawing.source import ModelSource

__all__ = ["BASE_COLUMNS", "BOM_MODE_LABELS", "BOM_MODES", "DEFAULT_COLUMNS", "table_columns", "table_data", "specs"]

BOM_MODES = ("top", "parts", "indented")
BOM_MODE_LABELS = {"top": "只有最上層", "parts": "只有零件（展開子組合件）", "indented": "縮排（子組合件的零組件接在下面）"}
#: key -> (title, width mm)
BASE_COLUMNS = {
    "item": ("項次", 12.0), "name": ("零件名稱", 58.0), "qty": ("數量", 14.0), "description": ("說明", 40.0), "material": ("材質", 30.0), "file": ("檔案", 52.0),
}
DEFAULT_COLUMNS = ("item", "name", "qty", "file")
CUSTOM_PREFIX = "custom:"
_OVERRIDABLE = ("name", "description", "material", "file")


def options_of(table: dict[str, Any]) -> dict[str, Any] | None:
    options = table.get("bom")
    return options if isinstance(options, dict) else None


def column_title(key: str) -> str:
    return BASE_COLUMNS[key][0] if key in BASE_COLUMNS else key[len(CUSTOM_PREFIX):]


def table_columns(table: dict[str, Any]) -> list[dict[str, Any]]:
    """The columns of a BOM table as ``{"key", "title", "width"}`` (the defaults when it has no options)."""
    options = options_of(table) or {}
    columns = options.get("columns")
    if not columns:
        columns = [{"key": k} for k in DEFAULT_COLUMNS]
    out = []
    for column in columns:
        key = column["key"]
        title, width = BASE_COLUMNS.get(key, (column_title(key), 30.0))
        out.append({"key": key, "title": column.get("title") or title, "width": float(column.get("width") or width)})
    return out


def _cell(row: Any, key: str, values: dict[str, dict[str, str]]) -> str:
    typed = values.get(row.path, {})
    if key in typed:
        return typed[key]
    if key.startswith(CUSTOM_PREFIX):
        return ""
    if key == "item":
        return row.item
    if key == "name":
        return "　" * row.level + row.name
    if key == "qty":
        return str(row.qty)
    return str(getattr(row, key, ""))


def bom_rows(source: "ModelSource", mode: str) -> list[Any]:
    """The BOM rows (``shincad.assembly.bom.BomRow``) of the drawing's assembly in ``mode`` (none for a part drawing)."""
    if source.assembly is None:
        return []
    from shincad.assembly.bom import build_bom

    return build_bom(source.assembly, mode)


def table_data(drawing: dict[str, Any], table: dict[str, Any], source: "ModelSource") -> tuple[list[float], list[list[str]]]:
    from shincad.drawing.bom import BOM_COLUMNS, bom_table

    options = options_of(table)
    if options is None:
        return [w for _h, w, _k in BOM_COLUMNS], bom_table(source)
    columns = table_columns(table)
    values = options.get("values") or {}
    rows = [[c["title"] for c in columns]]
    for row in bom_rows(source, options.get("mode", "top")):
        rows.append([_cell(row, c["key"], values) for c in columns])
    return [c["width"] for c in columns], rows


# -- commands ------------------------------------------------------------------------------------------------------------------


def _bom_table(drawing: dict[str, Any], table_id: str) -> dict[str, Any]:
    table = C._lookup(drawing, "tables", table_id)
    if table.get("kind") != "bom":
        raise CommandError("這個表格不是材料明細表")
    return table


def _column(entry: Any) -> dict[str, Any]:
    spec = {"key": entry} if isinstance(entry, str) else dict(entry)
    key = str(spec.get("key", "")).strip()
    if key not in BASE_COLUMNS and not (key.startswith(CUSTOM_PREFIX) and len(key) > len(CUSTOM_PREFIX)):
        raise CommandError(f"欄位 {key!r} 不存在（可用：{'、'.join(BASE_COLUMNS)}，或 custom:自訂名稱）")
    out: dict[str, Any] = {"key": key}
    if spec.get("title"):
        out["title"] = str(spec["title"])
    if spec.get("width") is not None:
        width = float(spec["width"])
        if width < 6:
            raise CommandError("欄寬至少 6 mm")
        out["width"] = width
    return out


def _cmd_bom_options_set(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = _bom_table(drawing, params["table_id"])
    if params.get("reset"):
        table.pop("bom", None)
        return {"table_id": table["id"]}
    options = table.setdefault("bom", {"mode": "top", "columns": [{"key": k} for k in DEFAULT_COLUMNS], "values": {}})
    if params.get("mode") is not None:
        if params["mode"] not in BOM_MODES:
            raise CommandError(f"明細表方式必須是 {'、'.join(BOM_MODES)}")
        options["mode"] = params["mode"]
    if params.get("columns") is not None:
        columns = [_column(c) for c in params["columns"]]
        if not columns:
            raise CommandError("至少要有一個欄位")
        if len({c["key"] for c in columns}) != len(columns):
            raise CommandError("欄位不可重複")
        options["columns"] = columns
    options.setdefault("values", {})
    return {"table_id": table["id"], "mode": options["mode"], "columns": [c["key"] for c in options["columns"]]}


def _cmd_bom_cell_set(document: "Document", params: dict) -> dict:
    from shincad.drawing.source import source_for

    drawing = C._drawing(document)
    table = _bom_table(drawing, params["table_id"])
    options = table.setdefault("bom", {"mode": "top", "columns": [{"key": k} for k in DEFAULT_COLUMNS], "values": {}})
    key = str(params["column"])
    if key not in _OVERRIDABLE and not key.startswith(CUSTOM_PREFIX):
        raise CommandError(f"欄位 {key!r} 不能手動輸入（項次與數量由模型決定；可輸入 {'、'.join(_OVERRIDABLE)} 或 custom:自訂名稱）")
    row = next((r for r in bom_rows(source_for(drawing), options.get("mode", "top")) if r.item == str(params["item"])), None)
    if row is None:
        raise CommandError(f"明細表沒有項次 {params['item']!r}")
    values = options.setdefault("values", {}).setdefault(row.path, {})
    text = str(params.get("text", ""))
    if text:
        values[key] = text
    else:
        values.pop(key, None)
        if not values:
            options["values"].pop(row.path, None)
    return {"table_id": table["id"], "item": row.item, "column": key}


def specs() -> list[CommandSpec]:
    table_id = {"type": "string", "description": "材料明細表 id（可用 drawing_info 查詢）"}
    column = {
        "type": ["string", "object"],
        "properties": {"key": {"type": "string"}, "title": {"type": "string"}, "width": {"type": "number", "minimum": 6}},
        "description": "欄位：key 可用 " + "、".join(BASE_COLUMNS) + "，或 custom:自訂名稱；也可寫成 {key, title, width}",
    }
    return [
        CommandSpec(
            name="bom_options_set",
            description=(
                "設定材料明細表選項：mode＝top 只有最上層（子組合件算一列）、parts 只有零件（子組合件展開、數量相乘）、indented 縮排（子組合件的零組件接在它下面，項次 2.1、2.2）；"
                "columns＝要顯示的欄位與順序（項次 item、零件名稱 name、數量 qty、說明 description、材質 material、檔案 file，或 custom:自訂欄名；可用 {key,title,width} 改標題與欄寬）；"
                "reset＝true 還原成原本四欄的預設明細表。自訂欄與說明等文字用 bom_cell_set 輸入。"
            ),
            label="明細表選項",
            schema=C._schema(
                "table_id", table_id=table_id, mode={"type": "string", "enum": list(BOM_MODES)}, columns={"type": "array", "items": column, "minItems": 1},
                reset={"type": "boolean"},
            ),
            handler=_cmd_bom_options_set,
            drawing_only=True,
        ),
        CommandSpec(
            name="bom_cell_set",
            description="輸入材料明細表某一列的文字：item 是項次（如 \"2\" 或 \"2.1\"），column 是 description／material／name／file 或 custom:自訂欄名；text 空字串＝清除輸入（回到模型的值）。同一個檔案的列共用輸入。",
            label="明細表儲存格",
            schema=C._schema(
                "table_id", "item", "column", table_id=table_id, item={"type": "string"}, column={"type": "string"}, text={"type": "string"},
            ),
            handler=_cmd_bom_cell_set,
            drawing_only=True,
        ),
    ]
