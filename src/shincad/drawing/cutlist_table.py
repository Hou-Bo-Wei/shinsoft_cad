"""Cut list (除料清單) table of a weldment part drawing (Wave AC); the data comes from :mod:`shincad.core.cutlist`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandSpec
from shincad.core import cutlist
from shincad.drawing import commands as C
from shincad.drawing.model import collection
from shincad.drawing.render import TITLE_HEIGHT, border_rect

if TYPE_CHECKING:
    from shincad.core.document import Document
    from shincad.drawing.source import ModelSource

__all__ = ["CUTLIST_COLUMNS", "cutlist_table", "specs"]

#: (header, width mm), the columns of :data:`shincad.core.cutlist.COLUMNS`
CUTLIST_COLUMNS = (("項次", 14.0), ("數量", 14.0), ("說明", 44.0), ("長度", 22.0), ("角度1", 18.0), ("角度2", 18.0))


def cutlist_table(source: "ModelSource") -> list[list[str]]:
    """The cut list as text rows, header first (header only when the part has no weldment members)."""
    rows = [[h for h, _w in CUTLIST_COLUMNS]]
    if source.part is not None:
        try:
            rows += [r.as_cells() for r in cutlist.cut_list(source.part)]
        except Exception:  # noqa: BLE001  (an unreadable part leaves the table empty rather than breaking the sheet)
            pass
    return rows


def _cmd_cutlist_table_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    sheet = C._sheet(drawing, params.get("sheet_id"))
    source = C._source(drawing)
    if source.part is None or len(cutlist_table(source)) < 2:
        raise CommandError("除料清單只能用在有熔接件構件（結構構件特徵）的零件工程圖")
    x0, y0, x1, y1 = border_rect(sheet)
    pos = C._point(params["position"], "position") if params.get("position") is not None else [x1, y0 + TITLE_HEIGHT]
    table: dict[str, Any] = {"id": document.new_id("table"), "sheet": sheet["id"], "kind": "cutlist", "pos": pos, "anchor": "br"}
    collection(drawing, "tables").append(table)
    return {"table_id": table["id"], "rows": len(cutlist_table(source)) - 1}


def specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="cutlist_table_add",
            description=(
                "在工程圖頁上放熔接件的除料清單表格（項次、數量、說明、長度、角度1、角度2；相同的構件合併成一列）。"
                "只能用在有結構構件的零件工程圖。position 是表格右下角的圖紙座標（省略＝標題欄上方）。回傳 data.table_id。"
            ),
            label="除料清單表",
            schema=C._schema(sheet_id=C._SHEET_ID, position=C._POSITION),
            handler=_cmd_cutlist_table_add,
            drawing_only=True,
        )
    ]
