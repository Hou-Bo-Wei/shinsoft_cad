"""Sheet-metal features that rework an existing solid: 轉換為鈑金 (``convert_to_sheet_metal``), 展開 (``unfold``)
and 摺疊 (``fold``) of Wave AJ.

``convert_to_sheet_metal`` turns a shelled box-like solid into a part that unfolds: the bend edges get the sheet's
bend radius and the corner edges are ripped open (:mod:`shincad.kernel.sheetmetal_convert`). ``unfold`` flattens
bends in 3D so that a sketch can be cut across them; ``fold`` refolds them and maps the cuts back onto the bend
(:mod:`shincad.kernel.sheetmetal_fold`).
"""

from __future__ import annotations

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.sheetmetal_features import sheet_settings
from shincad.core.solid_features import _ref_array, _resolve_refs
from shincad.kernel import references as refs
from shincad.kernel import sheetmetal_convert as convert
from shincad.kernel import sheetmetal_fold as fold_kernel
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

__all__ = ["CONVERT_TO_SHEET_METAL", "FOLD", "UNFOLD", "register_sheetmetal_convert_features"]

CONVERT_TO_SHEET_METAL = "convert_to_sheet_metal"
UNFOLD = "unfold"
FOLD = "fold"

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"


def _need_shape(ctx: BuildContext):  # type: ignore[no-untyped-def]
    if ctx.shape is None or not ctx.shape.Solids():
        raise FeatureError(f"特徵 {ctx.feature.name!r}：需要先有實體")
    return ctx.shape


def _face_param(ctx: BuildContext, shape, key: str) -> int:  # type: ignore[no-untyped-def]
    ref = ctx.feature.params.get(key)
    if not isinstance(ref, dict) or ref.get("kind") != "face":
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數 {key!r} 必須是 face 參照，目前為 {ref!r}")
    try:
        return refs.resolve_face_reference(shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數 {key!r} 失效：{exc}") from None


# ---------------------------------------------------------------------------
# convert_to_sheet_metal
# ---------------------------------------------------------------------------

_CONVERT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "fixed_face": {
            "type": "object",
            "description": (
                "固定面：展平時留在原位的平面（例如盒子的底面外側），面參照 {\"kind\": \"face\", \"selector\": <面選取器>}"
            ),
        },
        "bend_edges": _ref_array(
            "要做成彎折的邊：牆壁與固定面相接的邊，邊參照 {\"kind\": \"edge\", \"selector\": <邊選取器>} 的清單；"
            "內側或外側的邊擇一即可（另一側的邊會依板厚自動找到，外側圓角半徑 = 彎折半徑 + 板厚，內側 = 彎折半徑）。"
            "省略＝固定面邊界上所有連到平面的直線邊",
            min_items=0,
        ),
        "rip_edges": _ref_array(
            "要撕開的轉角邊：兩片牆壁相接的直線邊（內側或外側擇一），邊參照清單；沿平分面切出 rip_gap 寬的縫。"
            "省略＝所有垂直於固定面、兩側都是牆壁平面的轉角邊",
            min_items=0,
        ),
        "rip_gap": {**_NUMBER, "default": 0.1, "description": "撕裂間隙（mm，正數，預設 0.1）；" + _NUMBER_TEXT},
        "bend_radius": {
            **_NUMBER,
            "description": "選填：彎折內側半徑（mm，大於 0）；省略＝使用鈑金特徵的彎折半徑",
        },
    },
    "required": ["fixed_face"],
    "additionalProperties": False,
}


def _build_convert(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _CONVERT_SCHEMA)
    name = ctx.feature.name
    shape = _need_shape(ctx)
    settings = sheet_settings(ctx)
    fixed = _face_param(ctx, shape, "fixed_face")
    bends = _resolve_refs(ctx, "bend_edges", "edge")
    rips = _resolve_refs(ctx, "rip_edges", "edge")
    radius = ctx.positive("bend_radius") if "bend_radius" in ctx.feature.params else settings.bend_radius
    try:
        return convert.convert_to_sheet_metal(
            shape,
            thickness=settings.thickness,
            bend_radius=radius,
            k_factor=settings.k_factor,
            fixed_face=fixed,
            bend_edges=bends or None,
            rip_edges=rips or None,
            rip_gap=ctx.positive("rip_gap"),
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


# ---------------------------------------------------------------------------
# unfold / fold
# ---------------------------------------------------------------------------

_UNFOLD_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "fixed_face": {
            "type": "object",
            "description": "固定面：展開後留在原位的鈑金平面，面參照 {\"kind\": \"face\", \"selector\": <面選取器>}",
        },
        "bends": _ref_array(
            "要展開的彎折：彎折的圓柱面（內側或外側皆可），面參照清單；省略＝固定面這一側所有的彎折", min_items=0
        ),
    },
    "required": ["fixed_face"],
    "additionalProperties": False,
}

_FOLD_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "unfold": {
            "type": "string",
            "description": (
                "要摺回去的「展開」特徵 id（必須排在本特徵之前）。中間在展開狀態下做的特徵（例如跨過彎折的切除）"
                "會跟著摺回彎折：跨彎折的切口以它沿板面方向與彎折軸方向的範圍（包圍矩形）對應到圓弧上，"
                "邊平行或垂直於彎折軸的切口是精確的"
            ),
        },
    },
    "required": ["unfold"],
    "additionalProperties": False,
}


def _unfold_plan(ctx: BuildContext, shape, feature, settings):  # type: ignore[no-untyped-def]
    """Plan of the ``unfold`` feature ``feature`` on ``shape`` (the part as it was before that feature)."""
    name = ctx.feature.name
    params = feature.params

    def face_of(ref) -> int:  # type: ignore[no-untyped-def]
        if not isinstance(ref, dict) or ref.get("kind") != "face":
            raise FeatureError(f"特徵 {name!r}：展開特徵的面參數必須是 face 參照，目前為 {ref!r}")
        try:
            return refs.resolve_face_reference(shape, ref.get("selector"))
        except StaleReferenceError as exc:
            raise FeatureError(f"特徵 {name!r}：展開特徵的面參照失效：{exc}") from None

    fixed = face_of(params.get("fixed_face"))
    bends = [face_of(r) for r in params.get("bends") or []]
    try:
        return fold_kernel.analyze(
            shape, thickness=settings.thickness, k_factor=settings.k_factor, fixed_face=fixed, bends=bends or None
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


def _build_unfold(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _UNFOLD_SCHEMA)
    shape = _need_shape(ctx)
    settings = sheet_settings(ctx)
    plan = _unfold_plan(ctx, shape, ctx.feature, settings)
    try:
        return fold_kernel.unfold(plan)
    except KernelError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：{exc}") from None


def _build_fold(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _FOLD_SCHEMA)
    name = ctx.feature.name
    shape = _need_shape(ctx)
    settings = sheet_settings(ctx)
    unfold_id = ctx.feature.params["unfold"]
    feature = ctx.upstream_feature(unfold_id)
    if feature.type != UNFOLD:
        raise FeatureError(f"特徵 {name!r}：特徵 {feature.name!r} 不是展開特徵")
    before, _after = ctx.upstream_trace(unfold_id)
    if before is None:
        raise FeatureError(f"特徵 {name!r}：找不到展開之前的零件")
    plan = _unfold_plan(ctx, before, feature, settings)
    try:
        return fold_kernel.fold(plan, shape)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


_TYPES = (
    FeatureType(
        name=CONVERT_TO_SHEET_METAL,
        label="轉換為鈑金",
        schema=_CONVERT_SCHEMA,
        build=_build_convert,
        description=(
            "轉換為鈑金：把等厚度的薄殼實體（例如抽殼後的盒子）變成可展平的鈑金：fixed_face 是固定面，bend_edges 做成彎折"
            "（外側圓角半徑 = 彎折半徑 + 板厚、內側 = 彎折半徑，所以彎折同心），rip_edges 是要撕開的轉角（沿平分面切 rip_gap 寬的縫）。"
            "bend_edges／rip_edges 省略時自動選固定面周圍的邊與牆壁相接的轉角。需要先有「鈑金」特徵（板厚必須和實體的壁厚相同）。"
            "轉換完會確認能展平，否則回報錯誤。"
        ),
    ),
    FeatureType(
        name=UNFOLD,
        label="展開",
        schema=_UNFOLD_SCHEMA,
        build=_build_unfold,
        description=(
            "展開（鈑金）：把指定的彎折在 3D 中展平（彎折變成長度為彎折補償 BA 的平板，後面的凸緣跟著移動、其他彎折不變），"
            "固定面那一側不動。之後可以在平板上畫草圖做切除（例如跨過彎折的切口），再用「摺疊」特徵摺回去。"
            "彎折兩側的鈑金寬度必須和彎折一樣寬。"
        ),
    ),
    FeatureType(
        name=FOLD,
        label="摺疊",
        schema=_FOLD_SCHEMA,
        build=_build_fold,
        description="摺疊（鈑金）：把「展開」特徵展平的彎折摺回去；在展開狀態下做的切除會被對應回彎折上。",
    ),
)


def register_sheetmetal_convert_features() -> None:
    """Register ``convert_to_sheet_metal``, ``unfold`` and ``fold``; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_sheetmetal_convert_features()
