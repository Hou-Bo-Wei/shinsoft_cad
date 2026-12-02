"""Feature type ``dome`` (圓頂): a convex or concave dome on a planar face of the solid."""

from __future__ import annotations

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.solid_features import _fail, _need_solid
from shincad.kernel import extra_ops
from shincad.kernel import references as refs
from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import get_face
from shincad.kernel.volume import measure_volume

__all__ = ["DOME", "register_extra_features"]

DOME = "dome"

_DOME_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "face": {
            "type": "object",
            "description": (
                "要做圓頂的平面：{\"kind\": \"face\", \"selector\": <面選取器>}（本特徵之前的實體上的平面，例如頂面 "
                "{\"filters\": [{\"type\": \"plane\"}, {\"side\": \"top\"}]}）"
            ),
        },
        "height": {"type": ["number", "string"], "description": "圓頂高度（mm），正數；從面到頂點的距離；數值或參數運算式"},
        "elliptical": {
            "type": "boolean",
            "default": False,
            "description": (
                "true＝橢圓圓頂（半個橢球，邊緣與面垂直）；false＝一般圓頂（球冠，圓面上的圓頂高度由 height 決定）。"
                "圓形或橢圓形的面上圓頂正好蓋住整個面；其他形狀的面，圓頂以包住面外接矩形的橢圓為底，再被面的輪廓截斷"
            ),
        },
        "reverse": {
            "type": "boolean",
            "default": False,
            "description": "true＝凹陷的圓頂（往實體內部切除），false＝凸出的圓頂（往面外側加料）",
        },
    },
    "required": ["face", "height"],
    "additionalProperties": False,
}


def _build_dome(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _DOME_SCHEMA)
    shape = _need_solid(ctx)
    height = ctx.positive("height")
    params = ctx.feature.params
    ref = params["face"]
    if not isinstance(ref, dict) or ref.get("kind") != "face":
        raise _fail(ctx, f"參數 'face' 必須是 face 參照，目前為 {ref!r}")
    try:
        index = refs.resolve_face_reference(shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise _fail(ctx, f"參數 'face' 失效：{exc}") from None
    face = get_face(shape, index)
    reverse = bool(params.get("reverse", False))
    try:
        tool = extra_ops.dome_tool(face, height, bool(params.get("elliptical", False)), reverse)
        result = cut(shape, tool, keep_small_solids=True) if reverse else fuse(shape, tool, keep_small_solids=True)
    except KernelError as exc:
        raise _fail(ctx, f"建立圓頂失敗：{exc}") from None
    before, after = measure_volume(shape).value, measure_volume(result).value
    if (after >= before) if reverse else (after <= before):
        raise _fail(ctx, "圓頂沒有改變實體")
    return result


_DOME_TYPE = FeatureType(
    name=DOME,
    label="圓頂",
    schema=_DOME_SCHEMA,
    build=_build_dome,
    description=(
        "圓頂：在實體的一個平面 face 上做高度 height 的圓頂（預設凸出的球冠；elliptical=true 為半橢球；reverse=true 為凹陷）。"
        "圓形或橢圓形的面正好整面隆起；其他形狀的面以外接橢圓為底再被面的輪廓截斷。需要先有實體。"
    ),
)


def register_extra_features() -> None:
    """Register the dome feature type; idempotent."""
    register_feature_type(_DOME_TYPE, replace=True)
