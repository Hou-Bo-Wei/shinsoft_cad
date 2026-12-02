"""Feature type ``rib`` (肋): a thin wall standing on an open sketch curve, grown until it meets the solid."""

from __future__ import annotations

import cadquery
from OCP.BRepTools import BRepTools_WireExplorer

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.kernel import extra_ops
from shincad.kernel.booleans import fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume
from shincad.sketch.features import _SKETCH_FEATURE_TYPE, _upstream_sketch_model
from shincad.sketch.profiles import sketch_to_wire

__all__ = ["RIB", "register_rib_features"]

RIB = "rib"
MODES = ("parallel", "normal")

_RIB_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {
            "type": "string",
            "description": (
                "肋的草圖特徵 id：草圖中非建構的線／弧／雲形線要連成一條不分岔的連續曲線（通常是一條直線），"
                "不需要封閉，也不需要碰到實體"
            ),
        },
        "thickness": {"type": ["number", "string"], "description": "肋的厚度（mm），正數；數值或參數運算式"},
        "side": {
            "type": "string",
            "enum": list(extra_ops.SIDES),
            "default": "both",
            "description": "厚度加在草圖的哪一側：both＝兩側（以草圖為中心）；one＝單側（草圖左側／法向側）；other＝另一側",
        },
        "direction": {
            "type": "string",
            "enum": list(MODES),
            "default": "parallel",
            "description": (
                "拉伸方向：parallel＝平行於草圖（肋位在草圖平面裡，厚度垂直於草圖平面，沿草圖曲線左側長出去直到碰到實體，"
                "曲線兩端會沿切線延伸到實體）；normal＝垂直於草圖（曲線在草圖平面內加厚成肋的截面，沿草圖法向長出去直到碰到實體）"
            ),
        },
        "flip": {
            "type": "boolean",
            "default": False,
            "description": "反向：parallel 時改往曲線右側長，normal 時改往草圖法向的反方向長",
        },
        "draft_angle": {
            "type": ["number", "string"],
            "default": 0,
            "description": "拔模角度（度，0～45）：肋的厚度從草圖處往實體方向逐漸變厚；預設 0",
        },
    },
    "required": ["sketch", "thickness"],
    "additionalProperties": False,
}


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def _near(a: cadquery.Vector, b: cadquery.Vector) -> bool:
    return (a - b).Length < 1e-6


def _oriented_edges(wire: cadquery.Wire) -> list[cadquery.Edge]:
    """The wire's edges in connected order, each running along the travel direction.

    The first edge keeps its own direction when it can (so the curve runs the way it was drawn); a closed or
    single-edge wire keeps the direction of its first edge.
    """
    explorer = BRepTools_WireExplorer(wire.wrapped)
    edges: list[cadquery.Edge] = []
    while explorer.More():
        edges.append(cadquery.Edge(explorer.Current()))
        explorer.Next()
    first = edges[0]
    if len(edges) > 1:
        nxt = edges[1]
        shared_with_end = _near(first.endPoint(), nxt.startPoint()) or _near(first.endPoint(), nxt.endPoint())
        if not shared_with_end:
            first = cadquery.Edge(first.wrapped.Reversed())
    result = [first]
    for edge in edges[1:]:
        here = result[-1].endPoint()
        result.append(edge if _near(edge.startPoint(), here) else cadquery.Edge(edge.wrapped.Reversed()))
    return result


def _build_rib(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _RIB_SCHEMA)
    params = ctx.feature.params
    if ctx.shape is None or not ctx.shape.Solids():
        raise _fail(ctx, "需要先有實體（請先建立伸長或旋轉等特徵）")
    thickness = ctx.positive("thickness")
    draft = ctx.num("draft_angle", 0.0)
    side = ctx.choice("side", extra_ops.SIDES, "both")
    mode = ctx.choice("direction", MODES, "parallel")
    sketch_id = params.get("sketch")
    if not isinstance(sketch_id, str):
        raise _fail(ctx, "參數 'sketch' 必須是草圖特徵 id")
    record = ctx.upstream_feature(sketch_id)
    if record.type != _SKETCH_FEATURE_TYPE:
        raise _fail(ctx, f"參數 'sketch' 指向的特徵 {record.name!r} 不是草圖")
    try:
        sketch = _upstream_sketch_model(ctx, record)
        wire = sketch_to_wire(sketch)
        edges = _oriented_edges(wire)
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"草圖 {record.name!r} 沒有可用的肋曲線（要連成一條不分岔的連續曲線）：{exc}") from None
    try:
        pieces = extra_ops.rib_walls(
            ctx.shape, edges, wire, sketch.plane.origin, sketch.plane.normal, thickness, side, mode,
            bool(params.get("flip", False)), draft,
        )
        result = ctx.shape
        for piece in pieces:
            result = fuse(result, piece, keep_small_solids=True)
    except KernelError as exc:
        raise _fail(ctx, f"建立肋失敗：{exc}") from None
    if measure_volume(result).value <= measure_volume(ctx.shape).value * (1.0 + 1e-9):
        raise _fail(ctx, "肋沒有增加任何材料")
    return result


_RIB_TYPE = FeatureType(
    name=RIB,
    label="肋",
    schema=_RIB_SCHEMA,
    build=_build_rib,
    description=(
        "肋：用一條開放的草圖曲線（通常是一條直線）長出厚度 thickness 的薄壁，一直長到碰到既有實體為止。"
        "direction=parallel（預設，平行於草圖）時肋位在草圖平面內、沿曲線左側（flip＝右側）長向實體，曲線兩端自動沿切線延伸到實體；"
        "direction=normal（垂直於草圖）時曲線在平面內加厚成截面，沿草圖法向長向實體。side 決定厚度加在哪一側（兩側／單側），"
        "draft_angle 讓肋往實體方向逐漸變厚。需要先有實體。"
    ),
)


def register_rib_features() -> None:
    """Register the rib feature type; idempotent."""
    register_feature_type(_RIB_TYPE, replace=True)
