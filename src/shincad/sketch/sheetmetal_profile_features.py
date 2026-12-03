"""``edge_flange_profile`` (邊線凸緣的自訂輪廓): an edge flange whose outline is a closed sketch profile (Wave AJ)."""

from __future__ import annotations

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.sheetmetal_features import RELIEF_TYPES, sheet_settings
from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.sheetmetal import FLANGE_POSITIONS
from shincad.kernel.sheetmetal_profile import face_polygon, profile_flange
from shincad.sketch.features import _apply_schema, _profile_faces, _upstream_sketch

__all__ = ["EDGE_FLANGE_PROFILE", "register_sheetmetal_profile_features"]

EDGE_FLANGE_PROFILE = "edge_flange_profile"

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"

_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edge": {
            "type": "object",
            "description": (
                "要加凸緣的鈑金邊：鈑金端面（板厚那一側的窄面）的長直線邊，邊參照 {\"kind\": \"edge\", \"selector\": <邊選取器>}"
            ),
        },
        "sketch": {
            "type": "string",
            "description": (
                "凸緣輪廓草圖的特徵 id（必須排在本特徵之前）：一個封閉輪廓，畫在凸緣所在的平面上（鈑金邊與折起方向所在的面），"
                "座標就是凸緣在 3D 空間的實際位置。輪廓最靠近鈑金的底邊決定彎折的寬度；彎折之後平的部分裁成輪廓的形狀"
            ),
        },
        "angle": {
            **_NUMBER,
            "default": 90,
            "description": "凸緣角度（度，大於 0 且不超過 179；90＝垂直折起）；" + _NUMBER_TEXT,
        },
        "flip": {"type": "boolean", "default": False, "description": "反向：預設往所選邊所在的那一面折起，true＝往另一面折"},
        "position": {
            "type": "string",
            "enum": list(FLANGE_POSITIONS),
            "default": "material_inside",
            "description": (
                "凸緣位置：material_inside＝材料在內（外側虛擬交點落在鈑金端面上，預設）；"
                "material_outside＝材料在外（凸緣的內側面對齊鈑金端面，整個凸緣長在鈑金外面）；"
                "bend_outside＝彎折在外（彎折從鈑金端面開始）。輪廓高度一律從外側虛擬交點量起"
            ),
        },
        "bend_radius": {**_NUMBER, "description": "選填：彎折內側半徑（mm）；省略＝使用鈑金特徵的彎折半徑"},
        "relief_type": {
            "type": "string",
            "enum": list(RELIEF_TYPES),
            "description": "選填：彎折兩端的釋放槽類型；省略＝使用鈑金特徵的設定",
        },
    },
    "required": ["edge", "sketch"],
    "additionalProperties": False,
}


def _build(ctx: BuildContext) -> object:
    ctx = _apply_schema(ctx, _SCHEMA)
    name = ctx.feature.name
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise FeatureError(f"特徵 {name!r}：需要先有鈑金實體（請先建立基材凸緣）")
    settings = sheet_settings(ctx)
    params = ctx.feature.params
    ref = params["edge"]
    if not isinstance(ref, dict) or ref.get("kind") != "edge":
        raise FeatureError(f"特徵 {name!r} 的參數 'edge' 必須是 edge 參照，目前為 {ref!r}")
    try:
        index = refs.resolve_edge_reference(shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise FeatureError(f"特徵 {name!r} 的邊參照失效：{exc}") from None
    record = _upstream_sketch(ctx)
    faces = _profile_faces(ctx, record)
    radius = ctx.num("bend_radius") if "bend_radius" in params else settings.bend_radius
    relief = ctx.choice("relief_type", RELIEF_TYPES, settings.relief_type) if "relief_type" in params else settings.relief_type
    try:
        polygon = face_polygon(max(faces, key=lambda f: f.Area()))
        return profile_flange(
            shape, index, polygon,
            thickness=settings.thickness, bend_radius=radius, angle=ctx.num("angle"), flip=bool(params.get("flip", False)),
            relief_type=relief, relief_width=settings.thickness * settings.relief_ratio,
            position=ctx.choice("position", FLANGE_POSITIONS, "material_inside"),
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


_TYPE = FeatureType(
    name=EDGE_FLANGE_PROFILE,
    label="自訂輪廓凸緣",
    schema=_SCHEMA,
    build=_build,
    description=(
        "自訂輪廓的邊線凸緣：在鈑金端面的長直線邊加凸緣，凸緣的外形由一個封閉的輪廓草圖決定（例如梯形、缺口、凸耳）。"
        "草圖畫在凸緣所在的平面（座標＝實際位置）；輪廓最靠近鈑金的底邊決定彎折寬度，彎折之後平的部分裁成輪廓。"
        "角度 angle 預設 90；position 可選 material_inside 材料在內（預設）、material_outside 材料在外、bend_outside 彎折在外。板厚與彎折半徑取自鈑金特徵。"
    ),
)


def register_sheetmetal_profile_features() -> None:
    """Register ``edge_flange_profile``; idempotent."""
    register_feature_type(_TYPE, replace=True)


register_sheetmetal_profile_features()
