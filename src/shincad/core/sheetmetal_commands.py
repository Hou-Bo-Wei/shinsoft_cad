"""Sheet-metal commands shared by the GUI and the AI assistant (平板型式 / flat pattern).

``flat_pattern_info`` reports the size and bend table of the part's flat pattern, ``flat_pattern_set``
switches the viewport between the folded part and its flat pattern (display state only: no undo
entry, not saved), ``flat_pattern_export_dxf`` writes the flat pattern to a DXF file.
"""

from __future__ import annotations

import weakref
from typing import TYPE_CHECKING

from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.core.sheetmetal_features import SheetMetalError, flat_pattern_for_part

if TYPE_CHECKING:
    from shincad.core.document import Document, Part

__all__ = ["FLAT_KEY", "cached_flat_pattern", "is_flat", "register_commands"]

#: ``Document.runtime`` key that says the flat pattern is shown instead of the folded part.
FLAT_KEY = "flat_pattern"

_cache: "weakref.WeakKeyDictionary[Part, tuple[object, object]]" = weakref.WeakKeyDictionary()


def cached_flat_pattern(part: "Part"):  # type: ignore[no-untyped-def]
    """``flat_pattern_for_part`` remembered until the part's solid is rebuilt."""
    hit = _cache.get(part)
    if hit is not None and hit[0] is part.shape and part.shape is not None:
        return hit[1]
    flat = flat_pattern_for_part(part)
    _cache[part] = (part.shape, flat)
    return flat


def is_flat(document: "Document") -> bool:
    """True while the document shows its flat pattern."""
    return bool(document.runtime.get(FLAT_KEY))


def _part(document: "Document", part_id: str) -> "Part":
    for part in document.parts:
        if part.id == part_id:
            return part
    raise CommandError(f"找不到零件 '{part_id}'")


def _flat(part: "Part"):  # type: ignore[no-untyped-def]
    try:
        return cached_flat_pattern(part)
    except SheetMetalError as exc:
        raise CommandError(str(exc)) from None


def _info(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    flat = _flat(part)
    length, width = flat.bounding_box
    return {
        "part_id": part.id,
        "thickness": flat.thickness,
        "k_factor": flat.k_factor,
        "length": round(length, 4),
        "width": round(width, 4),
        "area": round(flat.area, 4),
        "bends": [
            {
                "note": bend.note,
                "angle": round(bend.angle, 4),
                "inner_radius": round(bend.inner_radius, 4),
                "direction": bend.direction,
                "allowance": round(bend.allowance, 4),
            }
            for bend in flat.bends
        ],
        "forming_marks": [
            {"tool": mark.tool, "label": mark.label, "center": [round(c, 4) for c in mark.center]}
            for mark in getattr(flat, "marks", [])
        ],
    }


def _set(document: "Document", params: dict) -> dict:
    flat = bool(params["flat"])
    if flat:
        _flat(_part(document, params["part_id"]))  # refuse a part that cannot be unfolded
    document.runtime[FLAT_KEY] = flat
    return {"flat": flat}


def _export(document: "Document", params: dict) -> dict:
    from shincad.core.sheetmetal_export import export_flat_pattern_dxf

    flat = _flat(_part(document, params["part_id"]))
    try:
        return export_flat_pattern_dxf(flat, params["path"])
    except SheetMetalError as exc:
        raise CommandError(str(exc)) from None


_PART_ID = {"type": "string", "description": "零件 id"}


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="flat_pattern_info",
            description=(
                "查詢鈑金零件的平板型式（展平圖樣）：回傳展開後的長、寬、面積，以及每個彎折的角度、內側半徑、"
                "方向（up＝往圖樣正面折、down＝往背面折）與展開長度（彎折補償 BA = π·(R + K·T)·角度/180）。"
                "零件必須有鈑金特徵與實體；不改變文件。"
            ),
            label="平板型式資訊",
            schema={"type": "object", "properties": {"part_id": _PART_ID}, "required": ["part_id"]},
            handler=_info,
            view_only=True,
        ),
        CommandSpec(
            name="flat_pattern_set",
            description=(
                "切換視圖：flat=true 顯示鈑金零件的平板型式（展平），flat=false 回到摺疊的零件。"
                "只改顯示，不改模型、不進復原記錄。"
            ),
            label="展平／摺疊",
            schema={
                "type": "object",
                "properties": {
                    "part_id": _PART_ID,
                    "flat": {"type": "boolean", "description": "true＝顯示展平圖樣；false＝摺疊"},
                },
                "required": ["part_id", "flat"],
            },
            handler=_set,
            view_only=True,
        ),
        CommandSpec(
            name="flat_pattern_export_dxf",
            description="把鈑金零件的平板型式輸出成 DXF 檔（外形與孔在 OUTLINE 圖層，折彎線在 BEND 圖層，彎折註記在 BEND_NOTES 圖層）。",
            label="匯出展平圖樣 DXF",
            schema={
                "type": "object",
                "properties": {
                    "part_id": _PART_ID,
                    "path": {"type": "string", "minLength": 1, "description": "輸出的 .dxf 檔路徑"},
                },
                "required": ["part_id", "path"],
            },
            handler=_export,
            touches_files=True,
            view_only=True,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    """Register the sheet-metal commands (idempotent)."""
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
