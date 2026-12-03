"""More sheet-metal feature types (Wave AA): ``hem`` (摺邊) and ``closed_corner`` (閉合角落).

Both read the sheet thickness from the part's ``sheet_metal`` feature (see :func:`sheet_settings`) and work on
the solid built so far. ``miter_flange`` (斜接凸緣) needs a profile sketch and lives in
:mod:`shincad.sketch.sheetmetal_features`.
"""

from __future__ import annotations

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.sheetmetal_features import RELIEF_TYPES, sheet_settings
from shincad.core.solid_features import _ref_array, _resolve_refs
from shincad.kernel import references as refs
from shincad.kernel import sheetmetal_ext as sme
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

__all__ = ["CLOSED_CORNER", "HEM", "register_sheetmetal_more_features"]

HEM = "hem"
CLOSED_CORNER = "closed_corner"

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"

_HEM_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edges": _ref_array(
            "要摺邊的鈑金邊：鈑金端面（板厚那一側的窄面）的長直線邊，邊參照 {\"kind\": \"edge\", \"selector\": <邊選取器>} 的清單；"
            "多條邊要連成一條連續的鏈"
        ),
        "hem_type": {
            "type": "string",
            "enum": list(sme.HEM_TYPES),
            "default": "closed",
            "description": (
                "摺邊種類：closed＝閉合（180° 折回貼緊鈑金，只留極小間隙 0.02 mm）；open＝開放（折回後與鈑金相隔 gap）；"
                "teardrop＝淚滴形（折 angle 度、半徑 radius，再接一段直線 length）；rolled＝捲邊（折 angle 度、半徑 radius，沒有直線段）"
            ),
        },
        "length": {
            **_NUMBER,
            "default": 10,
            "description": (
                "閉合／開放摺邊：折回部分從彎折外側（原本的邊）量起的總長度（mm）；淚滴形：彎折之後的直線段長度；捲邊不使用；"
                + _NUMBER_TEXT
            ),
        },
        "gap": {
            **_NUMBER,
            "default": 2,
            "description": "開放摺邊折回後與鈑金之間的間隙（mm，也就是彎折內側直徑）；其他種類不使用；" + _NUMBER_TEXT,
        },
        "radius": {
            **_NUMBER,
            "default": 1,
            "description": "淚滴形與捲邊的彎折內側半徑（mm）；" + _NUMBER_TEXT,
        },
        "angle": {
            **_NUMBER,
            "description": "淚滴形（預設 215°，範圍 180～359）與捲邊（預設 270°，範圍 90～359）的彎折角度（度）；" + _NUMBER_TEXT,
        },
        "position": {
            "type": "string",
            "enum": ["material_inside", "bend_outside"],
            "default": "material_inside",
            "description": "material_inside＝材料在內（摺邊的外側與原本的邊齊平，鈑金往內縮）；bend_outside＝彎折在外（從原本的邊再長出去）",
        },
        "flip": {
            "type": "boolean",
            "default": False,
            "description": "反向：預設往所選邊所在的那一面折回，true＝往另一面折",
        },
        "start_offset": {**_NUMBER, "default": 0, "description": "摺邊從邊的起點內縮多少（mm，預設 0）；" + _NUMBER_TEXT},
        "end_offset": {**_NUMBER, "default": 0, "description": "摺邊從邊的終點內縮多少（mm，預設 0）；" + _NUMBER_TEXT},
        "relief_type": {
            "type": "string",
            "enum": list(RELIEF_TYPES),
            "description": "選填：部分寬度摺邊兩端的釋放槽類型；省略＝使用鈑金特徵的設定",
        },
    },
    "required": ["edges"],
    "additionalProperties": False,
}


def _build_hem(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _HEM_SCHEMA)
    name = ctx.feature.name
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise FeatureError(f"特徵 {name!r}：需要先有鈑金實體（請先建立基材凸緣）")
    settings = sheet_settings(ctx)
    indices = _resolve_refs(ctx, "edges", "edge")
    if not indices:
        raise FeatureError(f"特徵 {name!r}：請至少選取一條鈑金邊")
    params = ctx.feature.params
    kind = ctx.choice("hem_type", sme.HEM_TYPES, "closed")
    relief = ctx.choice("relief_type", RELIEF_TYPES, settings.relief_type) if "relief_type" in params else settings.relief_type
    try:
        return sme.hem(
            shape,
            indices,
            thickness=settings.thickness,
            kind=kind,
            length=ctx.num("length"),
            gap=ctx.num("gap"),
            radius=ctx.num("radius"),
            angle=ctx.num("angle") if "angle" in params else None,
            position=ctx.choice("position", ("material_inside", "bend_outside"), "material_inside"),
            flip=bool(params.get("flip", False)),
            start_offset=ctx.num("start_offset"),
            end_offset=ctx.num("end_offset"),
            relief_type=relief,
            relief_width=settings.thickness * settings.relief_ratio,
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


_CLOSED_CORNER_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "cap_face": {
            "type": "object",
            "description": (
                "要延伸的凸緣端面：凸緣在角落處朝向相鄰凸緣的平面（凸緣的斷面），面參照 "
                "{\"kind\": \"face\", \"selector\": <面選取器>}"
            ),
        },
        "wall_face": {
            "type": "object",
            "description": "相鄰凸緣的壁面（平面，朝向端面的那一面或另一面皆可），面參照 {\"kind\": \"face\", \"selector\": <面選取器>}",
        },
        "corner_type": {
            "type": "string",
            "enum": list(sme.CORNER_TYPES),
            "default": "butt",
            "description": (
                "butt＝對接：延伸到離壁面近側還差 gap 的地方；overlap＝重疊：一路延伸到壁面的遠側（穿過壁面的厚度）"
            ),
        },
        "gap": {
            **_NUMBER,
            "default": 0.1,
            "description": "對接時兩個凸緣之間留下的間隙（mm，不小於 0）；" + _NUMBER_TEXT,
        },
    },
    "required": ["cap_face", "wall_face"],
    "additionalProperties": False,
}


def _face_ref(ctx: BuildContext, key: str) -> int:
    ref = ctx.feature.params.get(key)
    if not isinstance(ref, dict) or ref.get("kind") != "face":
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數 {key!r} 必須是 face 參照，目前為 {ref!r}")
    try:
        return refs.resolve_face_reference(ctx.shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數 {key!r} 失效：{exc}") from None


def _build_closed_corner(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _CLOSED_CORNER_SCHEMA)
    name = ctx.feature.name
    if ctx.shape is None or not ctx.shape.Solids():
        raise FeatureError(f"特徵 {name!r}：需要先有鈑金實體（請先建立基材凸緣）")
    settings = sheet_settings(ctx)
    cap, wall = _face_ref(ctx, "cap_face"), _face_ref(ctx, "wall_face")
    try:
        return sme.closed_corner(
            ctx.shape, cap, wall, thickness=settings.thickness, gap=ctx.num("gap"),
            corner_type=ctx.choice("corner_type", sme.CORNER_TYPES, "butt"),
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


_HEM_TYPE = FeatureType(
    name=HEM,
    label="摺邊",
    schema=_HEM_SCHEMA,
    build=_build_hem,
    description=(
        "摺邊：把鈑金端面的長直線邊折回（closed 閉合／open 開放／teardrop 淚滴形／rolled 捲邊）。閉合與開放折 180°，"
        "length 是折回部分從原本的邊量起的總長，開放摺邊的間隙 gap 就是彎折內側直徑；展平長度 = 剩餘平面 + 彎折補償 BA + 折回直線段。"
        "可用 start_offset／end_offset 做部分寬度。板厚取自鈑金特徵。"
    ),
)
_CLOSED_CORNER_TYPE = FeatureType(
    name=CLOSED_CORNER,
    label="閉合角落",
    schema=_CLOSED_CORNER_SCHEMA,
    build=_build_closed_corner,
    description=(
        "閉合角落：兩個相鄰凸緣在角落有缺口時，把其中一個凸緣的端面（cap_face）往相鄰凸緣的壁面（wall_face）延伸，"
        "對接留 gap 間隙，或重疊穿過壁面。"
    ),
)


def register_sheetmetal_more_features() -> None:
    """Register ``hem`` and ``closed_corner``; idempotent."""
    register_feature_type(_HEM_TYPE, replace=True)
    register_feature_type(_CLOSED_CORNER_TYPE, replace=True)


register_sheetmetal_more_features()
