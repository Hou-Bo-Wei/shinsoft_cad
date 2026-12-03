"""Commands of the drawing symbols and tables (Wave W): surface finish, geometric tolerance, datum feature, dimension
tolerance, hole table, revision table and general tables. Registered by ``shincad.drawing.commands.register_commands``.
"""

from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandSpec
from shincad.drawing import commands as C
from shincad.drawing.model import collection
from shincad.drawing.render import border_rect
from shincad.drawing.symbols import GDT_SYMBOLS, MACHINING_LABELS
from shincad.drawing.tables import HOLE_COLUMNS, REVISION_COLUMNS, next_revision

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["specs"]

_VEC2 = C._VEC2
_MODIFIERS = ["", "M", "L"]
_DATUM = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "minLength": 1, "description": "基準代號，例如 A"},
        "modifier": {"type": "string", "enum": _MODIFIERS, "description": "基準的實體修飾：M 最大實體、L 最小實體、空字串＝無"},
    },
    "required": ["label"],
    "additionalProperties": False,
}


def _anno(document: "Document", drawing: dict[str, Any], view: dict[str, Any], kind: str, **fields: Any) -> dict[str, Any]:
    record = {"id": document.new_id("anno"), "view": view["id"], "kind": kind, **fields}
    collection(drawing, "annotations").append(record)
    return record


def _datums(value: Any) -> list[dict[str, str]]:
    out = []
    for entry in value or []:
        if isinstance(entry, str):
            entry = {"label": entry}
        label = str(entry.get("label", "")).strip()
        modifier = str(entry.get("modifier", ""))
        if not label:
            raise CommandError("基準代號不可為空")
        if modifier not in _MODIFIERS:
            raise CommandError("基準的修飾必須是 M、L 或空字串")
        out.append({"label": label, "modifier": modifier})
    if len(out) > 3:
        raise CommandError("特徵控制框最多三個基準")
    return out


# ---------------------------------------------------------------------------
# symbols


def _cmd_surface_finish_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    machining = params.get("machining", "required")
    if machining not in MACHINING_LABELS:
        raise CommandError(f"加工方式必須是 {'、'.join(MACHINING_LABELS)}")
    record = _anno(
        document, drawing, view, "surface_finish", pos=C._point(params["position"], "position"), angle=float(params.get("angle", 90.0)),
        ra=str(params.get("ra", "")), machining=machining, method=str(params.get("method", "")), lay=str(params.get("lay", "")),
        allowance=str(params.get("allowance", "")),
    )
    return {"annotation_id": record["id"]}


def _cmd_gdt_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    if params["symbol"] not in GDT_SYMBOLS:
        raise CommandError(f"幾何公差符號必須是 {'、'.join(GDT_SYMBOLS)}")
    if not str(params["tolerance"]).strip():
        raise CommandError("公差值不可為空")
    fields: dict[str, Any] = {
        "pos": C._point(params["position"], "position"), "symbol": params["symbol"], "tolerance": str(params["tolerance"]).strip(),
        "diameter": bool(params.get("diameter", False)), "modifier": params.get("modifier", ""), "datums": _datums(params.get("datums")),
    }
    if fields["modifier"] not in _MODIFIERS:
        raise CommandError("公差的實體修飾必須是 M、L 或空字串")
    if params.get("target") is not None:
        fields["target"] = C._point(params["target"], "target")
    record = _anno(document, drawing, view, "gdt", **fields)
    return {"annotation_id": record["id"]}


def _next_datum_label(drawing: dict[str, Any]) -> str:
    used = {a.get("label") for a in drawing.get("annotations", []) if a.get("kind") == "datum"}
    for code in range(ord("A"), ord("Z") + 1):
        if chr(code) not in used and chr(code) not in "IOQSXZ":
            return chr(code)
    return "A"


def _cmd_datum_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    fields: dict[str, Any] = {
        "pos": C._point(params["position"], "position"), "label": str(params.get("label") or _next_datum_label(drawing)).strip(),
    }
    if params.get("target") is not None:
        fields["target"] = C._point(params["target"], "target")
    record = _anno(document, drawing, view, "datum", **fields)
    return {"annotation_id": record["id"], "label": record["label"]}


_EDITABLE = {
    "surface_finish": ("angle", "ra", "machining", "method", "lay", "allowance"),
    "gdt": ("symbol", "tolerance", "diameter", "modifier", "datums"),
    "datum": ("label",),
    "weld": (),  # 熔接符號 is edited by weld_symbol_edit; annotation_edit only moves it
}


def _cmd_annotation_edit(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    record = C._lookup(drawing, "annotations", params["annotation_id"])
    kind = record["kind"]
    if params.get("position") is not None:
        record["pos"] = C._point(params["position"], "position")
    if params.get("target") is not None:
        if kind == "surface_finish":
            raise CommandError("表面粗糙度符號沒有引線目標點")
        record["target"] = C._point(params["target"], "target")
    if params.get("clear_target"):
        record.pop("target", None)
    for key in _EDITABLE[kind]:
        if params.get(key) is None:
            continue
        value = params[key]
        if key == "machining" and value not in MACHINING_LABELS:
            raise CommandError(f"加工方式必須是 {'、'.join(MACHINING_LABELS)}")
        if key == "symbol" and value not in GDT_SYMBOLS:
            raise CommandError(f"幾何公差符號必須是 {'、'.join(GDT_SYMBOLS)}")
        if key == "modifier" and value not in _MODIFIERS:
            raise CommandError("公差的實體修飾必須是 M、L 或空字串")
        if key == "datums":
            value = _datums(value)
        elif key == "angle":
            value = float(value)
        elif key == "diameter":
            value = bool(value)
        else:
            value = str(value)
        record[key] = value
    return {"annotation_id": record["id"]}


def _cmd_annotation_delete(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    drawing["annotations"].remove(C._lookup(drawing, "annotations", params["annotation_id"]))
    return {}


def _cmd_dimension_tolerance_set(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    dim = C._lookup(drawing, "dimensions", params["dimension_id"])
    kind = params["kind"]
    if kind == "none":
        dim.pop("tol", None)
        return {"dimension_id": dim["id"]}
    if dim["type"] == "callout":
        raise CommandError("孔／圓角／倒角標註不能加尺寸公差，請改用取代文字")
    tol: dict[str, Any] = {"kind": kind}
    if kind == "fit":
        fit = str(params.get("fit", "")).strip()
        if not fit:
            raise CommandError("配合公差需要 fit，例如 H7/g6")
        tol["fit"] = fit
    else:
        if params.get("upper") is None:
            raise CommandError("需要 upper（上偏差；對稱公差為 ± 的值）")
        tol["upper"] = float(params["upper"])
        if kind in ("bilateral", "limit"):
            if params.get("lower") is None:
                raise CommandError("雙向公差與極限尺寸需要 lower（下偏差，負值代表比基本尺寸小）")
            tol["lower"] = float(params["lower"])
            if tol["lower"] > tol["upper"]:
                raise CommandError("下偏差 lower 不可大於上偏差 upper")
        elif tol["upper"] < 0:
            tol["upper"] = abs(tol["upper"])
    dim["tol"] = tol
    return {"dimension_id": dim["id"]}


# ---------------------------------------------------------------------------
# tables


def _sheet_of_view(drawing: dict[str, Any], view: dict[str, Any]) -> dict[str, Any]:
    return C._lookup(drawing, "sheets", view["sheet"])


def _cmd_hole_table_add(document: "Document", params: dict) -> dict:
    from shincad.drawing.tables import hole_entries

    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    source = C._source(drawing)
    if source.part is None and source.shape is None:
        raise CommandError("孔表需要零件或組合件模型")
    sheet = _sheet_of_view(drawing, view)
    if not hole_entries(drawing, view, source):
        raise CommandError("這個視圖上找不到孔（孔特徵或圓孔）")
    x0, y0, x1, y1 = border_rect(sheet)
    table: dict[str, Any] = {
        "id": document.new_id("table"), "sheet": sheet["id"], "kind": "hole", "view": view["id"], "anchor": "tl",
        "pos": C._point(params["position"], "position") if params.get("position") is not None else [x1 - sum(w for _h, w in HOLE_COLUMNS), y1 - 50.0],
    }
    if params.get("origin") is not None:
        table["origin"] = C._point(params["origin"], "origin")
    collection(drawing, "tables").append(table)
    return {"table_id": table["id"]}


def _cmd_hole_table_edit(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = C._lookup(drawing, "tables", params["table_id"])
    if table.get("kind") != "hole":
        raise CommandError("這不是孔表")
    if params.get("origin") is not None:
        table["origin"] = C._point(params["origin"], "origin")
    if params.get("clear_origin"):
        table.pop("origin", None)
    if params.get("view_id") is not None:
        view = C._lookup(drawing, "views", params["view_id"])
        if view["sheet"] != table["sheet"]:
            raise CommandError("孔表與視圖必須在同一張圖頁")
        table["view"] = view["id"]
        table.pop("origin", None)
    return {"table_id": table["id"]}


def _cmd_revision_table_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    sheet = C._sheet(drawing, params.get("sheet_id"))
    x0, y0, x1, y1 = border_rect(sheet)
    table = {
        "id": document.new_id("table"), "sheet": sheet["id"], "kind": "revision", "anchor": "tr",
        "pos": C._point(params["position"], "position") if params.get("position") is not None else [x1, y1],
        "columns": [[h, w] for h, w in REVISION_COLUMNS], "rows": [],
    }
    collection(drawing, "tables").append(table)
    return {"table_id": table["id"]}


def _editable_table(drawing: dict[str, Any], table_id: str) -> dict[str, Any]:
    table = C._lookup(drawing, "tables", table_id)
    if table.get("kind") not in ("revision", "general"):
        raise CommandError("只有修訂表與一般表格的儲存格可以編輯")
    return table


def _cmd_revision_row_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = _editable_table(drawing, params["table_id"])
    if table["kind"] != "revision":
        raise CommandError("這不是修訂表")
    rows = table.setdefault("rows", [])
    row = [
        str(params.get("rev") or next_revision(rows)), str(params.get("description", "")),
        str(params.get("date") or date.today().strftime("%Y-%m-%d")), str(params.get("approved", "")),
    ]
    rows.append(row)
    return {"table_id": table["id"], "row": len(rows), "rev": row[0]}


def _cmd_general_table_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    sheet = C._sheet(drawing, params.get("sheet_id"))
    rows, cols = int(params.get("rows", 3)), int(params.get("columns", 3))
    if rows < 1 or cols < 1 or rows > 60 or cols > 12:
        raise CommandError("表格需要 1～60 列、1～12 欄（列數不含標題列）")
    widths = [float(w) for w in params.get("column_widths") or []]
    if widths and len(widths) != cols:
        raise CommandError("column_widths 的數量必須等於欄數")
    widths = widths or [30.0] * cols
    if any(w < 5 for w in widths):
        raise CommandError("欄寬不可小於 5 mm")
    headers = [str(h) for h in params.get("headers") or []]
    x0, y0, x1, y1 = border_rect(sheet)
    table = {
        "id": document.new_id("table"), "sheet": sheet["id"], "kind": "general", "anchor": "tl",
        "pos": C._point(params["position"], "position") if params.get("position") is not None else [x0 + 15.0, y1 - 15.0],
        "columns": [[headers[i] if i < len(headers) else f"欄{i + 1}", widths[i]] for i in range(cols)],
        "rows": [["" for _ in range(cols)] for _ in range(rows)],
    }
    collection(drawing, "tables").append(table)
    return {"table_id": table["id"]}


def _cmd_table_cell_set(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = _editable_table(drawing, params["table_id"])
    row, column = int(params["row"]), int(params["column"])
    if not 0 <= column < len(table["columns"]):
        raise CommandError(f"欄 {column} 超出範圍（0～{len(table['columns']) - 1}）")
    text = str(params["text"])
    if row == 0:
        table["columns"][column][0] = text
    elif 1 <= row <= len(table["rows"]):
        table["rows"][row - 1][column] = text
    else:
        raise CommandError(f"列 {row} 超出範圍（0 是標題列，1～{len(table['rows'])} 是資料列）")
    return {"table_id": table["id"]}


def _cmd_table_row_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = _editable_table(drawing, params["table_id"])
    rows = table.setdefault("rows", [])
    count = len(table["columns"])
    cells = [str(c) for c in params.get("cells") or []][:count]
    row = cells + [""] * (count - len(cells))
    index = int(params["index"]) if params.get("index") is not None else len(rows)
    if not 0 <= index <= len(rows):
        raise CommandError(f"插入位置 {index} 超出範圍（0～{len(rows)}）")
    rows.insert(index, row)
    return {"table_id": table["id"], "row": index + 1}


def _cmd_table_row_delete(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = _editable_table(drawing, params["table_id"])
    row = int(params["row"])
    if not 1 <= row <= len(table["rows"]):
        raise CommandError(f"列 {row} 超出範圍（1～{len(table['rows'])}；標題列不能刪除）")
    del table["rows"][row - 1]
    return {"table_id": table["id"]}


def _cmd_table_column_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = _editable_table(drawing, params["table_id"])
    if table["kind"] != "general":
        raise CommandError("修訂表的欄位是固定的")
    columns = table["columns"]
    index = int(params["index"]) if params.get("index") is not None else len(columns)
    if not 0 <= index <= len(columns) or len(columns) >= 12:
        raise CommandError("欄位插入位置超出範圍，或已達 12 欄上限")
    width = float(params.get("width", 30.0))
    if width < 5:
        raise CommandError("欄寬不可小於 5 mm")
    columns.insert(index, [str(params.get("header", f"欄{len(columns) + 1}")), width])
    for row in table["rows"]:
        row.insert(index, "")
    return {"table_id": table["id"], "column": index}


def _cmd_table_column_delete(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    table = _editable_table(drawing, params["table_id"])
    if table["kind"] != "general":
        raise CommandError("修訂表的欄位是固定的")
    column = int(params["column"])
    if not 0 <= column < len(table["columns"]):
        raise CommandError(f"欄 {column} 超出範圍")
    if len(table["columns"]) == 1:
        raise CommandError("表格至少要有一欄")
    del table["columns"][column]
    for row in table["rows"]:
        del row[column]
    return {"table_id": table["id"]}


# ---------------------------------------------------------------------------
# specs


def specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any, **flags: bool) -> CommandSpec:
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, drawing_only=True, **flags)

    schema = C._schema
    view_id = C._VIEW_ID
    table_id = {"type": "string", "description": "表格 id（可用 drawing_info 查詢）"}
    anno_id = {"type": "string", "description": "符號標註 id（可用 drawing_info 查詢）"}
    pos = {**_VEC2, "description": "位置（視圖模型座標 mm，符號隨視圖移動）"}
    return [
        spec(
            "surface_finish_add",
            "表面粗糙度符號：在視圖的表面上（position＝符號尖端落在表面上的點，視圖模型座標 mm）標註。"
            "angle：表面法線方向（度，預設 90＝表面朝上）；ra：粗糙度 Ra 值文字（例如 1.6）；machining：required 需去除材料加工（符號上有橫線）、"
            "any 基本符號（加工方式不限）、prohibited 不去除材料（符號內有圓）；method 加工方式文字（例如 研磨）；lay 紋理方向符號；allowance 加工餘量。回傳 data.annotation_id。",
            "表面粗糙度",
            schema(
                "view_id", "position", view_id=view_id, position=pos, angle={"type": "number", "description": "表面法線方向（度，預設 90）"},
                ra={"type": "string", "description": "Ra 值，例如 1.6"}, machining={"type": "string", "enum": list(MACHINING_LABELS), "description": "加工方式（預設 required）"},
                method={"type": "string"}, lay={"type": "string"}, allowance={"type": "string"},
            ),
            _cmd_surface_finish_add,
        ),
        spec(
            "gdt_add",
            "幾何公差（特徵控制框）：position 是框左邊中點的位置（視圖模型座標 mm），symbol 是特性符號"
            "（straightness 真直度、flatness 平面度、circularity 真圓度、cylindricity 圓柱度、line_profile 線輪廓度、surface_profile 面輪廓度、"
            "angularity 傾斜度、perpendicularity 垂直度、parallelism 平行度、position 位置度、concentricity 同心度、symmetry 對稱度、"
            "circular_runout 圓偏轉度、total_runout 總偏轉度），tolerance 公差值文字，diameter 公差帶是否加 Ø，modifier 公差的實體修飾（M 最大實體、L 最小實體），"
            "datums 最多三個基準（label＋modifier）。target：引線指向的點（省略＝不畫引線）。回傳 data.annotation_id。",
            "幾何公差",
            schema(
                "view_id", "position", "symbol", "tolerance", view_id=view_id, position=pos,
                symbol={"type": "string", "enum": list(GDT_SYMBOLS)}, tolerance={"type": "string", "minLength": 1, "description": "公差值，例如 0.05"},
                diameter={"type": "boolean", "description": "公差值前面加 Ø（圓形公差帶）"}, modifier={"type": "string", "enum": _MODIFIERS, "description": "M 最大實體、L 最小實體"},
                datums={"type": "array", "items": _DATUM, "maxItems": 3, "description": "基準，依序第一、第二、第三基準"},
                target={**_VEC2, "description": "引線指向的點（視圖模型座標 mm）"},
            ),
            _cmd_gdt_add,
        ),
        spec(
            "datum_add",
            "基準特徵符號：方框內寫基準代號（A、B、C…），以引線與實心三角形指向特徵（target，視圖模型座標 mm）；position 是方框中心。label 省略會自動取下一個未用的字母。回傳 data.annotation_id 與 label。",
            "基準特徵符號",
            schema("view_id", "position", view_id=view_id, position=pos, label={"type": "string", "minLength": 1}, target={**_VEC2, "description": "三角形尖端指向的點"}),
            _cmd_datum_add,
        ),
        spec(
            "annotation_edit",
            "修改表面粗糙度、幾何公差或基準特徵符號：position 移動（視圖模型座標）、target 改引線目標（clear_target 取消引線）；"
            "表面粗糙度可改 angle、ra、machining、method、lay、allowance；幾何公差可改 symbol、tolerance、diameter、modifier、datums；基準特徵可改 label。",
            "編輯符號標註",
            schema(
                "annotation_id", annotation_id=anno_id, position=_VEC2, target=_VEC2, clear_target={"type": "boolean"}, angle={"type": "number"},
                ra={"type": "string"}, machining={"type": "string", "enum": list(MACHINING_LABELS)}, method={"type": "string"}, lay={"type": "string"},
                allowance={"type": "string"}, symbol={"type": "string", "enum": list(GDT_SYMBOLS)}, tolerance={"type": "string"}, diameter={"type": "boolean"},
                modifier={"type": "string", "enum": _MODIFIERS}, datums={"type": "array", "items": _DATUM, "maxItems": 3}, label={"type": "string"},
            ),
            _cmd_annotation_edit,
        ),
        spec("annotation_delete", "刪除符號標註（表面粗糙度、幾何公差、基準特徵符號）。", "刪除符號標註", schema("annotation_id", annotation_id=anno_id), _cmd_annotation_delete),
        spec(
            "dimension_tolerance_set",
            "尺寸公差：kind=symmetric 對稱（50 ±0.1，upper 是 ± 的值）、bilateral 雙向（上標 +upper、下標 lower，lower 為負值＝比基本尺寸小）、"
            "limit 極限尺寸（直接顯示上下限：基本尺寸+upper 與 +lower）、fit 配合（在尺寸後加 fit 例如 H7/g6）、none 取消公差。"
            "DXF 輸出會把公差寫進 DIMENSION 的文字。",
            "尺寸公差",
            schema(
                "dimension_id", "kind", dimension_id={"type": "string"}, kind={"type": "string", "enum": ["none", "symmetric", "bilateral", "limit", "fit"]},
                upper={"type": "number", "description": "上偏差（對稱公差為 ± 的值）mm"}, lower={"type": "number", "description": "下偏差 mm（負值＝比基本尺寸小）"},
                fit={"type": "string", "description": "配合代號，例如 H7/g6"},
            ),
            _cmd_dimension_tolerance_set,
        ),
        spec(
            "hole_table_add",
            "孔表：依視圖上的孔（孔特徵；沒有孔特徵時用視圖上看得到的圓）產生標籤（相同大小同一個字母，A1、A2…B1…）、X、Y（相對於 origin，視圖模型座標 mm；省略＝視圖外形的左下角）、尺寸的表格，"
            "並在視圖上孔的旁邊標出標籤與原點符號。position 是表格左上角的圖紙座標。回傳 data.table_id。",
            "孔表",
            schema(
                "view_id", view_id=view_id, origin={**_VEC2, "description": "孔位座標的原點（視圖模型座標 mm，省略＝視圖外形的左下角）"},
                position=C._POSITION,
            ),
            _cmd_hole_table_add,
        ),
        spec(
            "hole_table_edit", "修改孔表的原點（origin；clear_origin 還原預設）或改指向另一個視圖（view_id）。", "編輯孔表",
            schema("table_id", table_id=table_id, origin=_VEC2, clear_origin={"type": "boolean"}, view_id=view_id), _cmd_hole_table_edit,
        ),
        spec(
            "revision_table_add",
            "修訂表：欄位為版次、說明、日期、核准，預設放在圖框右上角（position 是表格右上角的圖紙座標）。用 revision_row_add 新增修訂列。回傳 data.table_id。",
            "修訂表", schema(sheet_id=C._SHEET_ID, position=C._POSITION), _cmd_revision_table_add,
        ),
        spec(
            "revision_row_add", "修訂表新增一列：rev 版次（省略＝接續上一列的字母 A、B、C…）、description 說明、date 日期（省略＝今天）、approved 核准者。", "新增修訂列",
            schema(
                "table_id", table_id=table_id, rev={"type": "string"}, description={"type": "string"}, date={"type": "string"}, approved={"type": "string"},
            ),
            _cmd_revision_row_add,
        ),
        spec(
            "general_table_add",
            "一般表格：rows 列資料（不含標題列）、columns 欄，headers 是標題文字，column_widths 是各欄寬 mm，position 是表格左上角的圖紙座標；儲存格用 table_cell_set 編輯。回傳 data.table_id。",
            "一般表格",
            schema(
                sheet_id=C._SHEET_ID, rows={"type": "integer", "minimum": 1, "maximum": 60}, columns={"type": "integer", "minimum": 1, "maximum": 12},
                headers={"type": "array", "items": {"type": "string"}}, column_widths={"type": "array", "items": {"type": "number", "minimum": 5}}, position=C._POSITION,
            ),
            _cmd_general_table_add,
        ),
        spec(
            "table_cell_set", "編輯修訂表或一般表格的儲存格：row 0 是標題列、1 起是資料列；column 從 0 起算。", "編輯儲存格",
            schema("table_id", "row", "column", "text", table_id=table_id, row={"type": "integer", "minimum": 0}, column={"type": "integer", "minimum": 0}, text={"type": "string"}),
            _cmd_table_cell_set,
        ),
        spec(
            "table_row_add", "在修訂表或一般表格新增資料列（index＝插入位置，省略＝加在最後；cells＝各欄文字）。", "新增列",
            schema("table_id", table_id=table_id, index={"type": "integer", "minimum": 0}, cells={"type": "array", "items": {"type": "string"}}), _cmd_table_row_add,
        ),
        spec(
            "table_row_delete", "刪除表格的一列資料（row 從 1 起算，標題列不能刪）。", "刪除列",
            schema("table_id", "row", table_id=table_id, row={"type": "integer", "minimum": 1}), _cmd_table_row_delete,
        ),
        spec(
            "table_column_add", "在一般表格新增一欄（index＝插入位置，省略＝加在最後）。", "新增欄",
            schema("table_id", table_id=table_id, index={"type": "integer", "minimum": 0}, header={"type": "string"}, width={"type": "number", "minimum": 5}), _cmd_table_column_add,
        ),
        spec(
            "table_column_delete", "刪除一般表格的一欄（column 從 0 起算）。", "刪除欄",
            schema("table_id", "column", table_id=table_id, column={"type": "integer", "minimum": 0}), _cmd_table_column_delete,
        ),
    ]
