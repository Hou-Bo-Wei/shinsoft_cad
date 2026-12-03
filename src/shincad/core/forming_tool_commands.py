"""Command ``forming_tool_from_part``: a custom sheet-metal forming tool made from another part of the document.

The tool body is the other part's solid (its stopping face on the sheet plane), the 移除面 (faces left open) are picked on
that body and the 定位草圖 (locating sketch) of that part says where its sheet plane is. All three are stored in a
``forming_tool`` feature with ``tool="custom"`` (the body as packed BREP), so the target part stays self-contained.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from shincad.core.builtin_commands import _cmd_feature_add
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.kernel import imported
from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

if TYPE_CHECKING:
    from shincad.core.document import Document, Part

__all__ = ["locating_frame", "register_commands"]


def _part(document: "Document", part_id: str) -> "Part":
    try:
        return document.get_part(part_id)
    except KeyError:
        raise CommandError(f"找不到零件 '{part_id}'") from None


def locating_frame(part: "Part", sketch_id: str | None) -> dict | None:
    """``{origin, x_dir, normal}`` of the plane of the locating sketch ``sketch_id`` of ``part`` (``None``: no sketch)."""
    if not sketch_id:
        return None
    feature = next((f for f in part.features if f.id == sketch_id), None)
    if feature is None or feature.type != "sketch":
        raise CommandError(f"零件 '{part.name}' 裡沒有草圖特徵 '{sketch_id}'（定位草圖）")
    from shincad.sketch.model import Sketch

    data = dict(feature.params.get("sketch") or {})
    plane = (part.resolved.get(feature.id) or {}).get("plane")
    if plane:
        data["plane"] = plane
    try:
        sketch_plane = Sketch.from_dict(data).plane
    except Exception as exc:  # noqa: BLE001
        raise CommandError(f"定位草圖 '{feature.name}' 無法解析：{exc}") from None
    return {
        "origin": [float(c) for c in sketch_plane.origin],
        "x_dir": [float(c) for c in sketch_plane.x_dir],
        "normal": [float(c) for c in sketch_plane.normal],
    }


def _cmd_from_part(document: "Document", params: dict) -> dict:
    target = _part(document, params["part_id"])
    source = _part(document, params["source_part_id"])
    if source.id == target.id:
        raise CommandError("成形工具的來源零件不能是鈑金零件本身")
    source.rebuild()
    shape = source.shape
    if shape is None or not shape.Solids():
        raise CommandError(f"來源零件 '{source.name}' 沒有實體，不能當成形工具")
    remove: list[dict] = []
    for ref in params.get("remove_faces") or []:
        if not isinstance(ref, dict) or ref.get("kind") != "face":
            raise CommandError(f"移除面必須是 face 參照，目前為 {ref!r}")
        try:
            refs.resolve_face_reference(shape, ref.get("selector"))
        except StaleReferenceError as exc:
            raise CommandError(f"移除面在來源零件上找不到：{exc}") from None
        remove.append(ref)
    for index in params.get("remove_face_indices") or []:
        try:
            remove.append({"kind": "face", "selector": refs.face_reference(shape, int(index))})
        except StaleReferenceError as exc:
            raise CommandError(str(exc)) from None
    try:
        data = imported.pack_shape(shape)
    except KernelError as exc:
        raise CommandError(str(exc)) from None
    feature_params: dict = {
        "face": params["face"],
        "tool": "custom",
        "tool_data": data,
        "tool_faces": remove,
        "tool_name": source.name,
    }
    frame = locating_frame(source, params.get("locating_sketch"))
    if frame is not None:
        feature_params["tool_frame"] = frame
    for key in ("position", "rotation", "flip"):
        if key in params:
            feature_params[key] = params[key]
    return _cmd_feature_add(document, {"part_id": target.id, "type": "forming_tool", "params": feature_params, "name": params.get("name")})


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="forming_tool_from_part",
            description=(
                "自訂成形工具（鈑金）：把文件裡另一個零件當成形工具壓在鈑金零件的平面上。來源零件的實體是工具本體，"
                "它的停止面要落在定位草圖的平面上（沒有定位草圖＝來源零件的上視基準面），本體朝草圖法向那一側長出去；"
                "remove_faces／remove_face_indices 是本體上要保持開口的面（移除面，停止面自動開口）；鈑金會沿本體外形成形、壁厚等於板厚。"
                "face 是鈑金零件要壓的平面，position／rotation／flip 與 forming_tool 相同。結果是一個 forming_tool 特徵（tool=custom），本體以文字存在特徵裡。"
            ),
            label="自訂成形工具",
            schema={
                "type": "object",
                "properties": {
                    "part_id": {"type": "string", "description": "要加成形工具的鈑金零件 id"},
                    "source_part_id": {"type": "string", "description": "當成形工具本體的零件 id（另一個零件）"},
                    "face": {"type": "object", "description": "要壓成形的鈑金表面（平面）：{\"kind\": \"face\", \"selector\": <面選取器>}"},
                    "remove_faces": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "選填：來源零件實體上的移除面，{\"kind\": \"face\", \"selector\": ...} 清單",
                    },
                    "remove_face_indices": {
                        "type": "array",
                        "items": {"type": "integer", "minimum": 0},
                        "description": "選填：移除面的面編號（來源零件實體，與 remove_faces 擇一或並用）",
                    },
                    "locating_sketch": {"type": "string", "description": "選填：來源零件裡定位草圖的特徵 id；它的平面＝鈑金表面"},
                    "position": {"type": "array", "items": {"type": ["number", "string"]}, "minItems": 3, "maxItems": 3},
                    "rotation": {"type": ["number", "string"], "description": "繞面法線旋轉（度）"},
                    "flip": {"type": "boolean"},
                    "name": {"type": "string", "description": "選填：特徵名稱"},
                },
                "required": ["part_id", "source_part_id", "face"],
                "additionalProperties": False,
            },
            handler=_cmd_from_part,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    """Register ``forming_tool_from_part`` (idempotent)."""
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
