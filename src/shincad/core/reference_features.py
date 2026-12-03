"""Reference geometry feature types: ``ref_plane`` (基準面) and ``ref_axis`` (基準軸).

Both record data only (``produces_geometry=False``); their build returns the
resolved geometry, which later features read through
``BuildContext.upstream_resolved``:

- reference plane: ``{"kind": "plane", "origin": [..], "x_dir": [..], "y_dir": [..]}``
- reference axis:  ``{"kind": "axis", "origin": [..], "direction": [..]}``

References to other geometry are plain JSON dicts (never raw face/edge
indices, which change on rebuild):

- plane references: ``{"kind": "datum", "name": "top"|"front"|"right"}``,
  ``{"kind": "face", "selector": <face selector spec>}`` (planar face of the
  solid built before this feature) or ``{"kind": "plane_feature", "feature": id}``;
- line references: ``{"kind": "edge", "selector": <edge selector spec>}``,
  ``{"kind": "axis_feature", "feature": id}`` or ``{"kind": "datum_axis", "name": "x"|"y"|"z"}``;
- point references: ``{"kind": "vertex", "near": [x, y, z]}`` or ``{"kind": "point", "xyz": [x, y, z]}``.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.kernel import references as refs
from shincad.kernel.references import PlaneFrame, StaleReferenceError

__all__ = [
    "describe_reference",
    "register_reference_features",
    "resolve_line_ref",
    "resolve_plane_ref",
    "resolve_point_ref",
]

Vec3 = tuple[float, float, float]

REF_PLANE = "ref_plane"
REF_AXIS = "ref_axis"

_AXIS_DIRS: dict[str, Vec3] = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}

PLANE_REF_TEXT = (
    "平面參照（三選一）：{\"kind\": \"datum\", \"name\": \"top\"|\"front\"|\"right\"}（標準基準面）；"
    "{\"kind\": \"face\", \"selector\": <面選取器>}（本特徵之前的實體上的平面，用幾何選取器指定，"
    "例如頂面 {\"filters\": [{\"side\": \"top\"}]}）；"
    "{\"kind\": \"plane_feature\", \"feature\": <基準面特徵 id>}"
)
LINE_REF_TEXT = (
    "直線參照（三選一）：{\"kind\": \"edge\", \"selector\": <邊選取器>}（直線邊）；"
    "{\"kind\": \"axis_feature\", \"feature\": <基準軸特徵 id>}；"
    "{\"kind\": \"datum_axis\", \"name\": \"x\"|\"y\"|\"z\"}（世界座標軸）"
)
POINT_REF_TEXT = (
    "點參照（二選一）：{\"kind\": \"vertex\", \"near\": [x, y, z]}（最靠近該座標的實體頂點）；"
    "{\"kind\": \"point\", \"xyz\": [x, y, z]}（固定座標）"
)

_NUMBER = {"type": ["number", "string"]}

PLANE_MODES = ("offset", "angle")

_REF_PLANE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "mode": {
            "type": "string",
            "enum": list(PLANE_MODES),
            "default": "offset",
            "description": (
                "建立方式：offset＝從 base 沿法向偏移 offset (mm)；"
                "angle＝繞 axis 這條直線把 base 轉 angle 度（axis 要與 base 平行或在 base 上）"
            ),
        },
        "base": {"type": "object", "description": "基準平面，" + PLANE_REF_TEXT},
        "offset": {
            **_NUMBER,
            "description": "mode=offset 的偏移距離 (mm)，正數，沿基準平面的法向；數值或引用零件參數的運算式字串",
        },
        "axis": {"type": "object", "description": "mode=angle 的旋轉軸，" + LINE_REF_TEXT},
        "angle": {
            **_NUMBER,
            "description": "mode=angle 的角度（度），繞 axis 的右手方向為正；數值或運算式字串",
        },
        "flip": {"type": "boolean", "default": False, "description": "true 時朝相反方向（偏移改朝法向反側，角度取負）"},
    },
    "required": ["base"],
    "additionalProperties": False,
}

AXIS_MODES = ("edge", "points", "surface", "planes")

_REF_AXIS_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "mode": {
            "type": "string",
            "enum": list(AXIS_MODES),
            "description": (
                "建立方式：edge＝沿一條直線邊（需要 edge）；points＝通過兩點（需要 points）；"
                "surface＝圓柱面或圓錐面的軸線（需要 face）；planes＝兩個平面的交線（需要 planes）"
            ),
        },
        "edge": {"type": "object", "description": "mode=edge 的直線邊，" + LINE_REF_TEXT},
        "points": {
            "type": "array",
            "items": {"type": "object"},
            "minItems": 2,
            "maxItems": 2,
            "description": "mode=points 的兩個點，依序為起點與終點；" + POINT_REF_TEXT,
        },
        "face": {
            "type": "object",
            "description": (
                "mode=surface 的圓柱面或圓錐面：{\"kind\": \"face\", \"selector\": <面選取器>}，"
                "例如 {\"filters\": [{\"type\": \"cylinder\"}], \"pick\": \"largest\"}"
            ),
        },
        "planes": {
            "type": "array",
            "items": {"type": "object"},
            "minItems": 2,
            "maxItems": 2,
            "description": "mode=planes 的兩個平面（不可平行），每個是" + PLANE_REF_TEXT,
        },
    },
    "required": ["mode"],
    "additionalProperties": False,
}

_MODE_KEYS = {"edge": "edge", "points": "points", "surface": "face", "planes": "planes"}


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def _check_ref(ctx: BuildContext, ref: object, kinds: tuple[str, ...], what: str) -> dict:
    if not isinstance(ref, dict) or ref.get("kind") not in kinds:
        allowed = "、".join(kinds)
        raise _fail(ctx, f"{what}必須是參照物件，kind 為 {allowed} 其中之一，目前為 {ref!r}")
    return ref


def _vec(value: object, what: str, ctx: BuildContext) -> Vec3:
    ok = (
        isinstance(value, (list, tuple))
        and len(value) == 3
        and all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in value)
    )
    if not ok:
        raise _fail(ctx, f"{what}必須是 3 個有限數值 [x, y, z]，目前為 {value!r}")
    return (float(value[0]), float(value[1]), float(value[2]))  # type: ignore[index]


def _frame_from_resolved(data: dict) -> PlaneFrame:
    return PlaneFrame(tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))  # type: ignore[arg-type]


def resolve_plane_ref(ctx: BuildContext, ref: object, what: str = "平面參照") -> PlaneFrame:
    """Frame of a plane reference (see the module docstring); FeatureError when it fails."""
    ref = _check_ref(ctx, ref, ("datum", "face", "plane_feature", "asm_face"), what)
    kind = ref["kind"]
    try:
        if kind == "asm_face":  # a face of another component of the assembly; its frame is kept up to date by the assembly
            frame = ref.get("frame")
            try:
                return PlaneFrame(tuple(frame["origin"]), tuple(frame["x_dir"]), tuple(frame["y_dir"]))  # type: ignore[index,arg-type]
            except (KeyError, TypeError):
                raise _fail(ctx, f"{what}（其他零組件的面）沒有位置資料") from None
        if kind == "datum":
            return refs.standard_plane_frame(ref.get("name"))
        if kind == "face":
            index = refs.resolve_face_reference(ctx.shape, ref.get("selector"))
            return refs.face_plane_frame(ctx.shape, index)
        feature_id = ref.get("feature")
        if not isinstance(feature_id, str):
            raise _fail(ctx, f"{what}缺少 feature（基準面特徵 id）")
        record = ctx.upstream_feature(feature_id)
        if record.type != REF_PLANE:
            raise _fail(ctx, f"{what}指向的特徵 {record.name!r} 不是基準面")
        return _frame_from_resolved(ctx.upstream_resolved(feature_id))
    except StaleReferenceError as exc:
        raise _fail(ctx, f"{what}失效：{exc}") from None


def resolve_line_ref(ctx: BuildContext, ref: object, what: str = "直線參照") -> tuple[Vec3, Vec3]:
    """(point, unit direction) of a line reference."""
    ref = _check_ref(ctx, ref, ("edge", "axis_feature", "datum_axis"), what)
    kind = ref["kind"]
    try:
        if kind == "datum_axis":
            name = ref.get("name")
            if name not in _AXIS_DIRS:
                raise _fail(ctx, f"{what}的 name 必須是 x、y 或 z")
            return (0.0, 0.0, 0.0), _AXIS_DIRS[name]
        if kind == "edge":
            index = refs.resolve_edge_reference(ctx.shape, ref.get("selector"))
            return refs.edge_line(ctx.shape, index)
        feature_id = ref.get("feature")
        if not isinstance(feature_id, str):
            raise _fail(ctx, f"{what}缺少 feature（基準軸特徵 id）")
        record = ctx.upstream_feature(feature_id)
        if record.type != REF_AXIS:
            raise _fail(ctx, f"{what}指向的特徵 {record.name!r} 不是基準軸")
        data = ctx.upstream_resolved(feature_id)
        return tuple(data["origin"]), tuple(data["direction"])  # type: ignore[return-value]
    except StaleReferenceError as exc:
        raise _fail(ctx, f"{what}失效：{exc}") from None


def resolve_point_ref(ctx: BuildContext, ref: object, what: str = "點參照") -> Vec3:
    """Position of a point reference."""
    ref = _check_ref(ctx, ref, ("vertex", "point"), what)
    if ref["kind"] == "point":
        return _vec(ref.get("xyz"), f"{what}的 xyz", ctx)
    try:
        index = refs.resolve_vertex_reference(ctx.shape, ref)
    except StaleReferenceError as exc:
        raise _fail(ctx, f"{what}失效：{exc}") from None
    vertex = ctx.shape.Vertices()[index]  # type: ignore[union-attr]
    return (float(vertex.X), float(vertex.Y), float(vertex.Z))


def _with_defaults(ctx: BuildContext, schema: dict) -> BuildContext:
    try:
        applied = apply_defaults(dict(ctx.feature.params), schema)
        validate(applied, schema)
    except SchemaError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數不符合規格：{exc}") from None
    import dataclasses

    return ctx.with_feature(dataclasses.replace(ctx.feature, params=applied))


def _list(v: Vec3) -> list[float]:
    return [float(c) for c in v]


def _build_ref_plane(ctx: BuildContext) -> dict:
    ctx = _with_defaults(ctx, _REF_PLANE_SCHEMA)
    params = ctx.feature.params
    base = resolve_plane_ref(ctx, params["base"], "參數 base")
    sign = -1.0 if params["flip"] else 1.0
    if params["mode"] == "offset":
        if "offset" not in params:
            raise _fail(ctx, "mode 為 offset 時必須提供 offset")
        frame = refs.offset_frame(base, sign * ctx.positive("offset"))
    else:
        for key in ("axis", "angle"):
            if key not in params:
                raise _fail(ctx, f"mode 為 angle 時必須提供 {key}")
        point, direction = resolve_line_ref(ctx, params["axis"], "參數 axis")
        try:
            frame = refs.rotate_frame_about_line(base, point, direction, sign * ctx.num("angle"))
        except StaleReferenceError as exc:
            raise _fail(ctx, str(exc)) from None
    return {
        "kind": "plane",
        "origin": _list(frame.origin),
        "x_dir": _list(frame.x_dir),
        "y_dir": _list(frame.y_dir),
    }


def _build_ref_axis(ctx: BuildContext) -> dict:
    ctx = _with_defaults(ctx, _REF_AXIS_SCHEMA)
    params = ctx.feature.params
    mode = params["mode"]
    key = _MODE_KEYS[mode]
    if key not in params:
        raise _fail(ctx, f"mode 為 {mode} 時必須提供 {key}")
    if mode == "edge":
        point, direction = resolve_line_ref(ctx, params["edge"], "參數 edge")
    elif mode == "points":
        pair = params["points"]
        a = resolve_point_ref(ctx, pair[0], "points[0]")
        b = resolve_point_ref(ctx, pair[1], "points[1]")
        delta = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        length = math.sqrt(sum(c * c for c in delta))
        if length < 1e-9:
            raise _fail(ctx, "兩個點重合，無法決定軸線方向")
        point, direction = a, (delta[0] / length, delta[1] / length, delta[2] / length)
    elif mode == "surface":
        ref = _check_ref(ctx, params["face"], ("face",), "參數 face")
        try:
            index = refs.resolve_face_reference(ctx.shape, ref.get("selector"))
            point, direction = refs.face_axis_line(ctx.shape, index)
        except StaleReferenceError as exc:
            raise _fail(ctx, f"參數 face 失效：{exc}") from None
    else:
        a = resolve_plane_ref(ctx, params["planes"][0], "planes[0]")
        b = resolve_plane_ref(ctx, params["planes"][1], "planes[1]")
        try:
            point, direction = refs.plane_intersection_line(a, b)
        except StaleReferenceError as exc:
            raise _fail(ctx, str(exc)) from None
    return {"kind": "axis", "origin": _list(point), "direction": _list(direction)}


# ---------------------------------------------------------------------------
# display text
# ---------------------------------------------------------------------------

DATUM_PLANE_LABELS = {"top": "上視基準面", "front": "前視基準面", "right": "右視基準面"}


def _direction_text(direction: object) -> str:
    try:
        d = [float(c) for c in direction]  # type: ignore[union-attr]
    except (TypeError, ValueError):
        return ""
    best = max(range(3), key=lambda i: abs(d[i]))
    if abs(d[best]) > 0.999:
        return f"{'+' if d[best] > 0 else '-'}{'XYZ'[best]}"
    return "(" + ", ".join(f"{c:.2f}" for c in d) + ")"


def describe_reference(ref: object, feature_name: Callable[[str], str] | None = None) -> str:
    """Short zh-TW text for a reference (for the property panel's selection boxes)."""
    if not isinstance(ref, dict):
        return "（未選取）"
    kind = ref.get("kind")
    name_of = feature_name or (lambda feature_id: feature_id)
    if kind == "datum":
        return DATUM_PLANE_LABELS.get(ref.get("name"), str(ref.get("name")))
    if kind == "datum_axis":
        return f"{str(ref.get('name')).upper()} 軸"
    if kind in ("plane_feature", "axis_feature", "sketch", "feature"):
        return name_of(str(ref.get("feature")))
    if kind == "sketch_line":
        return f"草圖中的線 {ref.get('line')}"
    if kind in ("face", "edge"):
        label = "面" if kind == "face" else "邊"
        selector = ref.get("selector")
        detail = ""
        if isinstance(selector, dict):
            for item in selector.get("filters", []):
                if "normal" in item:
                    detail = f"法向 {_direction_text(item['normal'].get('dir'))}"
                elif "axis_parallel" in item:
                    detail = f"軸向 {_direction_text(item['axis_parallel'].get('dir'))}"
                elif "direction" in item:
                    detail = f"方向 {_direction_text(item['direction'].get('dir'))}"
            if not detail and selector.get("filters"):
                detail = str(next(iter(selector["filters"][0].values())))
        return f"{label}（{detail}）" if detail else label
    if kind == "asm_face":
        state = "（已鎖定）" if ref.get("locked") else "（已中斷）" if ref.get("broken") or ref.get("detached") else ""
        return f"零組件「{ref.get('component_name') or ref.get('component')}」的面{state}"
    if kind in ("vertex", "point"):
        xyz = ref.get("near") if kind == "vertex" else ref.get("xyz")
        try:
            text = ", ".join(f"{float(c):g}" for c in xyz)  # type: ignore[union-attr]
        except (TypeError, ValueError):
            text = "?"
        return f"點（{text}）"
    return "（未知的參照）"


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_REF_PLANE_TYPE = FeatureType(
    name=REF_PLANE,
    label="基準面",
    schema=_REF_PLANE_SCHEMA,
    build=_build_ref_plane,
    produces_geometry=False,
    description=(
        "基準面（參考幾何）：從標準基準面、實體的平面或另一個基準面往法向偏移 offset (mm)，"
        "或繞一條直線（邊或基準軸）轉 angle 度；flip 反向。"
        "不產生實體；之後的草圖可以建立在它上面（草圖的 face_ref 填 plane_feature 參照），"
        "其他基準面或基準軸也可以引用。"
    ),
)

_REF_AXIS_TYPE = FeatureType(
    name=REF_AXIS,
    label="基準軸",
    schema=_REF_AXIS_SCHEMA,
    build=_build_ref_axis,
    produces_geometry=False,
    description=(
        "基準軸（參考幾何）：mode 指定來源——直線邊、兩點、圓柱／圓錐面的軸線或兩平面的交線。"
        "不產生實體，可供後續特徵（例如旋轉、環狀陣列）引用。"
    ),
)


def register_reference_features() -> None:
    """Register the reference geometry feature types; idempotent."""
    register_feature_type(_REF_PLANE_TYPE, replace=True)
    register_feature_type(_REF_AXIS_TYPE, replace=True)
