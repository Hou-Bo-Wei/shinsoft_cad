"""Commands of wave AB: switching a feature's type in place (圓角 <-> 倒角) and the multibody body commands."""

from __future__ import annotations

import copy
import re
from typing import TYPE_CHECKING

from shincad.core.builtin_commands import (
    _feature_result,
    _get_feature,
    _get_part,
    _unknown_type_error,
    _validated_params,
    default_feature_name,
)
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.core.features import get_feature_type

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]


def _has_default_name(name: str, stem: str) -> bool:
    return re.fullmatch(rf"{re.escape(stem)}\d+", name) is not None


def _cmd_feature_retype(document: "Document", params: dict) -> dict:
    part = _get_part(document, params["part_id"])
    feature = _get_feature(part, params["feature_id"])
    new_type = params["type"]
    try:
        new_feature_type = get_feature_type(new_type)
    except KeyError:
        raise _unknown_type_error(new_type) from None
    new_params = copy.deepcopy(dict(params.get("params") or {}))
    _validated_params(feature.name, new_params, new_type)
    old_stem = get_feature_type(feature.type).display_label(feature.params)
    explicit = (params.get("name") or "").strip()
    keep_default = _has_default_name(feature.name, old_stem)
    feature.type = new_type
    feature.params = new_params
    if explicit:
        feature.name = explicit
    elif keep_default:
        feature.name = default_feature_name(part, new_feature_type.display_label(new_params))
    part.rebuild()
    status = part.statuses.get(feature.id)
    return {
        "feature_id": feature.id,
        "state": status.state if status is not None else "error",
        "message": status.message if status is not None else "",
        "summary": part.summary(),
    }


def _cmd_part_import_file(document: "Document", params: dict) -> dict:
    from pathlib import Path

    from shincad.core.features import Feature
    from shincad.kernel import imported
    from shincad.kernel.errors import KernelError

    part = _get_part(document, params["part_id"])
    path = Path(params["path"])
    try:
        kind = imported.format_of(path)
        shape = imported.read_cad_file(path)
        data = imported.pack_shape(shape)
    except KernelError as exc:
        raise CommandError(str(exc)) from None
    feature_params = {"data": data, "source": path.name, "format": kind, "merge": bool(params.get("merge", False))}
    feature_type = get_feature_type("imported_body")
    feature = Feature(
        id=document.new_id("f"),
        type="imported_body",
        name=default_feature_name(part, feature_type.display_label(feature_params)),
        params=feature_params,
    )
    part.insert_feature(feature, params.get("index"))
    return _feature_result(part, feature)


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="part_import_file",
            description=(
                "把 STEP（.step／.stp）或 IGES（.iges／.igs）檔的實體匯入零件，成為「輸入」特徵（沒有特徵歷程，之後的特徵可繼續加工）。"
                "參數 part_id；path：檔案的完整路徑；merge：零件已有實體時 false＝當成另一個本體（預設）、true＝與既有實體聯集；"
                "index：插入順位（可省略）。回傳同 feature_add。"
            ),
            label="匯入檔案",
            schema={
                "type": "object",
                "properties": {
                    "part_id": {"type": "string", "description": "零件 id"},
                    "path": {"type": "string", "description": "STEP／IGES 檔案的完整路徑"},
                    "merge": {"type": "boolean", "default": False, "description": "與既有實體聯集（預設 false＝另一個本體）"},
                    "index": {"type": "integer", "description": "插入順位（可省略，0 起算）"},
                },
                "required": ["part_id", "path"],
            },
            handler=_cmd_part_import_file,
            touches_files=True,
        ),
        CommandSpec(
            name="feature_retype",
            description=(
                "把既有特徵就地換成另一種型別（例如把圓角 fillet 改成倒角 chamfer，保留特徵 id 與在樹中的位置，一個復原步驟）。"
                "參數 part_id；feature_id；type：新的特徵型別；params：新型別的完整參數（取代原參數，不合併）；"
                "name：新名稱（省略時，若原名稱是自動編號的「圓角1」之類，會改成新型別的自動編號名稱）。回傳同 feature_add。"
            ),
            label="更換特徵型別",
            schema={
                "type": "object",
                "properties": {
                    "part_id": {"type": "string", "description": "零件 id"},
                    "feature_id": {"type": "string", "description": "特徵 id"},
                    "type": {"type": "string", "description": "新的特徵型別名稱，例如 fillet、chamfer"},
                    "params": {"type": "object", "default": {}, "description": "新型別的完整參數（取代原參數）"},
                    "name": {"type": "string", "description": "新的特徵名稱（可省略）"},
                },
                "required": ["part_id", "feature_id", "type"],
            },
            handler=_cmd_feature_retype,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
