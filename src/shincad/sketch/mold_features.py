"""``tooling_split`` (模具分割): core and cavity from a block around the part (Wave AJ).

The block is a closed sketch profile (on a plane perpendicular to the pull direction) pushed ``upper_height`` along
the pull direction and ``lower_height`` against it, or - without a sketch - an automatic box around the part with
``margin`` on every side. The parting surface is made from the ``parting_line`` feature and extended beyond the
block; it cuts the block (minus the part) into the *core* (the half the core is withdrawn with, on the pull side)
and the *cavity*.
"""

from __future__ import annotations

import numpy as np

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.mold_features import parting_edge_indices
from shincad.kernel import bodies as kernel_bodies
from shincad.kernel import mold
from shincad.kernel.booleans import common
from shincad.kernel.errors import KernelError
from shincad.kernel.extrude import extrude_faces
from shincad.kernel.sheetmetal import _unit
from shincad.sketch.features import _apply_schema, _profile_faces, _upstream_sketch, _upstream_sketch_model

__all__ = ["TOOLING_SPLIT", "register_mold_sketch_features"]

TOOLING_SPLIT = "tooling_split"

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"

_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "parting_line": {"type": "string", "description": "分模線特徵 id（必須排在本特徵之前），決定分模面與拔模方向"},
        "sketch": {
            "type": "string",
            "description": (
                "選填：模塊的輪廓草圖特徵 id（封閉輪廓，畫在垂直於拔模方向的平面上，要把零件整個圍住）；"
                "省略＝自動在零件外圍留 margin 的方塊"
            ),
        },
        "upper_height": {
            **_NUMBER,
            "default": 20,
            "description": "有草圖時：模塊從草圖平面往拔模方向的高度（mm）；" + _NUMBER_TEXT,
        },
        "lower_height": {
            **_NUMBER,
            "default": 20,
            "description": "有草圖時：模塊從草圖平面往拔模反方向的高度（mm）；" + _NUMBER_TEXT,
        },
        "margin": {
            **_NUMBER,
            "default": 10,
            "description": "沒有草圖時：自動模塊在零件四周各留多少（mm，正數）；" + _NUMBER_TEXT,
        },
        "separation": {
            **_NUMBER,
            "default": 0,
            "description": "開模顯示：型心（拔模方向那一半）往拔模方向、母模往反方向各移開的距離（mm，0＝不移開）；" + _NUMBER_TEXT,
        },
        "keep_part": {"type": "boolean", "default": True, "description": "true＝保留原本的零件實體（和型心、母模並存）；false＝只剩型心與母模"},
    },
    "required": ["parting_line"],
    "additionalProperties": False,
}


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def _build(ctx: BuildContext) -> object:
    ctx = _apply_schema(ctx, _SCHEMA)
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise _fail(ctx, "需要先有零件實體")
    params = ctx.feature.params
    indices, pull = parting_edge_indices(ctx, params["parting_line"], shape)
    block = None
    margin = ctx.positive("margin")
    if params.get("sketch"):
        record = _upstream_sketch(ctx)
        sketch = _upstream_sketch_model(ctx, record)
        faces = _profile_faces(ctx, record)
        normal = sketch.plane.normal
        if abs(sum(a * b for a, b in zip(normal, pull)) / (sum(x * x for x in normal) ** 0.5 * sum(x * x for x in pull) ** 0.5)) < 0.99:
            raise _fail(ctx, "模塊草圖的平面必須垂直於拔模方向")
        sign = 1.0 if sum(a * b for a, b in zip(normal, pull)) > 0 else -1.0
        try:
            block = extrude_faces(
                faces, normal, end="two_sided",
                depth=ctx.positive("upper_height") if sign > 0 else ctx.positive("lower_height"),
                depth2=ctx.positive("lower_height") if sign > 0 else ctx.positive("upper_height"),
            )
        except (KernelError, ValueError) as exc:
            raise _fail(ctx, f"模塊建構失敗：{exc}") from None
    try:
        pull_v = _unit(np.array(pull, dtype=float))
        if block is None:
            block, _levels = mold.oriented_box(shape, pull_v, margin)
        diag = float(block.BoundingBox().DiagonalLength)
        overlap = float(common(block, shape).Volume())
        if overlap < float(shape.Volume()) * (1.0 - 1e-6):
            raise KernelError("模塊沒有把零件整個圍住（加大模塊或 margin）")
        parting = mold.parting_surface(shape, indices, pull, diag + 1.0)
        try:  # a through hole along the pull would join core and cavity: close it like the 關閉曲面 feature does
            parting = [*parting, *mold.shut_off_surfaces(shape, pull)]
        except KernelError:
            pass  # no through hole to close
        result = mold.tooling_split(shape, parting, pull, block=block, separation=ctx.num("separation"))
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    solids = list(kernel_bodies.solids_of(shape)) if bool(params.get("keep_part", True)) else []
    solids.extend([result.cavity, result.core])
    return kernel_bodies.make_body_shape(solids)


_TYPE = FeatureType(
    name=TOOLING_SPLIT,
    label="模具分割",
    schema=_SCHEMA,
    build=_build,
    description=(
        "模具分割（模具）：在零件外圍做一個模塊（用草圖輪廓＋上下高度，或自動 margin），從分模線特徵 parting_line 做出"
        "分模面把模塊（扣掉零件）切成「型心」（拔模方向那一半，型心沿拔模方向退出）與「母模」兩個實體；型心＋母模的體積 = 模塊 − 零件。"
        "separation 把兩半沿拔模方向拉開顯示開模；keep_part 決定是否保留原零件。結果是多個實體：零件（選填）、母模、型心。"
    ),
)


def register_mold_sketch_features() -> None:
    """Register ``tooling_split``; idempotent."""
    register_feature_type(_TYPE, replace=True)


register_mold_sketch_features()
