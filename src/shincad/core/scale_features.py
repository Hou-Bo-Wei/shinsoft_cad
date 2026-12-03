"""Feature types ``scale`` (比例縮放) and ``flex`` (彎曲): whole-body deformations of the solid built so far."""

from __future__ import annotations

import cadquery
import numpy as np

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.solid_features import _fail, _need_solid
from shincad.kernel import deform
from shincad.kernel.errors import KernelError

__all__ = ["FLEX", "SCALE", "register_scale_features"]

SCALE = "scale"
FLEX = "flex"

_NUMBER = "數值或參數運算式"

_SCALE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "mode": {
            "type": "string",
            "enum": ["uniform", "per_axis"],
            "default": "uniform",
            "description": "uniform＝均勻縮放（用 factor）；per_axis＝三個軸向各自的比例（用 factor_x、factor_y、factor_z）。非均勻縮放後圓柱面等會變成自由曲面",
        },
        "factor": {"type": ["number", "string"], "default": 1, "description": "均勻縮放的比例（大於 0，例如 2＝放大一倍）；" + _NUMBER},
        "factor_x": {"type": ["number", "string"], "default": 1, "description": "per_axis 時 X 方向的比例；" + _NUMBER},
        "factor_y": {"type": ["number", "string"], "default": 1, "description": "per_axis 時 Y 方向的比例；" + _NUMBER},
        "factor_z": {"type": ["number", "string"], "default": 1, "description": "per_axis 時 Z 方向的比例；" + _NUMBER},
        "center": {
            "type": "string",
            "enum": ["centroid", "origin", "point", "csys"],
            "default": "centroid",
            "description": (
                "縮放的基準：centroid＝實體的重心（預設，縮放後重心不動）；origin＝原點；point＝用 point 指定的座標；"
                "csys＝用 csys 指定的座標系統（原點為基準點，factor_x／y／z 沿該座標系的 X／Y／Z 軸，非均勻縮放時才有差別）"
            ),
        },
        "csys": {
            "type": "object",
            "description": (
                "center=csys 時的座標系統，用基準面參照表示：基準面的原點＝座標系原點、X 方向＝座標 X 軸、Z 軸＝基準面法向；"
                "例如 {\"kind\": \"datum\", \"name\": \"top\"}、{\"kind\": \"plane_feature\", \"feature\": \"<基準面特徵 id>\"}、"
                "{\"kind\": \"face\", \"selector\": <面選取器>}"
            ),
        },
        "point": {
            "type": "array",
            "items": {"type": ["number", "string"]},
            "minItems": 3,
            "maxItems": 3,
            "description": "center=point 時的基準點座標 [x, y, z]（mm）",
        },
    },
    "required": [],
    "additionalProperties": False,
}

_FLEX_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "axis": {
            "type": "string",
            "enum": list(deform.AXES),
            "default": "z",
            "description": "彎曲區域沿著哪一個座標軸（長度方向），start 與 end 是這個軸上的座標",
        },
        "bend_axis": {
            "type": "string",
            "enum": list(deform.AXES),
            "default": "x",
            "description": "往哪一個座標軸的正方向彎（必須與 axis 不同）；angle 為負時往反方向彎",
        },
        "start": {"type": ["number", "string"], "description": "彎曲區域的起點（修剪平面 1）在 axis 軸上的座標（mm）；省略＝實體在這個軸上的最小值。起點之前的部分不動"},
        "end": {"type": ["number", "string"], "description": "彎曲區域的終點（修剪平面 2）座標（mm）；省略＝實體的最大值。終點之後的部分剛性地跟著轉過去"},
        "angle": {"type": ["number", "string"], "default": 90, "description": "彎曲角度（度，不為 0，絕對值不超過 270）；" + _NUMBER},
        "neutral": {
            "type": ["number", "string"],
            "description": "長度不變的中性層在 bend_axis 軸上的座標（mm）；省略＝實體在這個軸上的中心。中性層以內的材料被壓縮、以外的被拉長",
        },
    },
    "required": [],
    "additionalProperties": False,
}


def _bounds(shape: cadquery.Shape, axis: str) -> tuple[float, float]:
    box = shape.BoundingBox()
    return {"x": (box.xmin, box.xmax), "y": (box.ymin, box.ymax), "z": (box.zmin, box.zmax)}[axis]


def _build_scale(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SCALE_SCHEMA)
    shape = _need_solid(ctx)
    params = ctx.feature.params
    mode = ctx.choice("mode", ("uniform", "per_axis"), "uniform")
    if mode == "uniform":
        f = ctx.positive("factor", 1.0)
        factors = (f, f, f)
    else:
        factors = (ctx.positive("factor_x", 1.0), ctx.positive("factor_y", 1.0), ctx.positive("factor_z", 1.0))
    where = ctx.choice("center", ("centroid", "origin", "point", "csys"), "centroid")
    axes = None
    if where == "csys":
        from shincad.core.reference_features import resolve_plane_ref

        if "csys" not in params:
            raise _fail(ctx, "center=csys 時必須用 csys 指定座標系統（基準面參照）")
        frame = resolve_plane_ref(ctx, params["csys"], "參數 csys")
        x = np.array(frame.x_dir, dtype=float)
        y = np.array(frame.y_dir, dtype=float)
        z = np.cross(x, y)
        axes = (tuple(x), tuple(y), tuple(z))
        center = tuple(float(v) for v in frame.origin)
    elif where == "origin":
        center = (0.0, 0.0, 0.0)
    elif where == "point":
        raw = params.get("point")
        if not isinstance(raw, list) or len(raw) != 3:
            raise _fail(ctx, "center=point 時必須用 point 給 [x, y, z]")
        try:
            center = tuple(ctx.table.evaluate(c) for c in raw)  # type: ignore[assignment]
        except Exception as exc:  # noqa: BLE001
            raise _fail(ctx, f"參數 'point' 無效：{exc}") from None
    else:
        c = shape.Center()
        center = (c.x, c.y, c.z)
    try:
        return deform.scale_shape(shape, factors, center, axes)  # type: ignore[arg-type]
    except KernelError as exc:
        raise _fail(ctx, f"縮放失敗：{exc}") from None


def _build_flex(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _FLEX_SCHEMA)
    shape = _need_solid(ctx)
    params = ctx.feature.params
    axis = ctx.choice("axis", deform.AXES, "z")
    bend_axis = ctx.choice("bend_axis", deform.AXES, "x")
    if axis == bend_axis:
        raise _fail(ctx, "參數 'bend_axis' 必須與 'axis' 不同")
    lo, hi = _bounds(shape, axis)
    start = ctx.num("start") if "start" in params else lo
    end = ctx.num("end") if "end" in params else hi
    angle = ctx.num("angle", 90.0)
    if "neutral" in params:
        neutral = ctx.num("neutral")
    else:
        n_lo, n_hi = _bounds(shape, bend_axis)
        neutral = 0.5 * (n_lo + n_hi)
    try:
        return deform.bend_shape(shape, axis, bend_axis, start, end, angle, neutral)
    except KernelError as exc:
        raise _fail(ctx, f"彎曲失敗：{exc}") from None


_SCALE_TYPE = FeatureType(
    name=SCALE,
    label="比例縮放",
    schema=_SCALE_SCHEMA,
    build=_build_scale,
    description=(
        "比例縮放：把目前所有實體放大或縮小。mode=uniform 用 factor 均勻縮放；mode=per_axis 用 factor_x／y／z 三軸各自縮放"
        "（非均勻會把圓柱面等變成自由曲面）。center 決定基準點：centroid 重心（預設）、origin 原點、point 指定座標、csys 用座標系統（csys 參數，基準面參照）當基準，三軸比例沿該座標系的軸向。"
        "只改實體，不改前面的草圖與特徵。需要先有實體。"
    ),
)

_FLEX_TYPE = FeatureType(
    name=FLEX,
    label="彎曲",
    schema=_FLEX_SCHEMA,
    build=_build_flex,
    description=(
        "彎曲：把實體在兩個修剪平面之間彎成圓弧。axis 是長度方向的座標軸，start／end 是彎曲區域兩端的座標（起點之前不動、終點之後剛性跟著轉），"
        "bend_axis 是往哪個軸的正方向彎，angle 是彎曲角度（度），neutral 是長度不變的中性層位置（預設實體中心）。"
        "結果的面會變成自由曲面；彎曲半徑（區域長度／角度）小於零件厚度時會失敗。需要先有實體。"
    ),
)


def register_scale_features() -> None:
    """Register ``scale`` and ``flex``; idempotent."""
    register_feature_type(_SCALE_TYPE, replace=True)
    register_feature_type(_FLEX_TYPE, replace=True)


register_scale_features()
