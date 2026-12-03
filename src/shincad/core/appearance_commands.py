"""Commands that set the 外觀 (appearance) of a part, a body or a face (undoable, shared with the AI assistant)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from shincad.core.appearance import PRESETS, SCOPES, AppearanceError, normalize_appearance
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]


def _cmd_part_appearance_set(document: "Document", params: dict) -> dict:
    try:
        part = document.get_part(params["part_id"])
    except KeyError:
        raise CommandError(f"找不到零件 {params['part_id']!r}") from None
    if params.get("clear_all"):
        part.appearances = []
        return {"part_id": part.id, "appearances": 0}
    scope = params.get("scope")
    if scope not in SCOPES:
        raise CommandError("scope 必須是 part、body 或 face（或給 clear_all=true 清除全部外觀）")
    try:
        appearance = None if params.get("appearance") is None else normalize_appearance(params["appearance"])
    except AppearanceError as exc:
        raise CommandError(str(exc)) from None
    if appearance is not None and not appearance:
        raise CommandError("外觀是空的；請給 preset、color、opacity、specular 或 specular_power 其中至少一項（要清除外觀請給 appearance=null）")
    if scope == "part":
        targets: list[dict | None] = [None]
    else:
        targets = list(params.get("targets") or [])
        if not targets:
            raise CommandError(f"scope={scope} 需要 targets（{'本體' if scope == 'body' else '面'}參照清單）")
        for target in targets:
            if not isinstance(target, dict) or target.get("kind") != scope:
                raise CommandError(f"targets 的每一筆必須是 kind={scope!r} 的參照，收到：{target!r}")
    for ref in targets:
        part.appearances = [e for e in part.appearances if not (e.get("scope") == scope and e.get("ref") == ref)]
        if appearance is not None:
            part.appearances.append({"scope": scope, "ref": ref, "appearance": dict(appearance)})
    return {"part_id": part.id, "scope": scope, "appearances": len(part.appearances)}


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="part_appearance_set",
            description=(
                "設定零件、本體或面的外觀（顏色與光澤）。scope=part 套用整個零件（不用 targets）；scope=body 或 face 時 targets 是"
                "本體參照 {\"kind\":\"body\",…} 或面參照 {\"kind\":\"face\",\"selector\":…} 的清單。appearance 可含 preset"
                f"（{'、'.join(f'{k}={v.label}' for k, v in PRESETS.items())}）、color（#RRGGBB）、opacity（0～1，玻璃透明度）、"
                "specular（光澤 0～1）、specular_power（光澤銳利度 1～300）；沒給的項目沿用上一層（面 > 本體 > 零件 > 材質預設）。"
                "appearance=null 清除該目標的外觀；clear_all=true 清除零件所有外觀。外觀隨檔案存檔，不影響質量與幾何。"
            ),
            label="設定外觀",
            schema={
                "type": "object",
                "properties": {
                    "part_id": {"type": "string", "description": "零件 id"},
                    "scope": {"type": "string", "enum": list(SCOPES), "description": "套用範圍：part 零件、body 本體、face 面"},
                    "targets": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "scope=body／face 時的參照清單",
                    },
                    "appearance": {
                        "type": ["object", "null"],
                        "description": "外觀；null＝清除所選目標的外觀",
                        "properties": {
                            "preset": {"type": "string", "enum": list(PRESETS)},
                            "color": {"type": "string", "description": "#RRGGBB"},
                            "opacity": {"type": "number", "minimum": 0, "maximum": 1},
                            "specular": {"type": "number", "minimum": 0, "maximum": 1},
                            "specular_power": {"type": "number", "minimum": 1, "maximum": 300},
                        },
                        "additionalProperties": False,
                    },
                    "clear_all": {"type": "boolean", "description": "true＝清除零件所有外觀"},
                },
                "required": ["part_id"],
            },
            handler=_cmd_part_appearance_set,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
