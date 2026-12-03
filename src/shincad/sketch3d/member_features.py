"""Feature type ``structural_member`` (結構構件): profiles along the segments of 2D and 3D sketches.

It lives here (not in ``core``) because it reads sketches, and ``core`` must not import them. The other weldment
features (修剪/延伸, 頂蓋, 角板) are in :mod:`shincad.core.weldment_features` and share the member records this
feature publishes.
"""

from __future__ import annotations

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.weldment_features import STRUCTURAL_MEMBER, append_bodies, fail, previous_members
from shincad.kernel import weld_profiles as wp
from shincad.kernel import weldment
from shincad.kernel.errors import KernelError
from shincad.sketch.features import _SKETCH_FEATURE_TYPE, _upstream_sketch_model
from shincad.sketch.model import Arc, Line, Spline
from shincad.sketch.profiles import _edge_for
from shincad.sketch3d.model import Sketch3D, Sketch3DError
from shincad.sketch3d.wire import edge_of

__all__ = ["register_member_features", "segments_of_sketch"]

_CORNER_ENUM = list(weldment.CORNERS)
_ANCHOR_ENUM = list(wp.ANCHORS)

_GROUP_SCHEMA = {
    "type": "object",
    "properties": {
        "sketch": {"type": "string", "minLength": 1, "description": "草圖特徵 id（一般草圖或 3D 草圖，必須排在本特徵之前）"},
        "entities": {
            "type": "array",
            "items": {"type": "string"},
            "description": "選填：只用草圖中這些線／弧／雲形線的 id（省略＝草圖裡所有非建構的線、弧、雲形線）",
        },
        "rotation": {"type": ["number", "string"], "description": "選填：這個群組的輪廓旋轉角（度），省略＝用整體設定"},
        "mirror": {"type": "boolean", "description": "選填：這個群組的輪廓左右鏡射"},
        "pierce": {"type": "string", "enum": _ANCHOR_ENUM, "description": "選填：這個群組的貫穿點"},
        "corner": {"type": "string", "enum": _CORNER_ENUM, "description": "選填：這個群組的角落處理"},
        "gap": {"type": ["number", "string"], "description": "選填：這個群組的間隙 (mm)"},
    },
    "required": ["sketch"],
    "additionalProperties": False,
}

_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "profile_type": {
            "type": "string",
            "default": "square_tube",
            "description": (
                "型材種類 id，內建：square_tube 方管、rect_tube 矩形管、pipe 圓管、angle 角鋼、channel C 型鋼、"
                "h_beam H 型鋼、i_beam I 型鋼（程式庫可由使用者的 weld_profiles.json 擴充，可用 weld_profile_list 指令查詢）"
            ),
        },
        "size": {
            "type": "string",
            "default": "40x40x3",
            "description": "型材尺寸，例如方管 40x40x3（寬x高x壁厚）、圓管 48.6x3.5（外徑x壁厚）、角鋼 50x50x6、H 型鋼 150x150x7x10；用 weld_profile_list 查詢每種型材的尺寸",
        },
        "groups": {
            "type": "array",
            "minItems": 1,
            "items": _GROUP_SCHEMA,
            "description": "構件路徑群組：每個群組是一個草圖（一般草圖或 3D 草圖）的線段，每條線段放一根構件，各自成為一個本體",
        },
        "rotation": {"type": ["number", "string"], "default": 0, "description": "輪廓繞構件軸線的旋轉角（度）"},
        "mirror": {"type": "boolean", "default": False, "description": "輪廓左右鏡射（對角鋼、C 型鋼這類不對稱型材有用）"},
        "pierce": {
            "type": "string",
            "enum": _ANCHOR_ENUM,
            "default": "center",
            "description": (
                "貫穿點（輪廓上對準草圖線的點）：center 中心、tl／tm／tr 上緣左／中／右、ml／mr 左右緣中點、bl／bm／br 下緣左／中／右"
            ),
        },
        "corner": {
            "type": "string",
            "enum": _CORNER_ENUM,
            "default": "miter",
            "description": (
                "角落處理：miter＝斜接（兩根都切一半）、butt1＝對接1（先出現的構件直通，另一根對接上去）、"
                "butt2＝對接2（後出現的直通）、none＝不處理。構件端點落在另一根構件中間（T 型接頭）時一律對接"
            ),
        },
        "gap": {"type": ["number", "string"], "default": 0, "description": "角落處理後兩構件之間留的間隙 (mm)"},
    },
    "required": ["groups"],
    "additionalProperties": False,
}


def _number(ctx: BuildContext, value: object, what: str) -> float:
    try:
        result = float(ctx.table.evaluate(value))
    except Exception as exc:  # noqa: BLE001  (ParameterError and friends)
        raise fail(ctx, f"{what}無效：{exc}") from None
    if result != result or abs(result) == float("inf"):
        raise fail(ctx, f"{what}必須是有限數值")
    return result


def segments_of_sketch(ctx: BuildContext, sketch_id: str, entities: list[str] | None) -> list[tuple[str, cadquery.Edge]]:
    """``(entity id, edge)`` of the usable curves of an upstream 2D or 3D sketch."""
    record = ctx.upstream_feature(sketch_id)
    wanted = set(entities) if entities else None
    result: list[tuple[str, cadquery.Edge]] = []
    if record.type == "sketch3d":
        try:
            sketch = Sketch3D.from_dict(record.params["sketch"])
        except Sketch3DError as exc:
            raise fail(ctx, f"3D 草圖 {record.name!r} 無法使用：{exc}") from None
        for table in (sketch.lines, sketch.arcs, sketch.splines):
            for entity_id, entity in table.items():
                if entity.construction or (wanted is not None and entity_id not in wanted):
                    continue
                result.append((entity_id, edge_of(sketch, entity_id)))
    elif record.type == _SKETCH_FEATURE_TYPE:
        try:
            sketch2 = _upstream_sketch_model(ctx, record)
        except FeatureError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise fail(ctx, f"草圖 {record.name!r} 無法使用：{exc}") from None
        references = sketch2.reference_members()
        for entity_id, entity in sketch2.entities.items():
            if not isinstance(entity, (Line, Arc, Spline)) or entity.construction or entity_id in references:
                continue
            if wanted is not None and entity_id not in wanted:
                continue
            try:
                result.append((entity_id, _edge_for(sketch2, entity_id)))
            except Exception as exc:  # noqa: BLE001
                raise fail(ctx, f"草圖 {record.name!r} 的 {entity_id} 無法轉成線段：{exc}") from None
    else:
        raise fail(ctx, f"群組的草圖 {record.name!r}（型別 {record.type}）不是草圖或 3D 草圖")
    if not result:
        raise fail(ctx, f"草圖 {record.name!r} 裡沒有可放構件的線段")
    return result


def _vec(v: cadquery.Vector) -> tuple[float, float, float]:
    return (v.x, v.y, v.z)


def _build(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SCHEMA)
    params = ctx.feature.params
    try:
        spec = wp.get_profile(params["profile_type"], params["size"])
    except KernelError as exc:
        raise fail(ctx, str(exc)) from None
    base_rotation = _number(ctx, params["rotation"], "參數 rotation")
    base_gap = _number(ctx, params["gap"], "參數 gap")
    inputs: list[weldment.MemberInput] = []
    for group_index, group in enumerate(params["groups"]):
        rotation = _number(ctx, group["rotation"], "群組的 rotation") if "rotation" in group else base_rotation
        gap = _number(ctx, group["gap"], "群組的 gap") if "gap" in group else base_gap
        mirror = bool(group.get("mirror", params["mirror"]))
        pierce = group.get("pierce", params["pierce"])
        corner = group.get("corner", params["corner"])
        for entity_id, edge in segments_of_sketch(ctx, group["sketch"], group.get("entities")):
            start, end = _vec(edge.startPoint()), _vec(edge.endPoint())
            straight = edge.geomType() == "LINE"
            inputs.append(
                weldment.MemberInput(
                    start, end, spec, rotation=rotation, mirror=mirror, pierce=pierce, corner=corner, gap=gap,
                    edge=None if straight else edge, group=group_index, source=f"{group['sketch']}:{entity_id}",
                )
            )
    try:
        built = weldment.build_members(inputs)
    except KernelError as exc:
        raise fail(ctx, str(exc)) from None
    records = previous_members(ctx)
    start_count = sum(1 for r in records if r.get("feature") == ctx.feature.id)
    for number, member in enumerate(built, start=start_count + 1):
        member.info["feature"] = ctx.feature.id
        member.info["name"] = f"{ctx.feature.name}[{number}]"
        records.append(member.info)
    ctx.publish_resolved({"kind": "weldment", "members": records})
    return append_bodies(ctx.shape, [m.solid for m in built])


_TYPE = FeatureType(
    name=STRUCTURAL_MEMBER,
    label="結構構件",
    schema=_SCHEMA,
    build=_build,
    description=(
        "熔接件的結構構件：把型材（profile_type＋size，例如方管 square_tube 40x40x3）沿 groups 裡草圖（一般草圖或 3D 草圖）的每條線段放一根構件，"
        "每根構件是獨立的本體。rotation／mirror／pierce 決定輪廓的方位與貫穿點；相接的構件依 corner 處理（miter 斜接、butt1／butt2 對接、none），"
        "gap 為間隙。弧與雲形線也會沿曲線掃出構件（不做角落處理）。結果列在除料清單（cutlist_get 指令）。"
    ),
)


def register_member_features() -> None:
    register_feature_type(_TYPE, replace=True)
