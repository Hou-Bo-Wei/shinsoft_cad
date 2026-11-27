"""Feature types ``sweep`` (掃出填料／除料) and ``loft`` (疊層拉伸填料／除料).

Both take closed profiles from earlier ``sketch`` features. A sweep also takes a
path sketch (an open or closed chain of lines and arcs, possibly on another
plane than the profile); a loft goes through two or more profile sketches in the
order given. Guide curves and end tangency are not supported (the tangency
parameters only accept ``none``).
"""

from __future__ import annotations

import cadquery

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.kernel import sweep as sweep_ops
from shincad.kernel.errors import KernelError
from shincad.sketch.features import (
    _SKETCH_FEATURE_TYPE,
    _apply_schema,
    _boss_or_cut,
    _combine_piece,
    _profile_faces,
    _upstream_sketch_model,
)
from shincad.sketch.profiles import sketch_to_wire

__all__ = ["register_sweep_features"]

SWEEP = "sweep"
LOFT = "loft"

_MODE = {
    "type": "string",
    "enum": ["add", "cut"],
    "default": "add",
    "description": "add：長出材料並與既有實體聯集；cut：從既有實體切除（需要先有實體）",
}
_SKETCH_ID = {"type": "string"}

_SWEEP_SCHEMA = {
    "type": "object",
    "properties": {
        "profile": {
            **_SKETCH_ID,
            "description": "輪廓草圖特徵 id（封閉輪廓，必須排在本特徵之前）；路徑的一個端點必須落在輪廓所在的平面上",
        },
        "path": {
            **_SKETCH_ID,
            "description": (
                "路徑草圖特徵 id：草圖中所有非建構的線與弧必須連成一條不分岔的連續曲線（可開放可封閉），"
                "可以與輪廓在不同平面（例如 L 形路徑畫在前視基準面）"
            ),
        },
        "mode": _MODE,
        "orientation": {
            "type": "string",
            "enum": list(sweep_ops.ORIENTATIONS),
            "default": "follow_path",
            "description": "follow_path＝輪廓隨路徑轉向（預設）；keep_normal＝輪廓保持與起點平行（法線不變）",
        },
        "transition": {
            "type": "string",
            "enum": list(sweep_ops.TRANSITIONS),
            "default": "right",
            "description": "路徑有尖角（不相切）時的轉角：right＝尖角接合（預設）；round＝圓角",
        },
    },
    "required": ["profile", "path"],
    "additionalProperties": False,
}

_LOFT_SCHEMA = {
    "type": "object",
    "properties": {
        "profiles": {
            "type": "array",
            "items": _SKETCH_ID,
            "minItems": 2,
            "description": (
                "輪廓草圖特徵 id 清單，依序通過（至少兩個，各自在不同平面；每個草圖只能有一個沒有孔的封閉輪廓）。"
                "順序決定連接方式"
            ),
        },
        "mode": _MODE,
        "ruled": {
            "type": "boolean",
            "default": False,
            "description": "true＝相鄰輪廓之間用直紋（直線）連接；false＝平滑曲面",
        },
        "start_tangency": {
            "type": "string",
            "enum": ["none"],
            "default": "none",
            "description": "起始輪廓的相切條件；目前只支援 none",
        },
        "end_tangency": {
            "type": "string",
            "enum": ["none"],
            "default": "none",
            "description": "結束輪廓的相切條件；目前只支援 none",
        },
    },
    "required": ["profiles"],
    "additionalProperties": False,
}


def _sketch_record(ctx: BuildContext, key: str, sketch_id: object):  # type: ignore[no-untyped-def]
    if not isinstance(sketch_id, str):
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數 {key!r} 必須是草圖特徵 id，目前為 {sketch_id!r}")
    record = ctx.upstream_feature(sketch_id)
    if record.type != _SKETCH_FEATURE_TYPE:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的參數 {key!r}（值 {sketch_id!r}）指向特徵 {record.name!r}"
            f"（型別 {record.type}），不是草圖特徵"
        )
    return record


def _build_sweep(ctx: BuildContext) -> cadquery.Shape:
    ctx = _apply_schema(ctx, _SWEEP_SCHEMA)
    params = ctx.feature.params
    name = ctx.feature.name
    mode = ctx.choice("mode", ("add", "cut"), "add")
    profile_record = _sketch_record(ctx, "profile", params["profile"])
    path_record = _sketch_record(ctx, "path", params["path"])
    if profile_record.id == path_record.id:
        raise FeatureError(f"特徵 {name!r}：輪廓與路徑不能是同一個草圖")
    faces = _profile_faces(ctx, profile_record)
    try:
        path_sketch = _upstream_sketch_model(ctx, path_record)
        path = sketch_to_wire(path_sketch)
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"特徵 {name!r} 的路徑草圖 {path_record.name!r} 無法使用：{exc}") from None
    profile_plane = _upstream_sketch_model(ctx, profile_record).plane
    try:
        path = sweep_ops.orient_path(path, profile_plane.origin, profile_plane.normal)
        piece = sweep_ops.sweep_faces(faces, path, params["transition"], params["orientation"])
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None
    return _combine_piece(ctx, mode, piece)


def _build_loft(ctx: BuildContext) -> cadquery.Shape:
    ctx = _apply_schema(ctx, _LOFT_SCHEMA)
    params = ctx.feature.params
    name = ctx.feature.name
    mode = ctx.choice("mode", ("add", "cut"), "add")
    ids = params["profiles"]
    if len(set(ids)) != len(ids):
        raise FeatureError(f"特徵 {name!r}：同一個草圖不能在 profiles 中出現兩次")
    faces: list[cadquery.Face] = []
    for position, sketch_id in enumerate(ids, start=1):
        record = _sketch_record(ctx, "profiles", sketch_id)
        found = _profile_faces(ctx, record)
        if len(found) != 1:
            raise FeatureError(
                f"特徵 {name!r}：第 {position} 個輪廓草圖 {record.name!r} 有 {len(found)} 個封閉輪廓，"
                "疊層拉伸每個草圖需要剛好一個"
            )
        faces.append(found[0])
    try:
        piece = sweep_ops.loft_faces(faces, bool(params["ruled"]))
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None
    return _combine_piece(ctx, mode, piece)


_TYPES = (
    FeatureType(
        name=SWEEP,
        label="掃出",
        schema=_SWEEP_SCHEMA,
        build=_build_sweep,
        description=(
            "掃出：把 profile 草圖的封閉輪廓沿 path 草圖的路徑掃出實體（mode=add 掃出填料、mode=cut 掃出除料）。"
            "路徑的一個端點要在輪廓所在的平面上；路徑可以在另一個平面（例如 L 形路徑）。"
            "orientation 預設輪廓隨路徑轉向；路徑轉彎半徑太小或與輪廓相交時會回報自我相交的錯誤。"
        ),
        label_for=_boss_or_cut("掃出填料", "掃出除料"),
    ),
    FeatureType(
        name=LOFT,
        label="疊層拉伸",
        schema=_LOFT_SCHEMA,
        build=_build_loft,
        description=(
            "疊層拉伸（放樣）：依序通過 profiles 的兩個以上輪廓草圖（不同平面、各一個封閉輪廓），"
            "mode=add 填料、mode=cut 除料。ruled=true 用直線連接。不支援引導曲線，相切條件只有 none。"
        ),
        label_for=_boss_or_cut("疊層拉伸填料", "疊層拉伸除料"),
    ),
)


def register_sweep_features() -> None:
    """Register the sweep and loft feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)
