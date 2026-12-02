"""Routing reference features: ``cpoint`` (連接點) and ``rpoint`` (佈線點).

Like the datum features they record data only (``produces_geometry=False``); their build returns the
resolved point so an assembly can read it from ``Part.resolved``:

- ``{"kind": "cpoint", "origin": [x, y, z], "direction": [dx, dy, dz], "pins": ["1", "2"], "stub": 10.0}``
  where a wire enters or leaves a connector (``direction`` points away from the part);
- ``{"kind": "rpoint", "origin": [..], "direction": [..], "inner_diameter": 6.0}``
  a point a route passes through, along ``direction`` (a clip's ring axis).

``source`` is a reference (see ``core.reference_features``): a ``face`` (planar: its centre and outward
normal; cylindrical: the axis point at the face centre and the axis), a circular or straight ``edge``,
a ``vertex`` or a fixed ``point``. ``direction`` (optional) overrides the direction with a vector or a
reference (planar face / datum plane: its normal; straight edge or axis: its direction).
"""

from __future__ import annotations

import dataclasses
import math

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import (
    LINE_REF_TEXT,
    PLANE_REF_TEXT,
    POINT_REF_TEXT,
    resolve_line_ref,
    resolve_plane_ref,
    resolve_point_ref,
)
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.kernel import references as refs
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import list_edges, list_faces

__all__ = ["CPOINT", "RPOINT", "register_routing_features"]

CPOINT = "cpoint"
RPOINT = "rpoint"

Vec3 = tuple[float, float, float]

SOURCE_TEXT = (
    "位置來源（四選一）：{\"kind\": \"face\", \"selector\": <面選取器>}（平面取中心與外法向；圓柱面取軸線上的面中心與軸向）；"
    "{\"kind\": \"edge\", \"selector\": <邊選取器>}（圓形邊取圓心與法向；直線邊取中點與方向）；"
    "{\"kind\": \"vertex\", \"near\": [x, y, z]}；{\"kind\": \"point\", \"xyz\": [x, y, z]}"
)
DIRECTION_TEXT = (
    "方向（可省略；面與圓形邊會自動取法向）：[dx, dy, dz] 向量，或參照：平面（面／基準面）取法向、直線邊或基準軸取其方向。"
    "頂點與固定點沒有自動方向，省略時用 +Z"
)

_COMMON = {
    "source": {"type": "object", "description": SOURCE_TEXT},
    "direction": {"type": ["array", "object"], "description": DIRECTION_TEXT},
    "flip": {"type": "boolean", "default": False, "description": "true 時方向反向"},
}

_CPOINT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        **_COMMON,
        "pins": {
            "type": "array",
            "items": {"type": "string", "minLength": 1},
            "minItems": 1,
            "default": ["1"],
            "description": "這個連接點上的腳位名稱清單（例如 [\"1\", \"2\"]）；電線的從／至以腳位名稱指定",
        },
        "stub": {
            "type": "number",
            "minimum": 0,
            "default": 10,
            "description": "電線離開連接點時沿方向先直行的長度 (mm)",
        },
    },
    "required": ["source"],
    "additionalProperties": False,
}

_RPOINT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        **_COMMON,
        "inner_diameter": {
            "type": "number",
            "exclusiveMinimum": 0,
            "default": 6,
            "description": "線夾的內徑 (mm)；穿過的線束外徑不可大於它",
        },
    },
    "required": ["source"],
    "additionalProperties": False,
}


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def _with_defaults(ctx: BuildContext, schema: dict) -> BuildContext:
    try:
        applied = apply_defaults(dict(ctx.feature.params), schema)
        validate(applied, schema)
    except SchemaError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數不符合規格：{exc}") from None
    return ctx.with_feature(dataclasses.replace(ctx.feature, params=applied))


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(sum(c * c for c in v))
    if n < 1e-12:
        raise ValueError("零向量")
    return (v[0] / n, v[1] / n, v[2] / n)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _source_point(ctx: BuildContext, source: object) -> tuple[Vec3, Vec3 | None]:
    """(position, automatic direction or None) of a ``source`` reference."""
    if not isinstance(source, dict) or source.get("kind") not in ("face", "edge", "vertex", "point"):
        raise _fail(ctx, f"source 必須是參照物件（kind 為 face、edge、vertex 或 point），目前為 {source!r}")
    kind = source["kind"]
    shape = ctx.shape
    try:
        if kind in ("vertex", "point"):
            return resolve_point_ref(ctx, source, "source"), None
        if kind == "face":
            index = refs.resolve_face_reference(shape, source.get("selector"))
            info = list_faces(shape)[index]  # type: ignore[arg-type]
            if info.surface_type == "plane" and info.normal is not None:
                return info.center, _unit(info.normal)
            if info.surface_type in ("cylinder", "cone"):
                point, axis = refs.face_axis_line(shape, index)  # type: ignore[arg-type]
                t = _dot((info.center[0] - point[0], info.center[1] - point[1], info.center[2] - point[2]), axis)
                return (point[0] + axis[0] * t, point[1] + axis[1] * t, point[2] + axis[2] * t), axis
            raise _fail(ctx, f"source 的面類型「{info.surface_type}」不支援（只能是平面、圓柱面或圓錐面）")
        index = refs.resolve_edge_reference(shape, source.get("selector"))
        info_e = list_edges(shape)[index]  # type: ignore[arg-type]
        if info_e.curve_type == "line" and info_e.direction is not None:
            return info_e.center, _unit(info_e.direction)
        if info_e.curve_type == "circle":
            edge = shape.Edges()[index]  # type: ignore[union-attr]
            center, normal = edge.arcCenter(), edge.normal()
            return (center.x, center.y, center.z), _unit((normal.x, normal.y, normal.z))
        raise _fail(ctx, f"source 的邊類型「{info_e.curve_type}」不支援（只能是直線或圓形邊）")
    except StaleReferenceError as exc:
        raise _fail(ctx, f"source 失效：{exc}") from None


def _explicit_direction(ctx: BuildContext, value: object) -> Vec3:
    if isinstance(value, list):
        ok = len(value) == 3 and all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in value)
        if not ok:
            raise _fail(ctx, f"direction 向量必須是 3 個有限數值，目前為 {value!r}")
        try:
            return _unit((float(value[0]), float(value[1]), float(value[2])))
        except ValueError:
            raise _fail(ctx, "direction 向量不可為零") from None
    if not isinstance(value, dict):
        raise _fail(ctx, f"direction 必須是向量或參照，目前為 {value!r}")
    kind = value.get("kind")
    if kind in ("datum", "plane_feature") or (kind == "face" and "selector" in value):
        if kind == "face":
            try:
                index = refs.resolve_face_reference(ctx.shape, value.get("selector"))
                info = list_faces(ctx.shape)[index]  # type: ignore[arg-type]
            except StaleReferenceError as exc:
                raise _fail(ctx, f"direction 失效：{exc}") from None
            if info.normal is None:
                raise _fail(ctx, "direction 的面不是平面，沒有法向")
            return _unit(info.normal)
        frame = resolve_plane_ref(ctx, value, "direction")
        x, y = frame.x_dir, frame.y_dir
        return _unit((x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0]))
    if kind in ("edge", "axis_feature", "datum_axis"):
        return _unit(resolve_line_ref(ctx, value, "direction")[1])
    raise _fail(ctx, f"direction 的參照種類 {kind!r} 不支援（可用：平面、直線邊、基準軸）")


def _resolve(ctx: BuildContext) -> tuple[Vec3, Vec3]:
    params = ctx.feature.params
    origin, auto = _source_point(ctx, params["source"])
    if params.get("direction") is not None:
        direction = _explicit_direction(ctx, params["direction"])
    else:
        direction = auto if auto is not None else (0.0, 0.0, 1.0)
    if params["flip"]:
        direction = (-direction[0], -direction[1], -direction[2])
    return origin, direction


def _build_cpoint(ctx: BuildContext) -> dict:
    ctx = _with_defaults(ctx, _CPOINT_SCHEMA)
    pins = [p.strip() for p in ctx.feature.params["pins"]]
    if any(not p for p in pins):
        raise _fail(ctx, "腳位名稱不可為空白")
    if len(set(pins)) != len(pins):
        raise _fail(ctx, "同一個連接點的腳位名稱不可重複")
    origin, direction = _resolve(ctx)
    return {
        "kind": CPOINT,
        "origin": [float(c) for c in origin],
        "direction": [float(c) for c in direction],
        "pins": pins,
        "stub": float(ctx.feature.params["stub"]),
    }


def _build_rpoint(ctx: BuildContext) -> dict:
    ctx = _with_defaults(ctx, _RPOINT_SCHEMA)
    origin, direction = _resolve(ctx)
    return {
        "kind": RPOINT,
        "origin": [float(c) for c in origin],
        "direction": [float(c) for c in direction],
        "inner_diameter": float(ctx.feature.params["inner_diameter"]),
    }


_CPOINT_TYPE = FeatureType(
    name=CPOINT,
    label="連接點",
    schema=_CPOINT_SCHEMA,
    build=_build_cpoint,
    produces_geometry=False,
    description=(
        "連接點（CPoint，電氣佈線用）：標記接頭上電線進出的位置與方向，並列出腳位名稱。"
        "source 指定位置（面、邊、頂點或座標），方向預設取面的外法向；pins 是腳位名稱；"
        "stub 是電線離開接頭時先直行的長度。把零件做成接頭後，可在組合件中開始佈線。不產生實體。"
    ),
)
_RPOINT_TYPE = FeatureType(
    name=RPOINT,
    label="佈線點",
    schema=_RPOINT_SCHEMA,
    build=_build_rpoint,
    produces_geometry=False,
    description=(
        "佈線點（RPoint，電氣佈線用）：標記線夾這類零件上線束穿過的位置與方向（例如環形線夾的孔：選圓柱面，"
        "取軸線）。inner_diameter 是線夾內徑，線束外徑不可大於它。不產生實體。"
    ),
)

# the text constants stay importable for the property panel's hints
__all__ += ["DIRECTION_TEXT", "LINE_REF_TEXT", "PLANE_REF_TEXT", "POINT_REF_TEXT", "SOURCE_TEXT"]


def register_routing_features() -> None:
    """Register the routing feature types; idempotent."""
    register_feature_type(_CPOINT_TYPE, replace=True)
    register_feature_type(_RPOINT_TYPE, replace=True)
