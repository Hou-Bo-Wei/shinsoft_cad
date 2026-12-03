"""Commands of the part configurations (設定組態) and the design table (設計表格); undoable, shared with the AI assistant."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

from shincad.core.builtin_commands import _validated_params
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.core.configurations import ConfigError, check_config_name
from shincad.core import design_table as dt

if TYPE_CHECKING:
    from shincad.core.document import Document, Part

__all__ = ["register_commands"]

KINDS = ("param", "feature_param", "suppressed", "material", "description")


def _part(document: "Document", part_id: str) -> "Part":
    try:
        return document.get_part(part_id)
    except KeyError:
        raise CommandError(f"找不到零件 '{part_id}'") from None


def _state(part: "Part", **extra: Any) -> dict:
    part.rebuild()
    return {
        "active": part.configs.active,
        "configs": part.configs.names(),
        "summary": part.summary(),
        **extra,
    }


def _wrap(handler):  # type: ignore[no-untyped-def]
    """ConfigError (and the parameter/feature errors raised inside a configuration swap) become user-facing CommandErrors."""

    def run(document: "Document", params: dict) -> dict:
        try:
            return handler(document, params)
        except ConfigError as exc:
            raise CommandError(str(exc)) from None

    run.__name__ = handler.__name__
    return run


# -- configuration list ---------------------------------------------------------------------------------------------


def _cmd_config_add(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    config = part.configs.add(params["name"], params.get("description", ""), params.get("copy_from") or None)
    if params.get("activate"):
        part.configs.activate(config.name)
    return _state(part, config=config.name)


def _cmd_config_rename(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    part.configs.rename(params["name"], params["new_name"])
    return _state(part)


def _cmd_config_delete(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    part.configs.delete(params["name"])
    return _state(part)


def _cmd_config_activate(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    part.configs.activate(params["name"])
    return _state(part)


# -- values of a configuration --------------------------------------------------------------------------------------


def _resolve_feature(part: "Part", ref: str):  # type: ignore[no-untyped-def]
    try:
        return dt._find_feature(part, ref)
    except ConfigError as exc:
        raise CommandError(str(exc)) from None


def _cmd_config_set_value(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    configs = part.configs
    name, kind = params["config"], params["kind"]
    target = configs.get(name)
    value = params.get("value")
    clear = bool(params.get("clear"))
    if kind == "description":
        if clear:
            value = ""
        if not isinstance(value, str):
            raise CommandError("說明（description）需要字串 value")
        target.description = value
        return _state(part, config=name)
    if clear and name == configs.base.name:
        raise CommandError("預設組態沒有可清除的覆寫（它的值就是基準值）")
    with configs.editing(name):
        if kind == "param":
            pname = params.get("name")
            if not pname or pname not in part.params:
                raise CommandError(f"找不到參數 {pname!r}（要新增參數請用 param_set）")
            item = ("param", pname)
            if clear:
                configs.reset_to_base([item])
            else:
                if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                    raise CommandError("參數的 value 必須是數值或運算式字串")
                part.params.set(pname, value)
        elif kind == "feature_param":
            feature = _resolve_feature(part, str(params.get("feature_id", "")))
            key = params.get("key")
            if not key:
                raise CommandError("feature_param 需要 key（特徵參數名稱）")
            item = ("feature", feature.id, key)
            if clear:
                configs.reset_to_base([item])
            else:
                merged = dict(feature.params)
                if value is None:
                    merged.pop(key, None)
                else:
                    merged[key] = copy.deepcopy(value)
                _validated_params(feature.name, merged, feature.type)
                feature.params = merged
        elif kind == "suppressed":
            feature = _resolve_feature(part, str(params.get("feature_id", "")))
            if clear:
                configs.reset_to_base([("suppressed", feature.id)])
            else:
                if not isinstance(value, bool):
                    raise CommandError("壓縮（suppressed）的 value 必須是 true 或 false")
                feature.suppressed = value
        elif kind == "material":
            if clear:
                configs.reset_to_base([("material",)])
            else:
                dt._set_material(part, str(value or "").strip())
    return _state(part, config=name)


def _cmd_design_table_set(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    result = dt.apply_table(part, list(params["columns"]), list(params["rows"]), delete_missing=bool(params.get("delete_missing")))
    return _state(part, **result)


def _cmd_design_table_get(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    columns, rows = dt.export_table(part, params.get("columns") or None)
    return {"columns": columns, "rows": rows, "available_columns": dt.available_columns(part)}


# -- specs ----------------------------------------------------------------------------------------------------------

_PART_ID = {"type": "string", "description": "零件 id"}
_CONFIG = {"type": "string", "minLength": 1, "description": "組態名稱"}


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="config_add",
            description=(
                "新增零件組態（設定組態，同一個零件的不同尺寸／壓縮／材質版本）。新組態是 copy_from（預設＝目前使用中的組態）的複本；"
                "activate 為 true 時順便切換過去。參數 part_id、name；description 說明（BOM 會用）。"
            ),
            label="新增組態",
            schema={
                "type": "object",
                "properties": {
                    "part_id": _PART_ID,
                    "name": {**_CONFIG, "description": "新組態的名稱（不可重複）"},
                    "description": {"type": "string", "default": "", "description": "組態說明（BOM 的「說明」欄）"},
                    "copy_from": {"type": "string", "description": "從哪個組態複製（省略＝目前使用中的組態）"},
                    "activate": {"type": "boolean", "default": False, "description": "建立後切換到這個組態"},
                },
                "required": ["part_id", "name"],
            },
            handler=_wrap(_cmd_config_add),
        ),
        CommandSpec(
            name="config_rename",
            description="重新命名零件組態（預設組態也可以改名）。參數 part_id、name：目前名稱、new_name：新名稱。",
            label="重新命名組態",
            schema={
                "type": "object",
                "properties": {"part_id": _PART_ID, "name": _CONFIG, "new_name": {**_CONFIG, "description": "新名稱"}},
                "required": ["part_id", "name", "new_name"],
            },
            handler=_wrap(_cmd_config_rename),
        ),
        CommandSpec(
            name="config_delete",
            description="刪除零件組態。預設組態與使用中的組態不能刪除（先切換到別的組態）。參數 part_id、name。",
            label="刪除組態",
            schema={
                "type": "object",
                "properties": {"part_id": _PART_ID, "name": _CONFIG},
                "required": ["part_id", "name"],
            },
            handler=_wrap(_cmd_config_delete),
        ),
        CommandSpec(
            name="config_activate",
            description=(
                "切換零件使用中的組態（模型會依該組態重建；可復原）。之後 feature_edit、param_set、feature_suppress、"
                "part_material_set 都是改「使用中的組態」。參數 part_id、name。回傳 data.summary 是新組態的幾何摘要。"
            ),
            label="切換組態",
            schema={
                "type": "object",
                "properties": {"part_id": _PART_ID, "name": _CONFIG},
                "required": ["part_id", "name"],
            },
            handler=_wrap(_cmd_config_activate),
        ),
        CommandSpec(
            name="config_set_value",
            description=(
                "設定某個組態自己的值，不必切換組態。config：組態名稱（預設組態＝改基準值，其他組態沒覆寫的值會跟著變）。kind："
                "param（零件參數 name＝參數名稱，value 數值或運算式）；feature_param（特徵參數，feature_id＝特徵 id 或名稱，key＝參數名稱，"
                "value＝新值，null＝刪除該鍵；整個草圖要給 key=sketch）；suppressed（feature_id、value true＝壓縮、false＝恢復壓縮）；"
                "material（value＝材質庫名稱，空字串＝無材質）；description（value＝說明文字）。clear 為 true＝讓這個組態不再覆寫、"
                "改為沿用預設組態的值（不需要 value）。"
            ),
            label="設定組態的值",
            schema={
                "type": "object",
                "properties": {
                    "part_id": _PART_ID,
                    "config": _CONFIG,
                    "kind": {"type": "string", "enum": list(KINDS), "description": "要設定的項目種類"},
                    "name": {"type": "string", "description": "kind=param：參數名稱"},
                    "feature_id": {"type": "string", "description": "kind=feature_param／suppressed：特徵 id 或特徵名稱"},
                    "key": {"type": "string", "description": "kind=feature_param：特徵參數名稱（例如 depth、radius、sketch）"},
                    "value": {"type": ["number", "string", "boolean", "null"], "description": "新的值（數值、運算式字串、布林、字串或 null，依 kind 而定）"},
                    "clear": {"type": "boolean", "default": False, "description": "true＝取消這個組態的覆寫、沿用預設組態"},
                },
                "required": ["part_id", "config", "kind"],
            },
            handler=_wrap(_cmd_config_set_value),
        ),
        CommandSpec(
            name="design_table_set",
            description=(
                "設計表格：一次設定多個組態（列）在多個欄位的值，整張表一起套用（失敗就全部不套用，是一個復原步驟）。"
                "columns 是欄位名稱清單：零件參數名稱（例如 w）；特徵參數寫成 key@特徵名稱（例如 depth@伸長填料1）；"
                "草圖尺寸寫成 約束id@草圖名稱（例如 c3@草圖1，角度尺寸除外）；壓縮寫成 $壓縮@特徵名稱（儲存格 壓縮／恢復壓縮）；"
                "$材質（材質庫名稱）；$說明（組態說明）。rows 是 [{config: 組態名稱, values: [每個欄位的值…]}]；組態不存在會自動建立；"
                "儲存格空白＝沿用預設組態的值（預設組態的列：空白不改）。delete_missing 為 true 時，表中沒有的其他組態會被刪除。"
                "可先用 design_table_get 取得目前的表格與可用欄位。"
            ),
            label="套用設計表格",
            schema={
                "type": "object",
                "properties": {
                    "part_id": _PART_ID,
                    "columns": {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1, "description": "欄位名稱"},
                    "rows": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "config": _CONFIG,
                                "values": {
                                    "type": "array",
                                    "items": {"type": ["number", "string", "boolean", "null"]},
                                    "description": "依 columns 順序的值",
                                },
                            },
                            "required": ["config", "values"],
                        },
                        "description": "每個組態一列",
                    },
                    "delete_missing": {"type": "boolean", "default": False, "description": "刪除表中沒有的其他組態"},
                },
                "required": ["part_id", "columns", "rows"],
            },
            handler=_wrap(_cmd_design_table_set),
        ),
        CommandSpec(
            name="design_table_get",
            description=(
                "讀出零件的設計表格：每個組態在各欄位的有效值。columns 省略＝所有可用欄位（零件參數、特徵數值、草圖尺寸、各特徵的壓縮、材質、說明）；"
                "回傳 available_columns 列出可選的欄位名稱。只讀，不改模型。"
            ),
            label="讀取設計表格",
            schema={
                "type": "object",
                "properties": {
                    "part_id": _PART_ID,
                    "columns": {"type": "array", "items": {"type": "string", "minLength": 1}, "description": "要讀的欄位（省略＝全部）"},
                },
                "required": ["part_id"],
            },
            handler=_wrap(_cmd_design_table_get),
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
