"""Commands that assign a material (材質) or a display colour to a part (undoable, shared with the AI assistant)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.core.materials import Material, MaterialError, MaterialLibrary, normalize_color

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]

_FIELDS = ("density", "elastic_modulus", "poisson_ratio", "color", "category", "yield_strength")


def _part(document: "Document", part_id: str):  # type: ignore[no-untyped-def]
    try:
        return document.get_part(part_id)
    except KeyError:
        raise CommandError(f"找不到零件 {part_id!r}") from None


def _cmd_part_material_set(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    name = params["name"].strip()
    if not name:
        part.material = None
        return {"part_id": part.id, "material": None}
    given = {key: params[key] for key in _FIELDS if key in params}
    try:
        if "density" in given:
            material = Material(name=name, **given)
        else:
            found = MaterialLibrary.load().get(name)
            if found is None:
                raise CommandError(
                    f"材質庫沒有「{name}」；要用自訂材質請同時給 density（kg/m³）等屬性"
                )
            material = found
    except MaterialError as exc:
        raise CommandError(str(exc)) from None
    part.material = material.to_dict()
    return {"part_id": part.id, "material": dict(part.material)}


def _cmd_part_color_set(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    color = params.get("color")
    if color in (None, ""):
        part.color_override = None
    else:
        try:
            part.color_override = normalize_color(color)
        except MaterialError as exc:
            raise CommandError(str(exc)) from None
    return {"part_id": part.id, "color": part.color_override}


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="part_material_set",
            description=(
                "指定零件的材質（質量屬性與預設顯示顏色依它而定）。name 是材質庫的名稱（例如「鋁合金 6061」「鋼 AISI 1020」"
                "「不鏽鋼 304」「ABS」「黃銅」「銅」）；name 給空字串＝取消材質。要用庫裡沒有的材質，連同 density（kg/m³）"
                "一起給（可再給 elastic_modulus GPa、poisson_ratio、yield_strength MPa、color、category）。"
            ),
            label="指定材質",
            schema={
                "type": "object",
                "properties": {
                    "part_id": {"type": "string", "description": "零件 id"},
                    "name": {"type": "string", "description": "材質名稱；空字串＝取消材質"},
                    "density": {"type": "number", "exclusiveMinimum": 0, "description": "自訂材質的密度（kg/m³）"},
                    "elastic_modulus": {"type": "number", "minimum": 0, "description": "彈性係數（GPa）"},
                    "poisson_ratio": {"type": "number", "minimum": 0, "exclusiveMaximum": 0.5, "description": "浦松比"},
                    "yield_strength": {"type": "number", "minimum": 0, "description": "降伏強度（MPa；應力分析的安全係數用）"},
                    "color": {"type": "string", "description": "顯示顏色 #RRGGBB"},
                    "category": {"type": "string", "description": "材質分類（例如 金屬、塑膠）"},
                },
                "required": ["part_id", "name"],
            },
            handler=_cmd_part_material_set,
        ),
        CommandSpec(
            name="part_color_set",
            description="覆寫零件的顯示顏色（預設跟著材質顏色）。color 給 #RRGGBB；給空字串或 null＝還原成跟著材質。",
            label="設定顯示顏色",
            schema={
                "type": "object",
                "properties": {
                    "part_id": {"type": "string", "description": "零件 id"},
                    "color": {"type": ["string", "null"], "description": "#RRGGBB；空字串或 null＝跟著材質"},
                },
                "required": ["part_id"],
            },
            handler=_cmd_part_color_set,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
