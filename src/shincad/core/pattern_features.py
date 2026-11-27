"""Pattern feature types: ``linear_pattern`` (線性複製排列), ``circular_pattern`` (環狀複製排列), ``mirror`` (鏡射).

How a pattern repeats a feature: it asks the rebuild for the solid just before
and just after each source feature (``BuildContext.upstream_trace``), takes the
material the feature added and the material it removed
(``kernel.patterns.feature_delta``), moves copies of those bodies to every
instance position and fuses the added copies into, and cuts the removed copies
out of, the current solid. Boss features therefore add material at every
instance, cut features and hole-wizard holes remove it, whatever kind of
feature they were. Patterned *bodies* copy the whole solid instead.

Known limits of this approach (it copies the feature's effect, it does not
re-run the feature): a patterned cut that lands partly outside the material
only removes what overlaps; a boss copy that does not touch the solid is
rejected; features that were built on a face another feature later changed
are repeated as they were first built.
"""

from __future__ import annotations

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import (
    LINE_REF_TEXT,
    PLANE_REF_TEXT,
    resolve_line_ref,
    resolve_plane_ref,
)
from shincad.kernel import patterns
from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.volume import measure_volume

__all__ = ["feature_for_face", "register_pattern_features", "resolve_axis_ref", "resolve_direction_ref"]

LINEAR_PATTERN = "linear_pattern"
CIRCULAR_PATTERN = "circular_pattern"
MIRROR = "mirror"

TARGETS = ("features", "bodies")
_PLANE_KINDS = ("datum", "face", "plane_feature")

_NUMBER = {"type": ["number", "string"]}

_TARGET_TEXT = (
    "複製排列的對象：features＝由 features 指定的特徵（重做它們填料或除料的效果，孔精靈打的孔也可以）；"
    "bodies＝目前整個實體"
)
_FEATURES_TEXT = (
    "target=features 時要複製排列的特徵 id 清單（必須排在本特徵之前、且會產生實體，例如伸長、旋轉、孔）。"
    "多個特徵會依特徵樹的順序重做"
)
_SKIP_TEXT = "選填：要跳過的副本序號清單；原件序號是 0（不可跳過）"
_MERGE_TEXT = "target=bodies 時是否把副本與原實體合併成一個實體（預設 true）；false 則保留成分開的實體"


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


# ---------------------------------------------------------------------------
# references
# ---------------------------------------------------------------------------


def resolve_direction_ref(ctx: BuildContext, ref: object, what: str) -> tuple[float, float, float]:
    """Unit direction of a line reference (along it) or a plane reference (its normal)."""
    kind = ref.get("kind") if isinstance(ref, dict) else None
    if kind in _PLANE_KINDS:
        return resolve_plane_ref(ctx, ref, what).normal
    return resolve_line_ref(ctx, ref, what)[1]


def resolve_axis_ref(
    ctx: BuildContext, ref: object, what: str
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """(point, unit direction) of a line reference or of the axis of a cylindrical or conical face."""
    if isinstance(ref, dict) and ref.get("kind") == "face":
        try:
            index = refs.resolve_face_reference(ctx.shape, ref.get("selector"))
            return refs.face_axis_line(ctx.shape, index)
        except StaleReferenceError as exc:
            raise _fail(ctx, f"{what}失效：{exc}") from None
        except (KernelError, ValueError) as exc:
            raise _fail(ctx, f"{what}：{exc}") from None
    return resolve_line_ref(ctx, ref, what)


def _need_solid(ctx: BuildContext) -> cadquery.Shape:
    if ctx.shape is None or not ctx.shape.Solids():
        raise _fail(ctx, "需要先有實體（請先建立伸長或旋轉等特徵）")
    return ctx.shape


def _source_deltas(ctx: BuildContext) -> list[patterns.Delta]:
    ids = ctx.feature.params.get("features") or []
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise _fail(ctx, "target 為 features 時，features 必須是特徵 id 清單（至少一個）")
    order = {feature_id: n for n, feature_id in enumerate(ctx.upstream)}
    unique = sorted(set(ids), key=lambda i: order.get(i, len(order)))
    deltas = []
    for feature_id in unique:
        before, after = ctx.upstream_trace(feature_id)
        try:
            delta = patterns.feature_delta(before, after)
        except KernelError as exc:
            raise _fail(ctx, f"特徵 {ctx.upstream[feature_id].name!r}：{exc}") from None
        if delta.empty:
            raise _fail(ctx, f"特徵 {ctx.upstream[feature_id].name!r} 沒有改變實體，無法複製排列")
        deltas.append(delta)
    return deltas


def _skip_list(ctx: BuildContext) -> list:
    skip = ctx.feature.params.get("skip") or []
    if not isinstance(skip, list):
        raise _fail(ctx, "skip 必須是清單")
    return skip


def _run(ctx: BuildContext, placements_fn, merge_default: bool = True) -> cadquery.Shape:  # type: ignore[no-untyped-def]
    """Shared tail: make the placements, apply them to the chosen target, check something changed."""
    target = ctx.choice("target", TARGETS, "features")
    base = _need_solid(ctx)
    try:
        placements = placements_fn()
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    try:
        if target == "bodies":
            return patterns.copy_bodies(base, placements, bool(ctx.feature.params.get("merge", True)))
        deltas = _source_deltas(ctx)
        result = patterns.apply_copies(base, deltas, placements)
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    before, after = measure_volume(base), measure_volume(result)
    if abs(after.value - before.value) <= 10.0 * (before.error + after.error) + 1e-9:
        raise _fail(ctx, "複製排列沒有改變實體（副本可能都在材料之外）")
    return result


# ---------------------------------------------------------------------------
# linear pattern
# ---------------------------------------------------------------------------

_COUNT = {"type": "integer", "minimum": 1, "maximum": patterns.MAX_INSTANCES}

_TARGET = {
    "type": "string",
    "enum": list(TARGETS),
    "default": "features",
    "description": _TARGET_TEXT,
}
_FEATURE_IDS = {"type": "array", "items": {"type": "string"}, "description": _FEATURES_TEXT}
_SKIP_PAIRS = {
    "type": "array",
    "items": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 1, "maxItems": 2},
    "description": _SKIP_TEXT + "。每筆 [i, j]：i 是方向 1 的序號、j 是方向 2 的序號（沒有方向 2 時可只給 [i]）",
}

_LINEAR_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "target": _TARGET,
        "features": _FEATURE_IDS,
        "direction": {
            "type": "object",
            "description": (
                "方向 1：沿直線的方向，或平面的法向。" + LINE_REF_TEXT.replace("直線參照", "直線")
                + "；或" + PLANE_REF_TEXT
            ),
        },
        "spacing": {**_NUMBER, "description": "方向 1 的間距（mm），正數；數值或參數運算式"},
        "count": {**_COUNT, "description": "方向 1 的實例總數（含原件），至少 1；例如 4 表示原件加 3 個副本"},
        "reverse": {"type": "boolean", "default": False, "description": "反轉方向 1"},
        "direction2": {"type": "object", "description": "選填：方向 2（格式同 direction），與方向 1 不可平行"},
        "spacing2": {**_NUMBER, "description": "方向 2 的間距（mm），正數；有 direction2 時必填"},
        "count2": {**_COUNT, "default": 1, "description": "方向 2 的實例總數（含原件），預設 1"},
        "reverse2": {"type": "boolean", "default": False, "description": "反轉方向 2"},
        "skip": _SKIP_PAIRS,
        "merge": {"type": "boolean", "default": True, "description": _MERGE_TEXT},
    },
    "required": ["direction", "spacing", "count"],
    "additionalProperties": False,
}


def _positive(ctx: BuildContext, key: str) -> float:
    value = ctx.positive(key)
    if abs(value) > 1e6:
        raise _fail(ctx, f"參數 {key!r} 太大（{value:g}）")
    return value


def _build_linear(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _LINEAR_SCHEMA)
    params = ctx.feature.params
    count1, count2 = int(params["count"]), int(params["count2"])
    spacing1 = _positive(ctx, "spacing")
    d1 = resolve_direction_ref(ctx, params["direction"], "參數 direction")
    if params["reverse"]:
        d1 = (-d1[0], -d1[1], -d1[2])
    d2 = None
    spacing2 = 0.0
    if "direction2" in params:
        if "spacing2" not in params:
            raise _fail(ctx, "有 direction2 時必須提供 spacing2")
        spacing2 = _positive(ctx, "spacing2")
        d2 = resolve_direction_ref(ctx, params["direction2"], "參數 direction2")
        if params["reverse2"]:
            d2 = (-d2[0], -d2[1], -d2[2])
    elif count2 != 1:
        raise _fail(ctx, "count2 大於 1 時必須提供 direction2")
    if count1 * count2 < 2:
        raise _fail(ctx, "實例總數至少要 2 個（原件加至少一個副本）")
    skip = _skip_list(ctx)
    return _run(ctx, lambda: patterns.linear_placements(d1, spacing1, count1, d2, spacing2, count2, skip))


# ---------------------------------------------------------------------------
# circular pattern
# ---------------------------------------------------------------------------

_CIRCULAR_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "target": _TARGET,
        "features": _FEATURE_IDS,
        "axis": {
            "type": "object",
            "description": (
                "旋轉軸：" + LINE_REF_TEXT + "；或圓柱／圓錐面（取其軸線）{\"kind\": \"face\", \"selector\": <面選取器>}"
            ),
        },
        "count": {**_COUNT, "description": "實例總數（含原件），至少 2"},
        "angle": {
            **_NUMBER,
            "default": 360,
            "description": "角度（度）：equal_spacing=true 時是所有實例分佈的總角度（預設 360 一圈）；false 時是相鄰實例的夾角",
        },
        "equal_spacing": {
            "type": "boolean",
            "default": True,
            "description": "等距：把 angle 平均分給所有實例（360 度＝每個 360/count 度；小於 360 度時首尾實例相隔 angle）",
        },
        "reverse": {"type": "boolean", "default": False, "description": "反轉旋轉方向"},
        "skip": {
            "type": "array",
            "items": {"type": "integer", "minimum": 0},
            "description": _SKIP_TEXT,
        },
        "merge": {"type": "boolean", "default": True, "description": _MERGE_TEXT},
    },
    "required": ["axis", "count"],
    "additionalProperties": False,
}


def _build_circular(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _CIRCULAR_SCHEMA)
    params = ctx.feature.params
    count = int(params["count"])
    if count < 2:
        raise _fail(ctx, "實例總數至少要 2 個（原件加至少一個副本）")
    angle = ctx.num("angle", 360.0)
    if not 0.0 < abs(angle) <= (360.0 if params["equal_spacing"] else 360.0 * 4):
        raise _fail(ctx, f"角度必須介於 0 與 360 度之間，目前為 {angle:g}")
    point, direction = resolve_axis_ref(ctx, params["axis"], "參數 axis")
    skip = _skip_list(ctx)
    return _run(
        ctx,
        lambda: patterns.circular_placements(
            point, direction, count, angle, params["equal_spacing"], params["reverse"], skip
        ),
    )


# ---------------------------------------------------------------------------
# mirror
# ---------------------------------------------------------------------------

_MIRROR_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "target": _TARGET,
        "features": _FEATURE_IDS,
        "plane": {"type": "object", "description": "鏡射平面，" + PLANE_REF_TEXT},
        "merge": {"type": "boolean", "default": True, "description": _MERGE_TEXT},
    },
    "required": ["plane"],
    "additionalProperties": False,
}


def _build_mirror(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _MIRROR_SCHEMA)
    frame = resolve_plane_ref(ctx, ctx.feature.params["plane"], "參數 plane")
    placements = [
        patterns.Placement("鏡射副本", lambda s: patterns.mirrored(s, frame.origin, frame.normal))
    ]
    return _run(ctx, lambda: placements)


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_TYPES = (
    FeatureType(
        name=LINEAR_PATTERN,
        label="線性複製排列",
        schema=_LINEAR_SCHEMA,
        build=_build_linear,
        description=(
            "線性複製排列：把 features 指定的特徵（或 target=bodies 的整個實體）沿 direction 重複 count 個（含原件），"
            "間距 spacing；可再給 direction2、spacing2、count2 排成矩陣。填料特徵的副本會長出材料、"
            "除料特徵與孔的副本會切除材料。skip 可跳過個別副本。"
        ),
        label_for=lambda params: "線性複製排列",
    ),
    FeatureType(
        name=CIRCULAR_PATTERN,
        label="環狀複製排列",
        schema=_CIRCULAR_SCHEMA,
        build=_build_circular,
        description=(
            "環狀複製排列：把 features 指定的特徵（或整個實體）繞 axis 旋轉複製成 count 個（含原件），"
            "angle 預設 360 度並等距分佈。axis 可以是直線邊、基準軸或圓柱面。"
        ),
        label_for=lambda params: "環狀複製排列",
    ),
    FeatureType(
        name=MIRROR,
        label="鏡射",
        schema=_MIRROR_SCHEMA,
        build=_build_mirror,
        description=(
            "鏡射：把 features 指定的特徵（或 target=bodies 的整個實體）對 plane（基準面或實體的平面）鏡射，"
            "填料特徵鏡射出材料、除料特徵鏡射出切除。"
        ),
        label_for=lambda params: "鏡射",
    ),
)


def register_pattern_features() -> None:
    """Register the pattern feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


def feature_for_face(part, face_index: int, shape: cadquery.Shape | None = None, before: str | None = None) -> str | None:  # type: ignore[no-untyped-def]
    """Id of the feature that made face ``face_index`` of ``shape`` (default: the part's shape).

    ``before`` limits the search to the features ahead of that feature id (the shape of a
    feature form that is open for it). Uses the (before, after) shapes of the last rebuild.
    """
    shape = part.shape if shape is None else shape
    if shape is None:
        return None
    faces = shape.Faces()
    if not 0 <= face_index < len(faces):
        return None
    ids: list[str] = []
    for feature in part.features:
        if feature.id == before:
            break
        if feature.id in part.traces:
            ids.append(feature.id)
    deltas = []
    for feature_id in ids:
        try:
            deltas.append(patterns.feature_delta(*part.traces[feature_id]))
        except KernelError:
            deltas.append(patterns.Delta(None, None))
    found = patterns.face_owner(faces[face_index], deltas)
    return ids[found] if found is not None else None
