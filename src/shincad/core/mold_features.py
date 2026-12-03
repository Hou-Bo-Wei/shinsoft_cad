"""Mold feature types without a sketch (模具工具, Wave AJ): ``shrink``, ``parting_line``, ``shut_off``, ``parting_surface``.

The sketch-based ``tooling_split`` is in :mod:`shincad.sketch.mold_features`. The geometry lives in
:mod:`shincad.kernel.mold`; the pull direction is the direction in which the core is withdrawn.

* ``shrink`` (縮水率) scales the whole part by ``1 + percent/100``;
* ``parting_line`` (分模線) finds the edges between positive and negative draft faces and keeps them as edge
  references for the later features;
* ``shut_off`` (關閉曲面) closes through holes with planar or filled surface bodies;
* ``parting_surface`` (分模面) extends the parting line outward as a surface body.
"""

from __future__ import annotations

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.solid_features import _ref_array, _resolve_refs
from shincad.core.surface_features import assemble
from shincad.kernel import mold
from shincad.kernel import references as refs
from shincad.kernel import surfaces as surf
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

__all__ = [
    "PARTING_LINE",
    "PARTING_SURFACE",
    "SHRINK",
    "SHUT_OFF",
    "parting_edge_indices",
    "pull_direction",
    "register_mold_features",
]

SHRINK = "shrink"
PARTING_LINE = "parting_line"
SHUT_OFF = "shut_off"
PARTING_SURFACE = "parting_surface"

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"
_PULL = {
    "type": "array",
    "items": _NUMBER,
    "minItems": 3,
    "maxItems": 3,
    "default": [0, 0, 1],
    "description": "拔模方向（開模時型心退出的方向）[x, y, z]，預設 [0, 0, 1]（+Z）；數值",
}


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def pull_direction(ctx: BuildContext, key: str = "pull_direction") -> tuple[float, float, float]:
    """The pull direction of the feature (``[x, y, z]``, evaluated)."""
    raw = ctx.feature.params.get(key, [0, 0, 1])
    try:
        values = [float(ctx.table.evaluate(item)) for item in raw]
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"拔模方向無效：{exc}") from None
    if len(values) != 3 or sum(v * v for v in values) < 1e-12:
        raise _fail(ctx, "拔模方向必須是三個數字，且不可為零向量")
    return values[0], values[1], values[2]


# ---------------------------------------------------------------------------
# shrink
# ---------------------------------------------------------------------------

_SHRINK_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "percent": {
            **_NUMBER,
            "default": 0.5,
            "description": "縮水率（%，0～50）：整個零件放大 1 + percent/100 倍，補償成形後的收縮；" + _NUMBER_TEXT,
        },
        "center": {
            "type": "string",
            "enum": ["centroid", "origin"],
            "default": "centroid",
            "description": "縮放的中心：centroid＝零件的質心（預設）；origin＝座標原點",
        },
    },
    "additionalProperties": False,
}


def _build_shrink(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _SHRINK_SCHEMA)
    shape = ctx.shape
    if shape is None:
        raise _fail(ctx, "需要先有實體")
    percent = ctx.num("percent")
    if not 0.0 <= percent <= 50.0:
        raise _fail(ctx, f"縮水率必須介於 0 與 50（%），目前為 {percent!r}")
    if ctx.choice("center", ("centroid", "origin"), "centroid") == "origin" or not shape.Solids():
        center = (0.0, 0.0, 0.0)
    else:
        c = shape.Center()
        center = (c.x, c.y, c.z)
    try:
        return mold.scale_shape(shape, 1.0 + percent / 100.0, center)
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None


# ---------------------------------------------------------------------------
# parting line
# ---------------------------------------------------------------------------

_PARTING_LINE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "pull_direction": _PULL,
        "min_draft": {
            **_NUMBER,
            "default": 0.5,
            "description": "最小拔模角（度）：面的拔模角絕對值小於它視為「沒有拔模」（不參與分模線）；" + _NUMBER_TEXT,
        },
        "neutral": {
            "type": "string",
            "enum": ["ignore", "positive", "negative"],
            "default": "ignore",
            "description": "沒有拔模的面怎麼算：ignore＝不參與；positive／negative＝當成正／負拔模面",
        },
        "edges": _ref_array(
            "選填：手動指定分模線的邊，邊參照 {\"kind\": \"edge\", \"selector\": <邊選取器>} 的清單；省略＝自動找出正負拔模面之間的邊",
            min_items=0,
        ),
    },
    "additionalProperties": False,
}


def _build_parting_line(ctx: BuildContext) -> dict:
    ctx = _build_context(ctx, _PARTING_LINE_SCHEMA)
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise _fail(ctx, "需要先有實體")
    pull = pull_direction(ctx)
    manual = _resolve_refs(ctx, "edges", "edge")
    try:
        classes = mold.classify_faces(shape, pull, min_draft=ctx.num("min_draft"))
        indices = manual or mold.parting_edges(
            shape, pull, min_draft=ctx.num("min_draft"), neutral=ctx.choice("neutral", ("ignore", "positive", "negative"), "ignore")
        )
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    if not indices:
        raise _fail(ctx, "找不到分模線：沒有任何邊夾在正拔模面與負拔模面之間（零件可能沒有拔模，請加拔模角，或手動選邊）")
    counts = {kind: len(classes.faces(kind)) for kind in ("positive", "negative", "neutral", "straddle")}
    edge_objs = shape.Edges()
    total = float(sum(edge_objs[i].Length() for i in indices))
    return {
        "pull": list(pull),
        "edges": [{"kind": "edge", "selector": refs.edge_reference(shape, i)} for i in indices],
        "length": total,
        "faces": counts,
    }


def parting_edge_indices(ctx: BuildContext, feature_id: str, shape) -> tuple[list[int], tuple[float, float, float]]:  # type: ignore[no-untyped-def]
    """``(edge indices on shape, pull)`` of the earlier ``parting_line`` feature ``feature_id``."""
    feature = ctx.upstream_feature(feature_id)
    if feature.type != PARTING_LINE:
        raise _fail(ctx, f"特徵 {feature.name!r} 不是分模線特徵")
    data = ctx.upstream_resolved(feature_id)
    found: list[int] = []
    for position, ref in enumerate(data["edges"]):
        try:
            index = refs.resolve_edge_reference(shape, ref.get("selector"))
        except StaleReferenceError as exc:
            raise _fail(ctx, f"分模線的第 {position + 1} 條邊失效：{exc}") from None
        if index not in found:
            found.append(index)
    pull = data["pull"]
    return found, (float(pull[0]), float(pull[1]), float(pull[2]))


# ---------------------------------------------------------------------------
# shut-off surfaces
# ---------------------------------------------------------------------------

_SHUT_OFF_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "pull_direction": _PULL,
        "mode": {
            "type": "string",
            "enum": ["planar", "filled", "auto"],
            "default": "planar",
            "description": (
                "planar＝用平面把封閉邊線補起來；filled＝用填補曲面（邊線不在同一個平面時用；邊線是曲面上的孔口時，補片會接續周圍曲面的曲率）；"
                "auto＝迴路在同一平面就用平面，否則用填補曲面"
            ),
        },
        "edges": _ref_array(
            "選填：要關閉的封閉邊線（一圈相連的邊），邊參照清單；只點孔口的一條邊也可以，會自動補成整圈（曲面上的孔口也行）；省略＝自動找出沿拔模方向的貫穿孔，在拔模方向那一側的孔口補一片",
            min_items=0,
        ),
    },
    "additionalProperties": False,
}


def _build_shut_off(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _SHUT_OFF_SCHEMA)
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise _fail(ctx, "需要先有實體")
    edges = _resolve_refs(ctx, "edges", "edge")
    try:
        faces = mold.shut_off_surfaces(
            shape, pull_direction(ctx), edges=edges or None, mode=ctx.choice("mode", ("planar", "filled", "auto"), "planar")
        )
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    return assemble(ctx, surfaces=[*surf.surface_bodies(shape), *faces])


# ---------------------------------------------------------------------------
# parting surface
# ---------------------------------------------------------------------------

_PARTING_SURFACE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "parting_line": {"type": "string", "description": "分模線特徵 id（必須排在本特徵之前）；與 edges 擇一"},
        "edges": _ref_array("選填：直接指定分模線的邊（沒有分模線特徵時用），邊參照清單", min_items=0),
        "pull_direction": {
            key: value for key, value in _PULL.items() if key != "default"
        } | {"description": "拔模方向 [x, y, z]；有分模線特徵時省略＝用它的拔模方向，否則預設 [0, 0, 1]"},
        "distance": {
            **_NUMBER,
            "default": 25,
            "description": "分模面從分模線往外延伸的距離（mm，垂直於拔模方向）；" + _NUMBER_TEXT,
        },
    },
    "additionalProperties": False,
}


def _build_parting_surface(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _PARTING_SURFACE_SCHEMA)
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise _fail(ctx, "需要先有實體")
    pull = pull_direction(ctx)
    line_id = ctx.feature.params.get("parting_line")
    if line_id:
        indices, line_pull = parting_edge_indices(ctx, line_id, shape)
        if "pull_direction" not in ctx.feature.params:
            pull = line_pull
    else:
        indices = _resolve_refs(ctx, "edges", "edge")
    if not indices:
        raise _fail(ctx, "請指定分模線特徵（parting_line）或分模線的邊（edges）")
    try:
        faces = mold.parting_surface(shape, indices, pull, ctx.positive("distance"))
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    return assemble(ctx, surfaces=[*surf.surface_bodies(shape), *faces])


_TYPES = (
    FeatureType(
        name=SHRINK,
        label="縮水率",
        schema=_SHRINK_SCHEMA,
        build=_build_shrink,
        surface_aware=True,
        description=(
            "縮水率（模具）：把整個零件（含曲面實體）以質心（或原點）為中心放大 1 + percent/100 倍，補償塑膠成形後的收縮；"
            "percent 是 0～50 的百分比。放在拔模與分模之前，其他特徵的尺寸不會跟著縮放。"
        ),
    ),
    FeatureType(
        name=PARTING_LINE,
        label="分模線",
        schema=_PARTING_LINE_SCHEMA,
        build=_build_parting_line,
        produces_geometry=False,
        description=(
            "分模線（模具）：依拔模方向 pull_direction（型心退出的方向）把面分成正拔模面（法線有朝向拔模方向的分量）與負拔模面，"
            "分模線就是正負拔模面之間的邊；沒有拔模的面（|拔模角| 小於 min_draft）預設不參與，neutral 可改成當正或負。"
            "也可用 edges 手動指定。不產生幾何，結果（邊參照、拔模方向）給後面的分模面與模具分割使用。"
        ),
    ),
    FeatureType(
        name=SHUT_OFF,
        label="關閉曲面",
        schema=_SHUT_OFF_SCHEMA,
        build=_build_shut_off,
        surface_aware=True,
        description=(
            "關閉曲面（模具）：把貫穿孔補起來（做成曲面實體），讓分模面能連續。planar 用平面補封閉邊線，filled 用填補曲面（曲面上的孔口會接續周圍曲面），auto 依迴路是否共面自動選；"
            "省略 edges 時自動找沿拔模方向的貫穿孔，補在拔模方向那一側的孔口。"
        ),
    ),
    FeatureType(
        name=PARTING_SURFACE,
        label="分模面",
        schema=_PARTING_SURFACE_SCHEMA,
        build=_build_parting_surface,
        surface_aware=True,
        description=(
            "分模面（模具）：從分模線往外（垂直拔模方向）延伸 distance mm 的曲面實體：封閉的平面分模線產生一圈平的環面，"
            "其他的邊以直紋面向外延伸。用 parting_line 指定分模線特徵，或用 edges 直接選邊。"
        ),
    ),
)


def register_mold_features() -> None:
    """Register the sketch-free mold feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_mold_features()
