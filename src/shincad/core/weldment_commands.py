"""Commands of the weldments (熔接件): the profile library and the cut list (除料清單)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from shincad.core import cutlist
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.kernel import weld_profiles

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]


def _part(document: "Document", part_id: str):  # type: ignore[no-untyped-def]
    try:
        return document.get_part(part_id)
    except KeyError:
        raise CommandError(f"找不到零件 '{part_id}'") from None


def _cmd_weld_profile_list(document: "Document", params: dict) -> dict:
    wanted = params.get("type")
    types = []
    for type_id, label in weld_profiles.profile_types():
        if wanted and wanted != type_id:
            continue
        types.append({"id": type_id, "label": label, "sizes": weld_profiles.sizes_of(type_id)})
    if wanted and not types:
        raise CommandError(f"沒有 {wanted!r} 這種型材（用 weld_profile_list 不帶 type 查詢可用種類）")
    return {"types": types, "library_file": str(weld_profiles.user_library_path())}


def _rows(rows: list[cutlist.CutListRow]) -> list[dict]:
    return [
        {
            "item": r.item, "quantity": r.quantity, "description": r.description, "length": r.length,
            "angle1": r.angle1, "angle2": r.angle2, "kind": r.kind, "members": list(r.members),
        }
        for r in rows
    ]


def _cmd_cutlist_get(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    part.rebuild()
    rows = cutlist.cut_list(part)
    return {"rows": _rows(rows), "total_pieces": sum(r.quantity for r in rows), "columns": list(cutlist.COLUMNS)}


def _cmd_cutlist_export_csv(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    part.rebuild()
    rows = cutlist.cut_list(part)
    if not rows:
        raise CommandError("這個零件沒有熔接件構件，沒有除料清單可以匯出")
    path = Path(params["path"])
    try:
        cutlist.write_cut_list_csv(path, rows)
    except OSError as exc:
        raise CommandError(f"無法寫入 {path}：{exc}") from None
    return {"path": str(path), "rows": len(rows)}


_PART_ID = {"type": "string", "description": "零件 id"}


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="weld_profile_list",
            description=(
                "列出熔接件結構構件可用的型材程式庫：每種型材（方管、矩形管、圓管、角鋼、C 型鋼、H 型鋼、I 型鋼…）的 id、名稱與可用尺寸。"
                "參數 type（可省略）只列一種。回傳 library_file 是使用者可編輯的程式庫 JSON 路徑。只讀。"
            ),
            label="型材程式庫",
            schema={
                "type": "object",
                "properties": {"type": {"type": "string", "description": "型材種類 id（可省略，省略＝全部）"}},
            },
            handler=_cmd_weld_profile_list,
        ),
        CommandSpec(
            name="cutlist_get",
            description=(
                "讀出零件的除料清單（熔接件構件依「說明＋長度＋兩端角度」分組）：每列有項次、數量、說明（例如 方管 40x40x3）、長度、"
                "角度1、角度2、含哪些構件。零件沒有熔接件時回傳空清單。只讀。"
            ),
            label="讀取除料清單",
            schema={"type": "object", "properties": {"part_id": _PART_ID}, "required": ["part_id"]},
            handler=_cmd_cutlist_get,
        ),
        CommandSpec(
            name="cutlist_export_csv",
            description="把零件的除料清單匯出成 CSV 檔（UTF-8 含 BOM，Excel 可直接開啟）。參數 part_id、path（完整檔案路徑）。",
            label="匯出除料清單",
            schema={
                "type": "object",
                "properties": {"part_id": _PART_ID, "path": {"type": "string", "description": "CSV 檔的完整路徑"}},
                "required": ["part_id", "path"],
            },
            handler=_cmd_cutlist_export_csv,
            touches_files=True,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
