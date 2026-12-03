"""Feature types ``sweep`` (掃出填料／除料) and ``loft`` (疊層拉伸填料／除料).

Both take profiles from earlier ``sketch`` features. A sweep also takes a path sketch
(an open or closed chain of lines and arcs, possibly on another plane than the profile);
a loft goes through two or more profile sketches in the order given.

A sweep can follow up to two guide curves (sketches whose chain scales the profile), keep
the profile's orientation or twist it by an angle, and be thin (a wall along a closed profile,
or a strip along an open one). A loft can follow up to two guide curves and start / end with a
constraint: perpendicular to the profile, along a direction vector, or tangent to faces of the
solid built so far.
"""

from __future__ import annotations

import cadquery

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.solid_features import FACE_LIST_TEXT, _ref_array, _resolve_refs
from shincad.kernel import loft as loft_ops
from shincad.kernel import sweep as sweep_ops
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import get_face
from shincad.sketch.features import (
    _BODY_PROPERTIES,
    _SKETCH_FEATURE_TYPE,
    _THIN_PROPERTIES,
    _apply_schema,
    _boss_or_cut,
    _combine_piece,
    _profile_faces,
    _thin_profile_faces,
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
_ORIENTATIONS = ("follow_path", "keep_normal", "twist")
_END_CONSTRAINTS = ("none", "normal", "direction", "face")
_VEC3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}

_GUIDES = {
    "type": "array",
    "items": _SKETCH_ID,
    "maxItems": 2,
    "description": (
        "選填：引導曲線草圖 id 清單（最多 2 個，必須排在本特徵之前）。每個草圖的線／弧要連成一條不分岔的曲線，"
        "並從輪廓的輪廓線出發、沿路徑方向延伸；輪廓會跟著引導曲線縮放（一條：等比例縮放並隨之轉動；兩條：分別決定兩個方向的縮放）。"
        "使用引導曲線時路徑必須平滑（沒有尖角）"
    ),
}

_SWEEP_SCHEMA = {
    "type": "object",
    "properties": {
        "profile": {
            **_SKETCH_ID,
            "description": (
                "輪廓草圖特徵 id（必須排在本特徵之前；一般是封閉輪廓，thin=true 時也可以是開放的線／弧串）；"
                "路徑的一個端點必須落在輪廓所在的平面上"
            ),
        },
        "path": {
            **_SKETCH_ID,
            "description": (
                "路徑草圖特徵 id：草圖中所有非建構的線與弧必須連成一條不分岔的連續曲線（可開放可封閉），"
                "可以與輪廓在不同平面（例如 L 形路徑畫在前視基準面）；也可以是 3D 草圖特徵（sketch3d）的 id，沿空間中的曲線掃出"
            ),
        },
        "mode": _MODE,
        "orientation": {
            "type": "string",
            "enum": list(_ORIENTATIONS),
            "default": "follow_path",
            "description": (
                "輪廓方向：follow_path＝沿路徑（輪廓隨路徑轉向，預設）；keep_normal＝保持法線不變（輪廓保持與起點平行）；"
                "twist＝指定扭轉角（沿路徑，並在整段路徑上均勻扭轉 twist_angle 度，路徑須平滑）"
            ),
        },
        "twist_angle": {
            "type": ["number", "string"],
            "default": 0,
            "description": "orientation=twist 時，輪廓沿整條路徑扭轉的總角度（度，可為負；繞路徑切線，右手定則）；數值或參數運算式",
        },
        "guides": _GUIDES,
        "transition": {
            "type": "string",
            "enum": list(sweep_ops.TRANSITIONS),
            "default": "right",
            "description": "路徑有尖角（不相切）時的轉角：right＝尖角接合（預設）；round＝圓角；有引導曲線或扭轉時不適用",
        },
        **_THIN_PROPERTIES,
        **_BODY_PROPERTIES,  # Wave AE: 合併結果 / 特徵範圍
    },
    "required": ["profile", "path"],
    "additionalProperties": False,
}


def _end_properties(which: str, label: str) -> dict:
    return {
        f"{which}_tangency": {
            "type": "string",
            "enum": list(_END_CONSTRAINTS),
            "default": "none",
            "description": (
                f"{label}輪廓的相切條件：none＝無；normal＝垂直於輪廓（曲面垂直離開／到達輪廓所在平面）；"
                f"direction＝沿 {which}_direction 向量；face＝與 {which}_faces 的面相切（曲面接著這些面往外延續）"
            ),
        },
        f"{which}_direction": {
            **_VEC3,
            "description": f"{which}_tangency=direction 的方向向量 [x, y, z]：曲面在{label}輪廓處的行進方向（不必是單位向量）",
        },
        f"{which}_faces": _ref_array(
            f"{which}_tangency=face 時要相切的面（模型上與{label}輪廓相接的面）。" + FACE_LIST_TEXT, min_items=0
        ),
        f"{which}_length": {
            "type": ["number", "string"],
            "default": 1,
            "description": f"{label}相切長度係數（預設 1，越大曲面越晚才轉向下一個輪廓，上限 2.5）；數值或參數運算式",
        },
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
            "description": "true＝相鄰輪廓之間用直紋（直線）連接；false＝平滑曲面（直紋不能搭配引導曲線與相切條件）",
        },
        "guides": {
            **_GUIDES,
            "description": (
                "選填：引導曲線草圖 id 清單（最多 2 個）。每條引導曲線必須貫穿每個輪廓的輪廓線（接觸每個輪廓），"
                "且所有輪廓要有相同數量的邊（線／弧）；曲線決定輪廓之間斷面的位置（一條：平移斷面；兩條：平移、縮放並轉動斷面）"
            ),
        },
        **_end_properties("start", "起始"),
        **_end_properties("end", "結束"),
        **_BODY_PROPERTIES,  # Wave AE: 合併結果 / 特徵範圍
    },
    "required": ["profiles"],
    "additionalProperties": False,
}


def _sketch_record(ctx: BuildContext, key: str, sketch_id: object):  # type: ignore[no-untyped-def]
    if not isinstance(sketch_id, str):
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數 {key!r} 必須是草圖特徵 id，目前為 {sketch_id!r}")
    record = ctx.upstream_feature(sketch_id)
    if record.type == "sketch3d" and key == "path":  # Wave AC: a 3D sketch is a sweep path too
        return record
    if record.type != _SKETCH_FEATURE_TYPE:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的參數 {key!r}（值 {sketch_id!r}）指向特徵 {record.name!r}"
            f"（型別 {record.type}），不是草圖特徵"
        )
    return record


def _guide_wires(ctx: BuildContext, exclude: set[str]) -> list[cadquery.Wire]:
    """The chains of the guide sketches named in ``guides``."""
    ids = ctx.feature.params.get("guides") or []
    wires = []
    seen: set[str] = set()
    for sketch_id in ids:
        record = _sketch_record(ctx, "guides", sketch_id)
        if record.id in exclude or record.id in seen:
            raise FeatureError(
                f"特徵 {ctx.feature.name!r}：引導曲線草圖 {record.name!r} 不能與輪廓、路徑或其他引導曲線重複"
            )
        seen.add(record.id)
        try:
            wires.append(sketch_to_wire(_upstream_sketch_model(ctx, record)))
        except FeatureError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise FeatureError(f"特徵 {ctx.feature.name!r} 的引導曲線草圖 {record.name!r} 無法使用：{exc}") from None
    return wires


def _build_sweep(ctx: BuildContext) -> cadquery.Shape:
    ctx = _apply_schema(ctx, _SWEEP_SCHEMA)
    params = ctx.feature.params
    name = ctx.feature.name
    mode = ctx.choice("mode", ("add", "cut"), "add")
    orientation = ctx.choice("orientation", _ORIENTATIONS, "follow_path")
    profile_record = _sketch_record(ctx, "profile", params["profile"])
    path_record = _sketch_record(ctx, "path", params["path"])
    if profile_record.id == path_record.id:
        raise FeatureError(f"特徵 {name!r}：輪廓與路徑不能是同一個草圖")
    twist = ctx.num("twist_angle", 0.0) if orientation == "twist" else 0.0
    guides = _guide_wires(ctx, {profile_record.id, path_record.id})
    faces = _thin_profile_faces(ctx, profile_record)
    try:
        if path_record.type == "sketch3d":
            from shincad.sketch3d.model import Sketch3D
            from shincad.sketch3d.wire import sketch3d_to_wire

            path = sketch3d_to_wire(Sketch3D.from_dict(path_record.params["sketch"]))
        else:
            path = sketch_to_wire(_upstream_sketch_model(ctx, path_record))
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"特徵 {name!r} 的路徑草圖 {path_record.name!r} 無法使用：{exc}") from None
    profile_plane = _upstream_sketch_model(ctx, profile_record).plane
    try:
        path = sweep_ops.orient_path(path, profile_plane.origin, profile_plane.normal)
        if guides or twist != 0.0:
            piece = sweep_ops.sweep_sections(
                faces, path, guides=guides, twist=twist, keep_normal=orientation == "keep_normal"
            )
        else:
            kernel_orientation = "keep_normal" if orientation == "keep_normal" else "follow_path"
            piece = sweep_ops.sweep_faces(faces, path, params["transition"], kernel_orientation)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None
    return _combine_piece(ctx, mode, piece)


def _end_constraint(ctx: BuildContext, which: str) -> loft_ops.EndConstraint:
    params = ctx.feature.params
    kind = ctx.choice(f"{which}_tangency", _END_CONSTRAINTS, "none")
    constraint = loft_ops.EndConstraint(kind=kind, length=ctx.num(f"{which}_length", 1.0))
    if not 0.0 < constraint.length <= 2.5:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的 {which}_length 必須大於 0 且不超過 2.5，目前為 {constraint.length:g}"
        )
    if kind == "direction":
        vector = params.get(f"{which}_direction")
        if vector is None:
            raise FeatureError(f"特徵 {ctx.feature.name!r}：{which}_tangency 為 direction 時必須提供 {which}_direction")
        constraint.direction = (float(vector[0]), float(vector[1]), float(vector[2]))
    elif kind == "face":
        if ctx.shape is None or not ctx.shape.Solids():
            raise FeatureError(f"特徵 {ctx.feature.name!r}：與面相切需要先有實體")
        indices = _resolve_refs(ctx, f"{which}_faces", "face")
        if not indices:
            raise FeatureError(
                f"特徵 {ctx.feature.name!r}：{which}_tangency 為 face 時必須在 {which}_faces 選取相鄰的面"
            )
        constraint.faces = [get_face(ctx.shape, i) for i in indices]
    return constraint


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
    guides = _guide_wires(ctx, set(ids))
    start, end = _end_constraint(ctx, "start"), _end_constraint(ctx, "end")
    constrained = bool(guides) or start.kind != "none" or end.kind != "none"
    if constrained and params["ruled"]:
        raise FeatureError(f"特徵 {name!r}：直紋疊層拉伸不能搭配引導曲線或相切條件")
    try:
        if constrained:
            piece = loft_ops.loft_sections(faces, guides=guides, start=start, end=end)
        else:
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
            "掃出：把 profile 草圖的輪廓沿 path 草圖的路徑掃出實體（mode=add 掃出填料、mode=cut 掃出除料）。"
            "路徑的一個端點要在輪廓所在的平面上；路徑可以在另一個平面（例如 L 形路徑）。"
            "orientation：follow_path 沿路徑轉向（預設）、keep_normal 輪廓保持與起點平行、twist 沿路徑均勻扭轉 twist_angle 度。"
            "guides 可給 1～2 個引導曲線草圖讓輪廓跟著縮放（路徑須平滑）；thin=true 做薄件（封閉輪廓長出牆，開放輪廓長出薄板）。"
            "路徑轉彎半徑太小或與輪廓相交時會回報自我相交的錯誤。"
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
            "mode=add 填料、mode=cut 除料。ruled=true 用直線連接。guides 給 1～2 個引導曲線草圖（須貫穿每個輪廓，輪廓邊數要相同）；"
            "start_tangency／end_tangency 設起訖輪廓的相切條件：none、normal（垂直於輪廓）、direction（沿 *_direction 向量）、"
            "face（與模型上 *_faces 的面相切）；*_length 調相切長度。"
        ),
        label_for=_boss_or_cut("疊層拉伸填料", "疊層拉伸除料"),
    ),
)


def register_sweep_features() -> None:
    """Register the sweep and loft feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)
