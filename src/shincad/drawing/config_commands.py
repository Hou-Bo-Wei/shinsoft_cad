"""Part configurations in drawings: which 組態 of the part a view shows (undoable, AI-visible)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.drawing.commands import _drawing, _lookup
from shincad.drawing.source import source_for

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]


def _cmd_view_configuration_set(document: "Document", params: dict) -> dict:
    drawing = _drawing(document)
    view = _lookup(drawing, "views", params["view_id"])
    config = params["configuration"].strip()
    if config:
        source = source_for(drawing)
        if source.kind != "part":
            raise CommandError("只有零件工程圖的視圖可以選擇零件組態")
        if source.part is not None and not source.part.configs.has(config):
            raise CommandError(f"零件沒有組態「{config}」（有：{'、'.join(source.part.configs.names())}）")
        view["configuration"] = config
    else:
        view.pop("configuration", None)
    return {"view_id": view["id"], "configuration": config}


def register_commands(registry: CommandRegistry) -> None:
    spec = CommandSpec(
        name="view_configuration_set",
        description=(
            "指定工程圖視圖顯示零件的哪個組態（設定組態；零件工程圖）。參數 view_id；configuration：組態名稱，"
            "空字串＝零件檔存檔時使用中的組態。投影、剖面與細部視圖跟隨來源視圖的組態。"
        ),
        label="設定視圖組態",
        schema={
            "type": "object",
            "properties": {
                "view_id": {"type": "string", "description": "視圖 id"},
                "configuration": {"type": "string", "description": "組態名稱；空字串＝零件檔存檔時的組態"},
            },
            "required": ["view_id", "configuration"],
        },
        handler=_cmd_view_configuration_set,
        drawing_only=True,
    )
    try:
        registry.register(spec)
    except DuplicateCommandError:
        pass
