"""Feature type ``split_body`` (分割): cut bodies into several bodies with a plane or a sketch profile."""

from __future__ import annotations

import cadquery

from shincad.core.body_features import BODY_LIST_TEXT, resolve_body_refs
from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import PLANE_REF_TEXT, resolve_plane_ref
from shincad.core.solid_features import _need_solid, _ref_array
from shincad.kernel import bodies as bodies_kernel
from shincad.kernel.errors import KernelError
from shincad.kernel.extrude import extrude_faces
from shincad.kernel.references import StaleReferenceError
from shincad.sketch.features import _SKETCH_FEATURE_TYPE, _profile_faces, _upstream_sketch_model

__all__ = ["SPLIT_BODY", "register_split_features"]

SPLIT_BODY = "split_body"

_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "plane": {
            "type": "object",
            "description": "分割用的平面（無限大），" + PLANE_REF_TEXT + "。與 sketch 二選一",
        },
        "sketch": {
            "type": "string",
            "description": (
                "分割用的草圖特徵 id（與 plane 二選一）：草圖的封閉輪廓沿草圖法向貫穿整個零件，"
                "輪廓裡面與外面的部分變成不同的本體"
            ),
        },
        "bodies": _ref_array("要分割的本體（省略＝所有碰到分割工具的本體）。" + BODY_LIST_TEXT, min_items=0),
    },
    "required": [],
    "additionalProperties": False,
}


def _tool(ctx: BuildContext, shape: cadquery.Shape) -> cadquery.Shape:
    params = ctx.feature.params
    has_plane, has_sketch = bool(params.get("plane")), bool(params.get("sketch"))
    if has_plane == has_sketch:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：請二選一，指定分割用的 plane 或 sketch")
    box = shape.BoundingBox()
    reach = 3.0 * box.DiagonalLength + 10.0
    if has_plane:
        try:
            frame = resolve_plane_ref(ctx, params["plane"], "參數 plane")
        except StaleReferenceError as exc:
            raise FeatureError(f"特徵 {ctx.feature.name!r}：分割平面失效：{exc}") from None
        return cadquery.Face.makePlane(
            reach, reach, basePnt=cadquery.Vector(*frame.origin), dir=cadquery.Vector(*frame.normal)
        )
    record = ctx.upstream_feature(params["sketch"])
    if record.type != _SKETCH_FEATURE_TYPE:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：參數 'sketch' 指向的不是草圖特徵")
    faces = _profile_faces(ctx, record)
    normal = _upstream_sketch_model(ctx, record).plane.normal
    try:
        return extrude_faces(faces, normal, end="through_all_both", target=shape, through_clearance=1.0)
    except (KernelError, ValueError) as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：無法由草圖建立分割工具：{exc}") from None


def _build_split(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SCHEMA)
    shape = _need_solid(ctx)
    indices = resolve_body_refs(ctx, "bodies", required=False) or list(range(len(shape.Solids())))
    tool = _tool(ctx, shape)
    try:
        return bodies_kernel.split_bodies(shape, indices, tool)
    except KernelError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：分割失敗：{exc}") from None


_TYPE = FeatureType(
    name=SPLIT_BODY,
    label="分割",
    schema=_SCHEMA,
    build=_build_split,
    description=(
        "分割本體：用平面 plane（基準面、模型上的平面）或草圖 sketch 的封閉輪廓（貫穿）把 bodies 裡的本體切成多個本體，"
        "材料不會減少。bodies 省略時分割所有被工具穿過的本體。"
    ),
)


def register_split_features() -> None:
    """Register ``split_body``; idempotent."""
    register_feature_type(_TYPE, replace=True)


register_split_features()
