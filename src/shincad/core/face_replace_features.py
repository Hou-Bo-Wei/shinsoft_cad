"""``replace_face`` (取代面): direct editing that moves faces onto a plane or another face (Wave AE)."""

from __future__ import annotations

import cadquery

from shincad.core.body_features import _run
from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import PLANE_REF_TEXT, resolve_plane_ref
from shincad.core.solid_features import FACE_LIST_TEXT, _need_solid, _ref_array, _resolve_refs
from shincad.kernel import direct_edit
from shincad.kernel import references as refs
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import get_face

__all__ = ["REPLACE_FACE", "register_face_replace_features"]

REPLACE_FACE = "replace_face"

_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": _ref_array("要被取代的面（同一個本體上的面）。" + FACE_LIST_TEXT),
        "tool": {
            "type": "object",
            "description": (
                "取代用的曲面：模型上另一個面 {\"kind\": \"face\", \"selector\": …}（非平面的面就以它的曲面為準，要涵蓋目標面的範圍；"
                "平面則視為無限大的平面），或基準面。" + PLANE_REF_TEXT
            ),
        },
    },
    "required": ["faces", "tool"],
    "additionalProperties": False,
}


def _tool_face(ctx: BuildContext, shape: cadquery.Shape) -> cadquery.Face:
    ref = ctx.feature.params["tool"]
    if isinstance(ref, dict) and ref.get("kind") == "face":
        try:
            face = get_face(shape, refs.resolve_face_reference(shape, ref.get("selector")))
        except StaleReferenceError as exc:
            raise FeatureError(f"特徵 {ctx.feature.name!r}：參數 'tool' 失效：{exc}") from None
        if face.geomType() != "PLANE":
            return face
    frame = resolve_plane_ref(ctx, ref, "參數 'tool'")
    box = shape.BoundingBox()
    size = 10.0 * max(box.xlen, box.ylen, box.zlen, 1.0) + 1000.0
    return cadquery.Face.makePlane(size, size, cadquery.Vector(*frame.origin), cadquery.Vector(*frame.normal))


def _build_replace_face(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SCHEMA)
    shape = _need_solid(ctx)
    faces = _resolve_refs(ctx, "faces", "face")
    tool = _tool_face(ctx, shape)
    return _run(ctx, lambda: direct_edit.replace_faces(shape, faces, tool), "取代面")


_TYPES = (
    FeatureType(
        name=REPLACE_FACE,
        label="取代面",
        schema=_SCHEMA,
        build=_build_replace_face,
        description=(
            "直接編輯：取代面。把 faces 的面移到 tool 的曲面上：目標面與刀具面之間（沿目標面法向、在目標面輪廓內）的材料會補上或切掉，"
            "輪廓的側面沿法向延伸或縮短。刀具是模型上另一個本體的面（平面視為無限大平面）或基準面。"
        ),
    ),
)


def register_face_replace_features() -> None:
    """Register the replace-face feature type; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_face_replace_features()
