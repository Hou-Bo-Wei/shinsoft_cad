"""Part configurations in assemblies: which 組態 of its part file a component uses (undoable, AI-visible)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from shincad.assembly.commands import _assembly, _commit, _component, _solved
from shincad.assembly.library import ASSEMBLY_SUFFIX, library
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]


def _cmd_component_config_set(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    component = _component(assembly, params["component_id"])
    config = params["config"].strip()
    if component.part_path.lower().endswith(ASSEMBLY_SUFFIX):
        raise CommandError(f"零組件「{component.name}」是子組合件，沒有零件組態")
    if config:
        names = library.configurations(component.part_path)
        if config not in names:
            raise CommandError(f"零件檔沒有組態「{config}」（有：{'、'.join(names) or '無法讀取'}）")
    component.config = config
    _commit(document, assembly)
    _solved(document)
    return {"component_id": component.id, "config": component.config}


def _cmd_component_config_list(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    component = _component(assembly, params["component_id"])
    return {"component_id": component.id, "config": component.config, "available": list(library.configurations(component.part_path))}


def register_commands(registry: CommandRegistry) -> None:
    specs = [
        CommandSpec(
            name="component_config_set",
            description=(
                "指定零組件使用零件檔的哪個組態（設定組態，例如不同尺寸的同一個零件）。參數 component_id；config：組態名稱，"
                "空字串＝用零件檔存檔時使用中的組態。同一個零件檔的不同組態在材料明細表是不同的項目。"
            ),
            label="設定零組件組態",
            schema={
                "type": "object",
                "properties": {
                    "component_id": {"type": "string", "description": "零組件 id"},
                    "config": {"type": "string", "description": "組態名稱；空字串＝零件檔存檔時的組態"},
                },
                "required": ["component_id", "config"],
            },
            handler=_cmd_component_config_set,
            assembly_only=True,
        ),
        CommandSpec(
            name="component_config_list",
            description="列出零組件的零件檔有哪些組態，以及目前使用哪一個。參數 component_id。只讀。",
            label="零組件的組態",
            schema={
                "type": "object",
                "properties": {"component_id": {"type": "string", "description": "零組件 id"}},
                "required": ["component_id"],
            },
            handler=_cmd_component_config_list,
            assembly_only=True,
        ),
    ]
    for spec in specs:
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
