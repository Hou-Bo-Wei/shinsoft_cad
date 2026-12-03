"""Built-in commands: document/part/feature/param editing via CommandSpec.

Handlers raise ``CommandError`` (zh-TW, user-facing) for expected failures;
KeyError/ValueError/IndexError/ParameterError from lower layers are translated
so the user sees which id or name failed. ``feature_add`` stores user params
verbatim (schema defaults are applied at build time, not storage time).
"""

from __future__ import annotations

import copy
import json
import re
from typing import TYPE_CHECKING

from shincad._plugins import load_failure_summary
from shincad.core.commands import (
    CommandError,
    CommandRegistry,
    CommandSpec,
    DuplicateCommandError,
)
from shincad.core.configurations import SCOPES, ConfigError, scoped_edit
from shincad.core.features import Feature, ParameterError, get_feature_type, list_feature_types
from shincad.core.schema import SchemaError, apply_defaults, validate

if TYPE_CHECKING:
    from shincad.core.document import Document, Part

__all__ = ["default_feature_name", "register_builtin_commands"]


def _get_part(document: "Document", part_id: str) -> "Part":
    for part in document.parts:
        if part.id == part_id:
            return part
    raise CommandError(f"找不到零件 '{part_id}'")


def _get_feature(part: "Part", feature_id: str) -> "Feature":
    for feature in part.features:
        if feature.id == feature_id:
            return feature
    raise CommandError(f"找不到特徵 '{feature_id}'（零件 '{part.id}'）")


def _unknown_type_error(type_name: str) -> CommandError:
    failures = load_failure_summary()
    detail = f"（{failures}）" if failures else ""
    return CommandError(f"找不到特徵型別 '{type_name}'{detail}")


def _check_storable(feature_name: str, params: dict) -> None:
    """Reject values a project file cannot hold, so saving never fails later.

    Needed because a schema may leave a property unconstrained.
    """
    for key, value in params.items():
        try:
            text = json.dumps({key: value}, ensure_ascii=False, allow_nan=False)
            text.encode("utf-8")
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise CommandError(
                f"特徵 '{feature_name}' 的參數 {key!r} 含有無法存檔的值"
                "（只接受有限數值、字串、布林、null、清單與物件）"
            ) from None


def _validated_params(feature_name: str, params: dict, type_name: str) -> None:
    """Validate ``params`` against the feature type schema; defaults not stored."""
    try:
        feature_type = get_feature_type(type_name)
    except KeyError:
        raise _unknown_type_error(type_name) from None
    try:
        filled = apply_defaults(dict(params), feature_type.schema)
        validate(filled, feature_type.schema)
    except SchemaError as exc:
        raise CommandError(f"特徵 '{feature_name}' 的參數不符合規格：{exc}") from None
    _check_storable(feature_name, params)


def _feature_result(part: "Part", feature: "Feature") -> dict:
    """Rebuild the part and report this feature's own status plus a summary."""
    part.rebuild()
    status = part.statuses.get(feature.id)
    return {
        "feature_id": feature.id,
        "state": status.state if status is not None else "error",
        "message": status.message if status is not None else "",
        "summary": part.summary(),
    }


def _summary_result(part: "Part") -> dict:
    """Rebuild the part so the reported summary matches the tree just edited."""
    part.rebuild()
    return {"summary": part.summary()}


# ---------------------------------------------------------------------------
# document / part / param commands


def _cmd_document_rename(document: "Document", params: dict) -> None:
    name = params["name"]
    if not name.strip():
        raise CommandError("文件名稱不可只有空白")
    document.name = name


def _cmd_part_create(document: "Document", params: dict) -> dict:
    name = params["name"]
    if not name.strip():
        raise CommandError("零件名稱不可只有空白")
    part = document.add_part(name)
    return {"part_id": part.id}


def _cmd_part_rename(document: "Document", params: dict) -> None:
    part = _get_part(document, params["part_id"])
    name = params["name"]
    if not name.strip():
        raise CommandError("零件名稱不可只有空白")
    part.name = name


def _cmd_part_delete(document: "Document", params: dict) -> None:
    _get_part(document, params["part_id"])
    document.remove_part(params["part_id"])


def _cmd_param_set(document: "Document", params: dict) -> dict:
    part = _get_part(document, params["part_id"])
    name = params["name"]
    changed = [("param", name)] if name not in part.params or part.params.raw(name) != params["value"] else []
    try:
        with scoped_edit(part, params.get("config_scope", "auto"), changed):
            part.params.set(name, params["value"])
    except ParameterError as exc:
        raise CommandError(f"設定參數 '{params['name']}' 失敗：{exc}") from None
    return _summary_result(part)


def _cmd_param_delete(document: "Document", params: dict) -> dict:
    part = _get_part(document, params["part_id"])
    try:
        part.params.delete(params["name"])
    except ParameterError as exc:
        raise CommandError(f"刪除參數 '{params['name']}' 失敗：{exc}") from None
    return _summary_result(part)


# ---------------------------------------------------------------------------
# feature commands


def _feature_add_schema() -> dict:
    """Dynamic schema: the type enum lists feature types registered right now."""
    items: list[str] = []
    for feature_type in list_feature_types():
        names = ", ".join(feature_type.schema.get("properties", {}))
        items.append(f"{feature_type.name}（{feature_type.label}；參數：{names}）")
    return {
        "type": "object",
        "properties": {
            "part_id": {"type": "string", "description": "零件 id"},
            "type": {
                "type": "string",
                "enum": [ft.name for ft in list_feature_types()],
                "description": "特徵型別：" + "；".join(items),
            },
            "params": {
                "type": "object",
                "default": {},
                "description": "特徵參數（依 type 而定）",
            },
            "name": {"type": "string", "description": "特徵名稱（可省略；空字串同樣自動命名）"},
            "index": {"type": "integer", "description": "插入順位（可省略，0 起算）"},
        },
        "required": ["part_id", "type"],
    }


def default_feature_name(part: "Part", stem: str) -> str:
    """``stem`` plus the next free number among the part's features named ``stem<N>``."""
    pattern = re.compile(rf"^{re.escape(stem)}(\d+)$")
    used = [int(m.group(1)) for f in part.features if (m := pattern.match(f.name))]
    return f"{stem}{max(used, default=0) + 1}"


def _cmd_feature_add(document: "Document", params: dict) -> dict:
    part = _get_part(document, params["part_id"])
    type_name = params["type"]
    try:
        feature_type = get_feature_type(type_name)
    except KeyError:
        raise _unknown_type_error(type_name) from None

    user_params = dict(params.get("params") or {})
    provided_name = (params.get("name") or "").strip()
    _validated_params(provided_name or feature_type.label, user_params, type_name)
    # copy the caller's dict so later mutation cannot reach into the document
    user_params = copy.deepcopy(user_params)

    feature = Feature(
        id=document.new_id("f"),
        type=type_name,
        name=provided_name or default_feature_name(part, feature_type.display_label(user_params)),
        params=user_params,
    )
    try:
        part.insert_feature(feature, params.get("index"))
    except IndexError as exc:
        raise CommandError(
            f"加入特徵失敗：特徵 '{feature.name}'（零件 '{part.id}'）的插入位置 {params.get('index')} 超出範圍 0..{len(part.features)}"
        ) from None
    return _feature_result(part, feature)


def _cmd_feature_edit(document: "Document", params: dict) -> dict:
    part = _get_part(document, params["part_id"])
    feature = _get_feature(part, params["feature_id"])
    if "params" in params:
        merged = dict(feature.params)
        for key, value in params["params"].items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        _validated_params(feature.name, merged, feature.type)
        changed = [
            ("feature", feature.id, key)
            for key in dict.fromkeys([*feature.params, *merged])
            if (key in feature.params) != (key in merged) or feature.params.get(key) != merged.get(key)
        ]
        with scoped_edit(part, params.get("config_scope", "auto"), changed):
            # detached from both the caller's dict and the previous record
            feature.params = copy.deepcopy(merged)
    if "name" in params:
        new_name = params["name"].strip()
        if not new_name:
            raise CommandError(f"特徵 '{feature.name}' 的新名稱不可只有空白")
        feature.name = new_name
    return _feature_result(part, feature)


def _cmd_feature_delete(document: "Document", params: dict) -> None:
    part = _get_part(document, params["part_id"])
    _get_feature(part, params["feature_id"])
    part.remove_feature(params["feature_id"])


def _cmd_feature_suppress(document: "Document", params: dict) -> None:
    part = _get_part(document, params["part_id"])
    _get_feature(part, params["feature_id"])
    try:
        with part.configs.editing(params.get("config") or None):
            feature = _get_feature(part, params["feature_id"])
            changed = [("suppressed", feature.id)] if bool(feature.suppressed) != params["suppressed"] else []
            with scoped_edit(part, params.get("config_scope", "this"), changed):
                feature.suppressed = params["suppressed"]
    except ConfigError as exc:
        raise CommandError(str(exc)) from None


def _cmd_feature_move(document: "Document", params: dict) -> dict:
    part = _get_part(document, params["part_id"])
    _get_feature(part, params["feature_id"])
    try:
        part.move_feature(params["feature_id"], params["index"])
    except IndexError:
        raise CommandError(
            f"移動特徵失敗：特徵 '{params['feature_id']}'（零件 '{part.id}'）的新位置 {params['index']} 超出範圍 0..{len(part.features) - 1}"
        ) from None
    return _summary_result(part)


def _cmd_rollback_set(document: "Document", params: dict) -> dict:
    part = _get_part(document, params["part_id"])
    try:
        part.set_rollback(params["index"])
    except ValueError:
        raise CommandError(
            f"設定回溯失敗：零件 '{part.id}' 的回溯位置 {params['index']} 超出範圍 0..{len(part.features)}"
        ) from None
    return _summary_result(part)


#: Fixed items of the datum display; reference planes/axes are addressed by feature id.
DATUM_ITEMS = ("origin", "top", "front", "right", "axes", "reference", "sketches", "sketch_pictures")
_DATUM_ITEM_TEXT = (
    "origin＝原點；top／front／right＝上視／前視／右視基準面；axes＝座標軸標記；"
    "reference＝所有參考幾何（基準面與基準軸）；sketches＝特徵樹中所有草圖的線條；sketch_pictures＝草圖的描圖圖片（在 3D 視圖）；或單一基準面／基準軸特徵的 id"
)


def _cmd_datum_visibility_set(document: "Document", params: dict) -> dict:
    item = params["item"]
    if item not in DATUM_ITEMS:
        known = any(
            f.id == item and f.type in ("ref_plane", "ref_axis")
            for part in document.parts
            for f in part.features
        )
        if not known:
            raise CommandError(
                f"找不到可顯示或隱藏的項目 '{item}'（可用：{'、'.join(DATUM_ITEMS)}，或基準面／基準軸特徵 id）"
            )
    document.set_hidden(item, not params["visible"])
    return {"item": item, "visible": params["visible"]}


# ---------------------------------------------------------------------------
# specs


def _schema(*required: str, **properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(required)}


_PART_ID = {"type": "string", "description": "零件 id"}
_FEATURE_ID = {"type": "string", "description": "特徵 id"}
_NAME = {"type": "string", "minLength": 1}
_CONFIG_SCOPE = {
    "type": "string",
    "enum": list(SCOPES),
    "default": "auto",
    "description": (
        "零件有多個組態時，這次修改套用到哪裡：this＝只改使用中的組態；all＝所有組態；"
        "auto（預設）＝使用中是預設組態時等於 all，使用中是其他組態時等於 this。只有一個組態時沒有差別"
    ),
}


def _builtin_specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="document_rename",
            description="把目前文件改名。參數 name：新的文件名稱（字串）。",
            label="重新命名文件",
            schema=_schema(
                "name",
                name={**_NAME, "description": "新的文件名稱"},
            ),
            handler=_cmd_document_rename,
        ),
        CommandSpec(
            name="part_create",
            description="建立一個新零件。參數 name：零件名稱（字串，預設「零件」）。回傳 data.part_id。",
            label="新增零件",
            schema=_schema(
                name={**_NAME, "default": "零件", "description": "零件名稱"},
            ),
            handler=_cmd_part_create,
        ),
        CommandSpec(
            name="part_rename",
            description="把零件改名。參數 part_id：零件 id；name：新的零件名稱。",
            label="重新命名零件",
            schema=_schema(
                "part_id",
                "name",
                part_id=_PART_ID,
                name={**_NAME, "description": "新的零件名稱"},
            ),
            handler=_cmd_part_rename,
        ),
        CommandSpec(
            name="part_delete",
            description="刪除整個零件及其所有特徵。參數 part_id：要刪除的零件 id。",
            label="刪除零件",
            schema=_schema(
                "part_id",
                part_id=_PART_ID,
            ),
            handler=_cmd_part_delete,
        ),
        CommandSpec(
            name="feature_add",
            description=(
                "在零件加入一個特徵。參數 part_id：零件 id；type：特徵型別（見 enum）；"
                "params：該型別的參數物件；name：特徵名稱（可省略或給空字串，皆走自動編號）；index：插入順位（可省略，預設加到尾端）。回傳 data.feature_id 與 state。"
            ),
            label="新增特徵",
            schema=_feature_add_schema,
            handler=_cmd_feature_add,
            feature_type_variants=True,
        ),
        CommandSpec(
            name="feature_edit",
            description=(
                "編輯既有特徵的參數或名稱。參數 part_id：零件 id；feature_id：特徵 id；"
                "params：要合併的參數（鍵與值的格式同該特徵型別新增時的參數；鍵覆蓋，值 null 表示刪除該鍵，"
                "巢狀物件如 sketch 會整個取代）；name：新的特徵名稱（可省略）。回傳同 feature_add。"
            ),
            label="編輯特徵",
            schema=_schema(
                "part_id",
                "feature_id",
                part_id=_PART_ID,
                feature_id=_FEATURE_ID,
                params={"type": "object", "description": "要合併的參數（值 null 表示刪除該鍵）"},
                name={**_NAME, "description": "新的特徵名稱"},
                config_scope=_CONFIG_SCOPE,
            ),
            handler=_cmd_feature_edit,
        ),
        CommandSpec(
            name="feature_delete",
            description="刪除一個特徵。參數 part_id：零件 id；feature_id：特徵 id。",
            label="刪除特徵",
            schema=_schema(
                "part_id",
                "feature_id",
                part_id=_PART_ID,
                feature_id=_FEATURE_ID,
            ),
            handler=_cmd_feature_delete,
        ),
        CommandSpec(
            name="feature_suppress",
            description=(
                "壓縮（抑制）或恢復壓縮特徵。參數 part_id：零件 id；feature_id：特徵 id；suppressed：true 壓縮、false 恢復（預設 true）。"
                "零件有多個組態時，預設只改使用中的組態（config 可指定別的組態；config_scope=all 則所有組態一起改）。"
            ),
            label="抑制特徵",
            schema=_schema(
                "part_id",
                "feature_id",
                part_id=_PART_ID,
                feature_id=_FEATURE_ID,
                suppressed={"type": "boolean", "default": True, "description": "true 抑制、false 解除"},
                config={"type": "string", "description": "要改哪個組態的壓縮狀態（省略＝使用中的組態）"},
                config_scope={
                    "type": "string", "enum": list(SCOPES), "default": "this",
                    "description": "有多個組態時：this＝只改這個組態（預設）；all＝所有組態都一樣",
                },
            ),
            handler=_cmd_feature_suppress,
        ),
        CommandSpec(
            name="feature_move",
            description="把特徵移到指定順位。參數 part_id：零件 id；feature_id：特徵 id；index：新的順位（0 起算）。",
            label="移動特徵",
            schema=_schema(
                "part_id",
                "feature_id",
                "index",
                part_id=_PART_ID,
                feature_id=_FEATURE_ID,
                index={"type": "integer", "description": "新的順位（0 起算）"},
            ),
            handler=_cmd_feature_move,
        ),
        CommandSpec(
            name="rollback_set",
            description="設定該零件的回溯棒位置，其後的特徵暫不重建。參數 part_id：零件 id；index：位置（0..特徵數），null 表示全部啟用。",
            label="設定回溯",
            schema=_schema(
                "part_id",
                "index",
                part_id=_PART_ID,
                index={
                    "type": ["integer", "null"],
                    "description": "回溯棒位置（0..特徵數）；null 表示全部啟用",
                },
            ),
            handler=_cmd_rollback_set,
        ),
        CommandSpec(
            name="param_set",
            description="新增或覆寫零件參數（全域變數；值可為數值或運算式字串，供特徵參數引用）。參數 part_id：零件 id；name：參數名稱；value：數值或運算式。",
            label="設定參數",
            schema=_schema(
                "part_id",
                "name",
                "value",
                part_id=_PART_ID,
                name={"type": "string", "minLength": 1, "description": "參數名稱"},
                value={"type": ["number", "string"], "description": "數值或運算式字串"},
                config_scope=_CONFIG_SCOPE,
            ),
            handler=_cmd_param_set,
        ),
        CommandSpec(
            name="param_delete",
            description="刪除零件參數。參數 part_id：零件 id；name：參數名稱。",
            label="刪除參數",
            schema=_schema(
                "part_id",
                "name",
                part_id=_PART_ID,
                name={"type": "string", "minLength": 1, "description": "參數名稱"},
            ),
            handler=_cmd_param_delete,
        ),
        CommandSpec(
            name="datum_visibility_set",
            description=(
                "顯示或隱藏基準幾何（不影響模型、不進復原記錄，會隨文件儲存）。"
                "參數 item：" + _DATUM_ITEM_TEXT + "；visible：true 顯示、false 隱藏。"
            ),
            label="顯示／隱藏基準",
            schema=_schema(
                "item",
                "visible",
                item={"type": "string", "minLength": 1, "description": _DATUM_ITEM_TEXT},
                visible={"type": "boolean", "description": "true 顯示、false 隱藏"},
            ),
            handler=_cmd_datum_visibility_set,
            view_only=True,
        ),
    ]


def register_builtin_commands(registry: CommandRegistry) -> None:
    """Register all built-in commands into ``registry``, skipping duplicates."""
    for spec in _builtin_specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
