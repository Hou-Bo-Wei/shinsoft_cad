"""Feature types ``curve_pattern`` (曲線導出複製排列) and ``sketch_pattern`` (草圖導出複製排列).

They repeat features (or the whole body) exactly like the linear and circular patterns of
``core.pattern_features`` (copies of what the source features added and removed), only the
positions come from a sketch: instances along a curve (a sketch chain or a chain of model edges),
or one instance at every sketch point.
"""

from __future__ import annotations

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.pattern_features import (
    _COUNT,
    _FEATURE_IDS,
    _TARGET,
    _fail,
    _need_solid,
    _skip_list,
    _source_deltas,
    TARGETS,
)
from shincad.core.solid_features import EDGE_LIST_TEXT, _ref_array, _resolve_refs
from shincad.kernel import patterns
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import get_edge
from shincad.kernel.volume import measure_volume
from shincad.sketch.features import _SKETCH_FEATURE_TYPE, _upstream_sketch_model
from shincad.sketch.profiles import sketch_to_wire

__all__ = ["register_curve_pattern_features", "sketch_pattern_points"]

CURVE_PATTERN = "curve_pattern"
SKETCH_PATTERN = "sketch_pattern"

ORIENTATIONS = ("align_to_source", "follow_curve")
REFERENCES = ("centroid", "origin", "point")

_NUMBER = {"type": ["number", "string"]}
_MERGE = {
    "type": "boolean",
    "default": True,
    "description": "target=bodies 時是否把副本與原實體合併成一個實體（預設 true）；false 則保留成分開的實體",
}

_CURVE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "target": _TARGET,
        "features": _FEATURE_IDS,
        "sketch": {
            "type": "string",
            "description": (
                "曲線草圖特徵 id（草圖中非建構的線／弧／雲形線要連成一條不分岔的連續曲線，可開放可封閉）；"
                "與 edges 二擇一"
            ),
        },
        "edges": _ref_array("曲線改用模型上的邊鏈（要連成一條連續的鏈）；與 sketch 二擇一。" + EDGE_LIST_TEXT, min_items=0),
        "count": {**_COUNT, "description": "實例總數（含原件），至少 2"},
        "equal_spacing": {
            "type": "boolean",
            "default": True,
            "description": (
                "true＝等距：count 個實例平均分佈在整條曲線上（開放曲線首尾各一個，封閉曲線繞一圈）；"
                "false＝間距：相鄰實例沿曲線相隔 spacing"
            ),
        },
        "spacing": {**_NUMBER, "description": "equal_spacing=false 時相鄰實例沿曲線的間距（mm），正數；數值或參數運算式"},
        "orientation": {
            "type": "string",
            "enum": list(ORIENTATIONS),
            "default": "align_to_source",
            "description": (
                "實例方向：align_to_source＝對齊到來源（副本與原件同方向，只平移）；"
                "follow_curve＝曲線方向（副本跟著曲線切線轉向）。原件視為位在曲線的起點（離原件較近的那一端）"
            ),
        },
        "reverse": {
            "type": "boolean",
            "default": False,
            "description": "曲線預設從離原件較近的那一端開始；true 改從另一端開始",
        },
        "skip": {
            "type": "array",
            "items": {"type": "integer", "minimum": 0},
            "description": "選填：要跳過的副本序號清單；原件序號是 0（不可跳過）",
        },
        "merge": _MERGE,
    },
    "required": ["count"],
    "additionalProperties": False,
}

_SKETCH_PATTERN_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "target": _TARGET,
        "features": _FEATURE_IDS,
        "sketch": {
            "type": "string",
            "description": (
                "含有點的草圖特徵 id：每個點（單獨的點、圓心、弧心；不含線／弧的端點）產生一個副本"
            ),
        },
        "reference": {
            "type": "string",
            "enum": list(REFERENCES),
            "default": "centroid",
            "description": (
                "參考點（來源上對準草圖點的位置）：centroid＝來源的重心（預設）；origin＝世界原點；"
                "point＝reference_point。參考點先投影到草圖平面，副本＝把來源在草圖平面內平移到使參考點落在每個草圖點上；"
                "正好落在參考點上的草圖點（原件的位置）不產生副本"
            ),
        },
        "reference_point": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": 3,
            "maxItems": 3,
            "description": "reference=point 時的參考點 [x, y, z]（mm，世界座標）",
        },
        "merge": _MERGE,
    },
    "required": ["sketch"],
    "additionalProperties": False,
}


def _sketch_of(ctx: BuildContext, key: str):  # type: ignore[no-untyped-def]
    sketch_id = ctx.feature.params.get(key)
    if not isinstance(sketch_id, str):
        raise _fail(ctx, f"參數 {key!r} 必須是草圖特徵 id")
    record = ctx.upstream_feature(sketch_id)
    if record.type != _SKETCH_FEATURE_TYPE:
        raise _fail(ctx, f"參數 {key!r} 指向的特徵 {record.name!r} 不是草圖")
    try:
        return record, _upstream_sketch_model(ctx, record)
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"草圖 {record.name!r} 資料無法解析：{exc}") from None


def _apply_deltas(
    ctx: BuildContext, base: cadquery.Shape, deltas: list[patterns.Delta], placements: list[patterns.Placement]
) -> cadquery.Shape:
    try:
        result = patterns.apply_copies(base, deltas, placements)
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    before, after = measure_volume(base), measure_volume(result)
    if abs(after.value - before.value) <= 10.0 * (before.error + after.error) + 1e-9:
        raise _fail(ctx, "複製排列沒有改變實體（副本可能都在材料之外）")
    return result


# ---------------------------------------------------------------------------
# curve-driven
# ---------------------------------------------------------------------------


def _curve_wire(ctx: BuildContext, base: cadquery.Shape) -> cadquery.Wire:
    params = ctx.feature.params
    has_edges = bool(params.get("edges"))
    has_sketch = "sketch" in params
    if has_edges == has_sketch:
        raise _fail(ctx, "請在 sketch（曲線草圖）與 edges（模型的邊鏈）中擇一提供曲線")
    if has_sketch:
        record, sketch = _sketch_of(ctx, "sketch")
        try:
            return sketch_to_wire(sketch)
        except Exception as exc:  # noqa: BLE001
            raise _fail(ctx, f"曲線草圖 {record.name!r} 無法使用：{exc}") from None
    edges = [get_edge(base, i) for i in _resolve_refs(ctx, "edges", "edge")]
    try:
        wires = cadquery.Wire.combine(edges)
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"所選的邊無法接成一條曲線：{exc}") from None
    if len(wires) != 1:
        raise _fail(ctx, f"所選的邊沒有連成一條連續的曲線（分成 {len(wires)} 段）")
    return wires[0]


def _build_curve_pattern(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _CURVE_SCHEMA)
    params = ctx.feature.params
    target = ctx.choice("target", TARGETS, "features")
    orientation = ctx.choice("orientation", ORIENTATIONS, "align_to_source")
    base = _need_solid(ctx)
    count = int(params["count"])
    equal = bool(params["equal_spacing"])
    spacing = 0.0
    if not equal:
        if "spacing" not in params:
            raise _fail(ctx, "equal_spacing 為 false 時必須提供 spacing（間距）")
        spacing = ctx.positive("spacing")
    wire = _curve_wire(ctx, base)
    skip = _skip_list(ctx)
    deltas = _source_deltas(ctx) if target == "features" else []
    # the curve starts at the end nearest to the original; ``reverse`` takes the other end
    seed = _seed_center(deltas, base)
    near_end = (wire.endPoint() - cadquery.Vector(*seed)).Length < (wire.startPoint() - cadquery.Vector(*seed)).Length
    try:
        placements = patterns.curve_placements(
            wire,
            count,
            equal_spacing=equal,
            spacing=spacing,
            follow_curve=orientation == "follow_curve",
            reverse=near_end != bool(params["reverse"]),
            skip=skip,
        )
        if target == "bodies":
            return patterns.copy_bodies(base, placements, bool(params["merge"]))
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    return _apply_deltas(ctx, base, deltas, placements)


# ---------------------------------------------------------------------------
# sketch-driven
# ---------------------------------------------------------------------------


def sketch_pattern_points(sketch) -> list[tuple[float, float, float]]:  # type: ignore[no-untyped-def]
    """World positions of the pattern points of a sketch: its free points and circle / arc / ellipse centres."""
    used: set[str] = set()
    for line in sketch.lines:
        used.update((line.p1, line.p2))
    for arc in sketch.arcs:
        used.update((arc.start, arc.end))
    for spline in sketch.splines:
        used.update(spline.points)
        used.update(t for t in spline.tangents if t)
    for ellipse in sketch.ellipses:
        used.update(
            p for p in (ellipse.major, ellipse.minor, getattr(ellipse, "start", ""), getattr(ellipse, "end", "")) if p
        )
    points = []
    for point in sketch.points:
        if point.id in used or sketch.is_external(point.id):
            continue
        points.append(sketch.plane.to_3d(point.x, point.y))
    return points


def _seed_center(deltas: list[patterns.Delta], base: cadquery.Shape) -> tuple[float, float, float]:
    """Centre of mass of what the source features added and removed (of the whole body when there are none)."""
    bodies = [b for d in deltas for b in (d.added, d.removed) if b is not None] or [base]
    center = bodies[0].Center() if len(bodies) == 1 else cadquery.Compound.makeCompound(bodies).Center()
    return (center.x, center.y, center.z)


def _build_sketch_pattern(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SKETCH_PATTERN_SCHEMA)
    params = ctx.feature.params
    target = ctx.choice("target", TARGETS, "features")
    reference = ctx.choice("reference", REFERENCES, "centroid")
    base = _need_solid(ctx)
    record, sketch = _sketch_of(ctx, "sketch")
    points = sketch_pattern_points(sketch)
    if not points:
        raise _fail(ctx, f"草圖 {record.name!r} 沒有可用的點（要有單獨的點，或圓、弧的圓心）")
    deltas = _source_deltas(ctx) if target == "features" else []
    if reference == "origin":
        anchor = (0.0, 0.0, 0.0)
    elif reference == "point":
        raw = params.get("reference_point")
        if raw is None:
            raise _fail(ctx, "reference 為 point 時必須提供 reference_point")
        anchor = (float(raw[0]), float(raw[1]), float(raw[2]))
    else:
        anchor = _seed_center(deltas, base)
    # the copies only slide inside the sketch plane: the reference point is taken at its projection on it
    normal = sketch.plane.normal
    gap = sum((a - o) * n for a, o, n in zip(anchor, sketch.plane.origin, normal))
    anchor = tuple(a - gap * n for a, n in zip(anchor, normal))
    try:
        placements = patterns.point_placements(points, anchor)
        if not placements:
            raise KernelError("所有草圖點都落在參考點上，沒有任何副本")
        if target == "bodies":
            return patterns.copy_bodies(base, placements, bool(params["merge"]))
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    return _apply_deltas(ctx, base, deltas, placements)


_TYPES = (
    FeatureType(
        name=CURVE_PATTERN,
        label="曲線導出複製排列",
        schema=_CURVE_SCHEMA,
        build=_build_curve_pattern,
        description=(
            "曲線導出複製排列：把 features 指定的特徵（或 target=bodies 的整個實體）沿一條曲線複製成 count 個（含原件）。"
            "曲線是 sketch 草圖的線／弧鏈，或 edges 指定的模型邊鏈；equal_spacing=true 平均分佈在整條曲線上，"
            "false 則相隔 spacing；orientation=follow_curve 讓副本跟著曲線轉向，align_to_source 保持原件方向。原件視為在曲線起點。"
        ),
        label_for=lambda params: "曲線導出複製排列",
    ),
    FeatureType(
        name=SKETCH_PATTERN,
        label="草圖導出複製排列",
        schema=_SKETCH_PATTERN_SCHEMA,
        build=_build_sketch_pattern,
        description=(
            "草圖導出複製排列：把 features 指定的特徵（或 target=bodies 的整個實體）複製到 sketch 草圖的每個點上"
            "（單獨的點、圓心、弧心）。reference 指定來源上對準草圖點的位置：重心（預設）、原點或 reference_point。"
        ),
        label_for=lambda params: "草圖導出複製排列",
    ),
)


def register_curve_pattern_features() -> None:
    """Register the curve and sketch driven pattern types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)
