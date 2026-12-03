"""Wave AM commands: assembly configurations, display states, lightweight (大型組合件) loading.

The smart mates, mate references, external references and the in-place part commands live in their own modules
(``smart_mates``, ``ext_refs``, ``in_context``) and are registered from here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shincad.assembly import asm_configs, lightweight
from shincad.assembly.commands import _assembly, _commit, _solved
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_wave_am_commands"]

_NAME = {"type": "string", "description": "組態名稱"}


def _config_error(exc: Exception) -> CommandError:
    return CommandError(str(exc))


def _run(document: "Document", fn) -> dict:  # type: ignore[no-untyped-def]
    assembly = _assembly(document)
    try:
        data = fn(assembly) or {}
    except asm_configs.ConfigError as exc:
        raise _config_error(exc) from None
    _commit(document, assembly)
    _solved(document)
    return data


# -- configurations ------------------------------------------------------------------------------------


def _cmd_asm_config_list(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    return {"active": asm_configs.active_name(assembly), "configurations": asm_configs.summary(assembly)}


def _cmd_asm_config_add(document: "Document", params: dict) -> dict:
    def work(assembly):  # type: ignore[no-untyped-def]
        name = asm_configs.add(assembly, params["name"], params.get("description", ""), params.get("copy_from"))
        if params.get("activate", False):
            asm_configs.activate(assembly, name)
        return {"name": name, "active": asm_configs.active_name(assembly)}

    return _run(document, work)


def _cmd_asm_config_activate(document: "Document", params: dict) -> dict:
    def work(assembly):  # type: ignore[no-untyped-def]
        asm_configs.activate(assembly, params["name"])
        return {"active": asm_configs.active_name(assembly)}

    return _run(document, work)


def _cmd_asm_config_rename(document: "Document", params: dict) -> dict:
    return _run(document, lambda a: asm_configs.rename(a, params["name"], params["new_name"]))


def _cmd_asm_config_delete(document: "Document", params: dict) -> dict:
    return _run(document, lambda a: asm_configs.delete(a, params["name"]))


_KINDS = {
    "component_suppressed": ("comp", "suppressed"),
    "component_config": ("comp", "config"),
    "mate_suppressed": ("mate", "suppressed"),
    "mate_value": ("mate", "value"),
}


def _cmd_asm_config_set(document: "Document", params: dict) -> dict:
    group, key = _KINDS[params["kind"]]
    clear = bool(params.get("clear", False))
    if not clear and "value" not in params:
        raise CommandError("需要 value（或 clear=true 讓它沿用預設組態）")
    value = params.get("value")
    if not clear:
        value = {"suppressed": bool, "config": str, "value": float}[key](value)

    def work(assembly):  # type: ignore[no-untyped-def]
        asm_configs.set_override(assembly, params["name"], group, params["target_id"], key, value, clear)
        return {"name": params["name"], "overrides": next(s["overrides"] for s in asm_configs.summary(assembly) if s["name"] == params["name"])}

    return _run(document, work)


# -- display states --------------------------------------------------------------------------------------


def _cmd_display_state_list(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    return {
        "active": asm_configs.display_active(assembly), "states": asm_configs.display_names(assembly),
        "components": asm_configs.display_effective(assembly),
    }


def _cmd_display_state_add(document: "Document", params: dict) -> dict:
    def work(assembly):  # type: ignore[no-untyped-def]
        name = asm_configs.display_add(assembly, params["name"], params.get("copy_from"))
        if params.get("activate", False):
            asm_configs.display_activate(assembly, name)
        return {"name": name, "active": asm_configs.display_active(assembly)}

    return _run(document, work)


def _cmd_display_state_activate(document: "Document", params: dict) -> dict:
    def work(assembly):  # type: ignore[no-untyped-def]
        asm_configs.display_activate(assembly, params["name"])
        return {"active": asm_configs.display_active(assembly)}

    return _run(document, work)


def _cmd_display_state_rename(document: "Document", params: dict) -> dict:
    return _run(document, lambda a: asm_configs.display_rename(a, params["name"], params["new_name"]))


def _cmd_display_state_delete(document: "Document", params: dict) -> dict:
    return _run(document, lambda a: asm_configs.display_delete(a, params["name"]))


def _cmd_display_state_set(document: "Document", params: dict) -> dict:
    def work(assembly):  # type: ignore[no-untyped-def]
        name = params.get("name") or asm_configs.display_active(assembly)
        asm_configs.display_set(
            assembly, name, list(params["component_ids"]), hidden=params.get("hidden"), color=params.get("color"),
            opacity=params.get("opacity"), clear=bool(params.get("clear", False)),
        )
        return {"name": name, "components": asm_configs.display_effective(assembly, name)}

    return _run(document, work)


# -- lightweight -----------------------------------------------------------------------------------------


def _cmd_assembly_lightweight(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    lightweight.set_lightweight(document, bool(params["enabled"]))
    if params["enabled"] is False:
        _solved(document)
    return {"lightweight": lightweight.is_lightweight(document), "components": len(assembly.components)}


def _cmd_component_resolve(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    ids = params.get("component_ids")
    if ids:
        known = {c.id for c in assembly.components}
        missing = [i for i in ids if i.split("/")[0] not in known]
        if missing:
            raise CommandError(f"找不到零組件 {'、'.join(missing)}")
    loaded = lightweight.resolve_components(document, ids or None)
    _solved(document)
    return {"resolved": loaded, "lightweight": lightweight.is_lightweight(document)}


def _cmd_assembly_lightweight_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    return {
        "lightweight": lightweight.is_lightweight(document),
        "components": len(assembly.components),
        "resolved": sorted(lightweight.resolved_ids(document)),
        "threshold": lightweight.threshold(),
    }


def _spec(name: str, description: str, label: str, props: dict, required: list[str], handler: Any, **kw: Any) -> CommandSpec:
    return CommandSpec(
        name=name, description=description, label=label,
        schema={"type": "object", "properties": props, "required": required},
        handler=handler, assembly_only=True, **kw,
    )


def register_wave_am_commands(registry: CommandRegistry) -> None:
    from shincad.assembly import ext_refs, in_context, smart_mates

    specs = [
        _spec(
            "asm_config_list", "列出組合件的組態（組合件組態：零組件壓縮、零組件使用哪個零件組態、結合壓縮、距離／角度結合的數值，各組態可以不同）。只讀。",
            "列出組合件組態", {}, [], _cmd_asm_config_list,
        ),
        _spec(
            "asm_config_add",
            "新增組合件組態：複製使用中的組態（或 copy_from 指定的）。activate=true 時順便切換過去。"
            "切換組態後，該組態記錄的零組件壓縮、零件組態、結合壓縮與結合數值會成為目前的資料；之後在非預設組態下做的改動只屬於該組態。",
            "新增組合件組態",
            {
                "name": _NAME, "description": {"type": "string", "description": "說明（選填）"},
                "copy_from": {"type": "string", "description": "複製哪個組態（預設＝使用中的）"},
                "activate": {"type": "boolean", "default": False, "description": "新增後切換過去"},
            },
            ["name"], _cmd_asm_config_add,
        ),
        _spec("asm_config_activate", "切換組合件組態（啟用該組態的零組件壓縮、零件組態、結合壓縮與結合數值）。", "切換組合件組態", {"name": _NAME}, ["name"], _cmd_asm_config_activate),
        _spec(
            "asm_config_rename", "重新命名組合件組態。", "重新命名組合件組態",
            {"name": _NAME, "new_name": {"type": "string", "description": "新名稱"}}, ["name", "new_name"], _cmd_asm_config_rename,
        ),
        _spec("asm_config_delete", "刪除組合件組態（預設與使用中的不可刪）。", "刪除組合件組態", {"name": _NAME}, ["name"], _cmd_asm_config_delete),
        _spec(
            "asm_config_set",
            "直接設定某個組態記錄的一個值，不必切換過去。kind：component_suppressed（零組件壓縮，value 布林）、"
            "component_config（零組件用哪個零件組態，value 字串）、mate_suppressed（結合壓縮）、mate_value（距離 mm／角度度數）；"
            "target_id 是零組件或結合的 id。clear=true 讓該值沿用預設組態。",
            "設定組合件組態的值",
            {
                "name": _NAME, "kind": {"type": "string", "enum": list(_KINDS)},
                "target_id": {"type": "string", "description": "零組件或結合 id"},
                "value": {"type": ["boolean", "string", "number"], "description": "要設定的值"},
                "clear": {"type": "boolean", "default": False, "description": "沿用預設組態的值"},
            },
            ["name", "kind", "target_id"], _cmd_asm_config_set,
        ),
        _spec(
            "display_state_list", "列出組合件的顯示狀態與每個零組件目前的顯示（隱藏、顏色、透明度）。只讀。",
            "列出顯示狀態", {}, [], _cmd_display_state_list,
        ),
        _spec(
            "display_state_add", "新增顯示狀態（顯示狀態只管畫面：哪些零組件隱藏、各零組件的顏色與透明度；不影響結合、BOM、質量）。複製使用中的（或 copy_from）。",
            "新增顯示狀態",
            {
                "name": {"type": "string", "description": "顯示狀態名稱"}, "copy_from": {"type": "string", "description": "複製哪個顯示狀態"},
                "activate": {"type": "boolean", "default": False, "description": "新增後切換過去"},
            },
            ["name"], _cmd_display_state_add,
        ),
        _spec("display_state_activate", "切換顯示狀態。", "切換顯示狀態", {"name": {"type": "string", "description": "顯示狀態名稱"}}, ["name"], _cmd_display_state_activate),
        _spec(
            "display_state_rename", "重新命名顯示狀態。", "重新命名顯示狀態",
            {"name": {"type": "string"}, "new_name": {"type": "string"}}, ["name", "new_name"], _cmd_display_state_rename,
        ),
        _spec("display_state_delete", "刪除顯示狀態（預設與使用中的不可刪）。", "刪除顯示狀態", {"name": {"type": "string"}}, ["name"], _cmd_display_state_delete),
        _spec(
            "display_state_set",
            "設定顯示狀態裡零組件的顯示：hidden（隱藏／顯示）、color（#RRGGBB）、opacity（0～1，1＝不透明）；clear=true 還原成一般顯示。name 省略＝使用中的顯示狀態。",
            "設定零組件顯示",
            {
                "component_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "description": "零組件 id 清單"},
                "name": {"type": "string", "description": "顯示狀態名稱（預設＝使用中的）"},
                "hidden": {"type": "boolean"}, "color": {"type": "string", "description": "#RRGGBB"},
                "opacity": {"type": "number", "description": "0～1"}, "clear": {"type": "boolean", "default": False},
            },
            ["component_ids"], _cmd_display_state_set,
        ),
        _spec(
            "assembly_lightweight",
            "大型組合件：開啟或關閉輕量化。輕量化時只載入結合用到的零件實體，顯示用快取的網格（.shlite）；關閉＝全部完整載入。不改變組合件資料。",
            "輕量化", {"enabled": {"type": "boolean", "description": "true＝輕量化；false＝全部完整載入"}}, ["enabled"], _cmd_assembly_lightweight,
        ),
        _spec(
            "component_resolve", "輕量化組合件：把零組件完整載入（還原），之後可以選它的面、邊來結合或加特徵。component_ids 省略＝全部。",
            "還原零組件",
            {"component_ids": {"type": "array", "items": {"type": "string"}, "description": "零組件 id（省略＝全部）"}}, [], _cmd_component_resolve,
        ),
        _spec("assembly_lightweight_info", "輕量化狀態：是否輕量化、已還原的零組件、大型組合件門檻。只讀。", "輕量化狀態", {}, [], _cmd_assembly_lightweight_info),
    ]
    for spec in specs:
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
    smart_mates.register_commands(registry)
    ext_refs.register_commands(registry)
    in_context.register_commands(registry)
    from shincad.assembly.wave_aq_commands import register_wave_aq_commands

    register_wave_aq_commands(registry)
