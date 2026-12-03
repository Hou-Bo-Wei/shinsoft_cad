"""Commands of the 動作研究 keyframe timeline: poses of the components at key times, interpolated when played."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from shincad.assembly import nested
from shincad.assembly.keyframes import INTERPOLATIONS, Keyframe
from shincad.assembly.model import Assembly, get_assembly, set_assembly
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]

_TIME_EPS = 1e-6


def _assembly(document: "Document") -> Assembly:
    try:
        return get_assembly(document)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _time(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise CommandError(f"時間必須是不小於 0 的數字（秒），收到 {value!r}")
    return float(value)


def _poses_param(assembly: Assembly, given: Any) -> dict[str, list[float]]:
    """The poses of a key: the given ``{component id: 16 numbers}`` or the assembly's stored poses."""
    if given is None:
        return {cid: np.asarray(pose, dtype=float).reshape(-1).tolist() for cid, pose in nested.stored_poses(assembly).items()}
    if not isinstance(given, dict) or not given:
        raise CommandError("poses 必須是 {零組件 id: 16 個數字} 的物件")
    known = set(nested.stored_poses(assembly))
    out: dict[str, list[float]] = {}
    for cid, flat in given.items():
        if cid not in known:
            raise CommandError(f"找不到零組件 '{cid}'")
        values = np.asarray(flat, dtype=float).reshape(-1)
        if values.size != 16 or not np.isfinite(values).all():
            raise CommandError(f"零組件 '{cid}' 的姿態必須是 16 個有限數字（4×4 矩陣，列優先）")
        out[cid] = values.tolist()
    return out


def _check_free_time(assembly: Assembly, time: float, ignore: str | None = None) -> None:
    for key in assembly.timeline.keys:
        if key.id != ignore and abs(key.time - time) < _TIME_EPS:
            raise CommandError(f"{time:g} 秒已經有關鍵影格「{key.name or key.id}」，請換一個時間")


def _key(assembly: Assembly, key_id: str) -> Keyframe:
    try:
        return assembly.timeline.key(key_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _describe(assembly: Assembly) -> dict:
    timeline = assembly.timeline
    return {
        "interpolation": timeline.interpolation,
        "solve_mates": timeline.solve_mates,
        "duration": timeline.duration,
        "keys": [{"id": k.id, "name": k.name, "time": k.time, "components": sorted(k.poses)} for k in timeline.sorted_keys()],
    }


def _cmd_get(document: "Document", params: dict) -> dict:
    return _describe(_assembly(document))


def _cmd_key_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    time = _time(params["time"])
    _check_free_time(assembly, time)
    key = Keyframe(assembly.timeline.next_id(), time, _poses_param(assembly, params.get("poses")), str(params.get("name") or ""))
    assembly.timeline.keys.append(key)
    set_assembly(document, assembly)
    return {"key_id": key.id, "time": key.time}


def _cmd_key_edit(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    key = _key(assembly, params["key_id"])
    if "time" in params:
        time = _time(params["time"])
        _check_free_time(assembly, time, ignore=key.id)
        key.time = time
    if "name" in params:
        key.name = str(params["name"]).strip()
    set_assembly(document, assembly)
    return {"key_id": key.id, "time": key.time}


def _cmd_key_update(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    key = _key(assembly, params["key_id"])
    key.poses = _poses_param(assembly, params.get("poses"))
    set_assembly(document, assembly)
    return {"key_id": key.id, "components": len(key.poses)}


def _cmd_key_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    key = _key(assembly, params["key_id"])
    assembly.timeline.keys.remove(key)
    set_assembly(document, assembly)
    return {"key_id": key.id}


def _cmd_settings(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    if "interpolation" in params:
        if params["interpolation"] not in INTERPOLATIONS:
            raise CommandError(f"插值方式必須是 {'、'.join(INTERPOLATIONS)} 之一")
        assembly.timeline.interpolation = params["interpolation"]
    if "solve_mates" in params:
        assembly.timeline.solve_mates = bool(params["solve_mates"])
    if params.get("clear"):
        assembly.timeline.keys = []
    set_assembly(document, assembly)
    return _describe(assembly)


def _specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, properties: dict, required: list[str], handler: Any) -> CommandSpec:
        return CommandSpec(
            name=name, description=description, label=label, handler=handler, assembly_only=True,
            schema={"type": "object", "properties": properties, "required": required},
        )

    key_id = {"type": "string", "description": "關鍵影格 id（motion_key_add 回傳的 key_id）"}
    time = {"type": "number", "minimum": 0, "description": "時間（秒）"}
    poses = {
        "type": "object",
        "description": "各零組件的姿態 {零組件 id: [16 個數字，4×4 矩陣列優先]}；省略＝取組合件目前的位置（先用 component_move 等指令擺好位置再加關鍵影格）",
    }
    return [
        spec("motion_get", "讀出動作研究的關鍵影格時間軸：插值方式、總長度（秒）與每個關鍵影格的 id、名稱、時間、涵蓋的零組件。只讀。", "讀取動作研究", {}, [], _cmd_get),
        spec(
            "motion_key_add",
            "在動作研究時間軸的 time 秒加一個關鍵影格，記錄零組件此刻的位置；播放時零組件在關鍵影格之間平順移動（位置線性、旋轉球面插值；不求結合）。"
            "典型用法：第 0 秒加一個，把零組件移到新位置，第 N 秒再加一個。回傳 data.key_id。",
            "加入關鍵影格", {"time": time, "poses": poses, "name": {"type": "string", "description": "名稱"}}, ["time"], _cmd_key_add,
        ),
        spec("motion_key_edit", "修改關鍵影格的時間（秒）或名稱。", "編輯關鍵影格", {"key_id": key_id, "time": time, "name": {"type": "string"}}, ["key_id"], _cmd_key_edit),
        spec("motion_key_update", "用零組件目前的位置（或 poses）重新記錄一個關鍵影格。", "更新關鍵影格", {"key_id": key_id, "poses": poses}, ["key_id"], _cmd_key_update),
        spec("motion_key_delete", "刪除一個關鍵影格。", "刪除關鍵影格", {"key_id": key_id}, ["key_id"], _cmd_key_delete),
        spec(
            "motion_settings_set",
            "設定時間軸的插值方式（linear 線性／smooth 平順）；solve_mates=true 時播放會解算結合：位置在關鍵影格之間改變的零組件照關鍵影格走，"
            "其他零組件（連桿、滑塊…）由結合帶動；clear=true 刪除所有關鍵影格。", "動作研究設定",
            {"interpolation": {"type": "string", "enum": list(INTERPOLATIONS)}, "solve_mates": {"type": "boolean", "description": "是否解算結合"}, "clear": {"type": "boolean"}},
            [], _cmd_settings,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for command in _specs():
        try:
            registry.register(command)
        except DuplicateCommandError:
            pass
