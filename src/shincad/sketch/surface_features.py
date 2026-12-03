"""Sketch-based surface feature types (曲面): extruded / revolved / swept / lofted / planar surface and trim.

Profiles are the curves of earlier ``sketch`` features, open or closed (an open profile gives an open surface, a
closed one a tube that :mod:`shincad.core.surface_features` can knit or cap). Every surface feature adds surface
bodies to the part; solids are left alone. See :mod:`shincad.kernel.surfaces`.
"""

from __future__ import annotations

import cadquery

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import resolve_plane_ref
from shincad.core.surface_features import SURFACE_LIST_TEXT, assemble, resolve_surface_targets
from shincad.kernel import references as refs
from shincad.kernel import surfaces as surf
from shincad.kernel import sweep as sweep_ops
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.sketch.features import (
    _SKETCH_FEATURE_TYPE,
    _apply_schema,
    _extrude_direction,
    _sketch_axis,
    _upstream_sketch,
    _upstream_sketch_model,
)
from shincad.sketch.profiles import sketch_to_faces, sketch_to_wire

__all__ = ["register_sketch_surface_features"]

EXTRUDED_SURFACE = "extruded_surface"
REVOLVED_SURFACE = "revolved_surface"
SWEPT_SURFACE = "swept_surface"
LOFTED_SURFACE = "lofted_surface"
PLANAR_SURFACE = "planar_surface"
TRIM_SURFACE = "trim_surface"

_NUMBER = {"type": ["number", "string"]}
_SKETCH_ID = {"type": "string"}
_POSITIVE_TEXT = "數值（mm）或引用零件參數的運算式字串，必須為正"


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


# ---------------------------------------------------------------------------
# sketches -> curves
# ---------------------------------------------------------------------------


def _record(ctx: BuildContext, key: str, sketch_id: object):  # type: ignore[no-untyped-def]
    if not isinstance(sketch_id, str):
        raise _fail(ctx, f"參數 {key!r} 必須是草圖特徵 id，目前為 {sketch_id!r}")
    record = ctx.upstream_feature(sketch_id)
    if record.type != _SKETCH_FEATURE_TYPE:
        raise _fail(ctx, f"參數 {key!r}（值 {sketch_id!r}）指向特徵 {record.name!r}（型別 {record.type}），不是草圖特徵")
    return record


def _model(ctx: BuildContext, record):  # type: ignore[no-untyped-def]
    try:
        return _upstream_sketch_model(ctx, record)
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"上游草圖 {record.name!r} 資料無法解析：{exc}") from None


def profile_wires(ctx: BuildContext, record) -> list[cadquery.Wire]:  # type: ignore[no-untyped-def]
    """The curves of a sketch: its one chain of lines / arcs / splines, else the loops of its closed profiles."""
    sketch = _model(ctx, record)
    try:
        return [sketch_to_wire(sketch)]
    except Exception as chain_error:  # noqa: BLE001  (more than one chain: use the closed profiles)
        try:
            faces = sketch_to_faces(sketch)
        except Exception:  # noqa: BLE001
            raise _fail(ctx, f"草圖 {record.name!r} 沒有可用的曲線：{chain_error}") from None
        wires = [w for face in faces for w in (face.outerWire(), *face.innerWires())]
        if not wires:
            raise _fail(ctx, f"草圖 {record.name!r} 沒有可用的曲線") from None
        return wires


def _surface_params(ctx: BuildContext, schema: dict) -> BuildContext:
    return _apply_schema(ctx, schema)


def _added(ctx: BuildContext, pieces: list[cadquery.Shape]) -> cadquery.Shape:
    return assemble(ctx, surfaces=[*surf.surface_bodies(ctx.shape), *pieces])


def _kernel(ctx: BuildContext, action, what: str):  # type: ignore[no-untyped-def]
    try:
        return action()
    except KernelError as exc:
        raise _fail(ctx, f"{what}失敗：{exc}") from None


# ---------------------------------------------------------------------------
# extruded surface
# ---------------------------------------------------------------------------

_EXTRUDE_ENDS = ("blind", "symmetric", "two_sided")

_EXTRUDED_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {**_SKETCH_ID, "description": "輪廓草圖特徵 id（必須排在本特徵之前）；開放或封閉的曲線都可以，沒有封閉也沒關係"},
        "end": {
            "type": "string",
            "enum": list(_EXTRUDE_ENDS),
            "default": "blind",
            "description": "blind＝單向 depth；symmetric＝兩側對稱（總長 depth）；two_sided＝兩側不同（depth 與 depth2）",
        },
        "depth": {**_NUMBER, "description": "深度（mm）；" + _POSITIVE_TEXT},
        "depth2": {**_NUMBER, "description": "end=two_sided 的反向深度（mm）；" + _POSITIVE_TEXT},
        "reverse": {"type": "boolean", "default": False, "description": "true 時往草圖法向的反方向伸長"},
        "direction_ref": {
            "type": "object",
            "description": "選填：拉伸方向參照（直線邊、基準軸或平面法向）；省略＝草圖法向",
        },
    },
    "required": ["sketch", "depth"],
    "additionalProperties": False,
}


def _build_extruded(ctx: BuildContext) -> cadquery.Shape:
    ctx = _surface_params(ctx, _EXTRUDED_SCHEMA)
    params = ctx.feature.params
    end = ctx.choice("end", _EXTRUDE_ENDS, "blind")
    record = _upstream_sketch(ctx)
    wires = profile_wires(ctx, record)
    normal = _model(ctx, record).plane.normal
    direction = _extrude_direction(ctx, normal)
    if abs(sum(a * b for a, b in zip(direction, normal))) < 1e-6:
        raise _fail(ctx, "拉伸方向與草圖平面平行，無法拉伸")
    if params["reverse"]:
        direction = tuple(-c for c in direction)  # type: ignore[assignment]
    depth = ctx.positive("depth")
    forward, back = depth, 0.0
    if end == "symmetric":
        forward = back = depth / 2.0
    elif end == "two_sided":
        if "depth2" not in params:
            raise _fail(ctx, "end 為 two_sided 時必須提供 depth2")
        back = ctx.positive("depth2")
    made = _kernel(ctx, lambda: surf.extrude_surface(wires, direction, forward, back), "伸長曲面")
    return _added(ctx, made)


# ---------------------------------------------------------------------------
# revolved surface
# ---------------------------------------------------------------------------

_REVOLVE_DIRECTIONS = ("one_way", "mid_plane", "two_way")

_REVOLVED_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {**_SKETCH_ID, "description": "輪廓草圖特徵 id（開放或封閉的曲線都可以）"},
        "axis": {
            "type": "object",
            "description": (
                "選填：旋轉軸。{\"kind\": \"sketch_line\", \"line\": <草圖內的線圖元 id>}（中心線／建構線）或直線參照"
                "（直線邊、基準軸）；省略＝草圖中唯一的一條建構線"
            ),
        },
        "angle": {**_NUMBER, "default": 360, "description": "旋轉角度（度，0～360）；數值或參數運算式"},
        "direction": {
            "type": "string",
            "enum": list(_REVOLVE_DIRECTIONS),
            "default": "one_way",
            "description": "one_way＝單向；mid_plane＝以草圖平面為中間各轉一半；two_way＝正向 angle、反向 angle2",
        },
        "angle2": {**_NUMBER, "description": "direction=two_way 的反向角度（度）"},
        "reverse": {"type": "boolean", "default": False, "description": "true 時旋轉方向反轉"},
    },
    "required": ["sketch"],
    "additionalProperties": False,
}


def _build_revolved(ctx: BuildContext) -> cadquery.Shape:
    ctx = _surface_params(ctx, _REVOLVED_SCHEMA)
    params = ctx.feature.params
    direction = ctx.choice("direction", _REVOLVE_DIRECTIONS, "one_way")
    angle = ctx.num("angle", 360.0)
    if not 0.0 < angle <= 360.0:
        raise _fail(ctx, f"旋轉角度必須在 0 到 360 度之間（不含 0），目前為 {angle:g}")
    forward, back = angle, 0.0
    if direction == "mid_plane":
        forward = back = angle / 2.0
    elif direction == "two_way":
        if "angle2" not in params:
            raise _fail(ctx, "direction 為 two_way 時必須提供 angle2")
        back = ctx.positive("angle2")
        if angle + back > 360.0 + 1e-9:
            raise _fail(ctx, f"兩個方向的角度合計不可超過 360 度（目前 {angle + back:g}）")
    record = _upstream_sketch(ctx)
    sketch = _model(ctx, record)
    point, axis_dir = _sketch_axis(ctx, sketch)
    if params["reverse"]:
        axis_dir = tuple(-c for c in axis_dir)  # type: ignore[assignment]
    wires = profile_wires(ctx, record)
    made = _kernel(ctx, lambda: surf.revolve_surface(wires, point, axis_dir, forward, back), "旋轉曲面")
    return _added(ctx, made)


# ---------------------------------------------------------------------------
# swept surface
# ---------------------------------------------------------------------------

_SWEEP_ORIENTATIONS = ("follow_path", "keep_normal")

_SWEPT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "profile": {
            **_SKETCH_ID,
            "description": "輪廓草圖特徵 id（開放或封閉的曲線）；路徑的一個端點必須落在輪廓所在的平面上",
        },
        "path": {**_SKETCH_ID, "description": "路徑草圖特徵 id：一條不分岔的連續曲線（可開放可封閉，可在另一個平面）"},
        "orientation": {
            "type": "string",
            "enum": list(_SWEEP_ORIENTATIONS),
            "default": "follow_path",
            "description": "follow_path＝輪廓沿路徑轉向（預設）；keep_normal＝輪廓保持與起點平行",
        },
        "transition": {
            "type": "string",
            "enum": ["right", "round"],
            "default": "right",
            "description": "路徑有尖角時的轉角：right＝尖角；round＝圓角",
        },
    },
    "required": ["profile", "path"],
    "additionalProperties": False,
}


def _path_wire(ctx: BuildContext, record) -> cadquery.Wire:  # type: ignore[no-untyped-def]
    try:
        if record.type == "sketch3d":
            from shincad.sketch3d.model import Sketch3D
            from shincad.sketch3d.wire import sketch3d_to_wire

            return sketch3d_to_wire(Sketch3D.from_dict(record.params["sketch"]))
        return sketch_to_wire(_model(ctx, record))
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"路徑草圖 {record.name!r} 無法使用：{exc}") from None


def _build_swept(ctx: BuildContext) -> cadquery.Shape:
    ctx = _surface_params(ctx, _SWEPT_SCHEMA)
    params = ctx.feature.params
    profile_record = _record(ctx, "profile", params["profile"])
    path_id = params["path"]
    if not isinstance(path_id, str):
        raise _fail(ctx, f"參數 'path' 必須是草圖特徵 id，目前為 {path_id!r}")
    path_record = ctx.upstream_feature(path_id)
    if path_record.type not in (_SKETCH_FEATURE_TYPE, "sketch3d"):
        raise _fail(ctx, f"參數 'path'（值 {path_id!r}）指向特徵 {path_record.name!r}，不是草圖特徵")
    if path_record.id == profile_record.id:
        raise _fail(ctx, "輪廓與路徑不能是同一個草圖")
    wires = profile_wires(ctx, profile_record)
    path = _path_wire(ctx, path_record)
    plane = _model(ctx, profile_record).plane
    keep_normal = ctx.choice("orientation", _SWEEP_ORIENTATIONS, "follow_path") == "keep_normal"
    round_corners = ctx.choice("transition", ("right", "round"), "right") == "round"

    def run() -> list[cadquery.Shape]:
        oriented = sweep_ops.orient_path(path, plane.origin, plane.normal)
        return surf.sweep_surface(wires, oriented, keep_normal, (plane.origin, plane.normal), round_corners)

    return _added(ctx, _kernel(ctx, run, "掃出曲面"))


# ---------------------------------------------------------------------------
# lofted surface
# ---------------------------------------------------------------------------

_LOFTED_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "profiles": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 2,
            "description": "依序通過的輪廓草圖特徵 id（兩個以上，各在不同平面；每個草圖是一條開放或封閉的連續曲線，全部開放或全部封閉）",
        },
        "ruled": {"type": "boolean", "default": False, "description": "true＝相鄰輪廓之間用直線連接（直紋）"},
    },
    "required": ["profiles"],
    "additionalProperties": False,
}


def _build_lofted(ctx: BuildContext) -> cadquery.Shape:
    ctx = _surface_params(ctx, _LOFTED_SCHEMA)
    ids = ctx.feature.params["profiles"]
    if len(set(ids)) != len(ids):
        raise _fail(ctx, "同一個草圖不能在 profiles 中出現兩次")
    wires: list[cadquery.Wire] = []
    for position, sketch_id in enumerate(ids, start=1):
        record = _record(ctx, "profiles", sketch_id)
        found = profile_wires(ctx, record)
        if len(found) != 1:
            raise _fail(ctx, f"第 {position} 個輪廓草圖 {record.name!r} 有 {len(found)} 條曲線，疊層拉伸曲面每個草圖需要剛好一條")
        wires.append(found[0])
    made = _kernel(ctx, lambda: surf.loft_surface(wires, bool(ctx.feature.params["ruled"])), "疊層拉伸曲面")
    return _added(ctx, made)


# ---------------------------------------------------------------------------
# planar surface
# ---------------------------------------------------------------------------

_PLANAR_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {**_SKETCH_ID, "description": "封閉輪廓的草圖特徵 id（每個封閉輪廓長出一個平坦曲面，內部的輪廓成為孔）；與 edges 二選一"},
        "edges": {
            "type": "array",
            "items": {"type": "object"},
            "description": "或選取一圈封閉且共平面的邊，每筆 {\"kind\": \"edge\", \"selector\": <邊選取器>}",
        },
    },
    "additionalProperties": False,
}


def _build_planar(ctx: BuildContext) -> cadquery.Shape:
    ctx = _surface_params(ctx, _PLANAR_SCHEMA)
    params = ctx.feature.params
    faces: list[cadquery.Face] = []
    if params.get("sketch"):
        record = _record(ctx, "sketch", params["sketch"])
        try:
            faces = sketch_to_faces(_model(ctx, record))
        except FeatureError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _fail(ctx, f"草圖 {record.name!r} 沒有可用的封閉輪廓：{exc}") from None
        if not faces:
            raise _fail(ctx, f"草圖 {record.name!r} 沒有封閉輪廓")
    elif params.get("edges"):
        from shincad.core.solid_features import _resolve_refs

        indices = _resolve_refs(ctx, "edges", "edge")
        edges = [ctx.shape.Edges()[i] for i in indices]  # type: ignore[union-attr]
        try:
            wire = cadquery.Wire.assembleEdges(edges)
            if not wire.IsClosed():
                raise ValueError("邊沒有圍成封閉的迴圈")
            faces = [cadquery.Face.makeFromWires(wire)]
        except Exception as exc:  # noqa: BLE001
            raise _fail(ctx, f"所選的邊無法圍成平面：{exc}") from None
    else:
        raise _fail(ctx, "請選取封閉輪廓的草圖，或一圈封閉共平面的邊")
    return _added(ctx, [f.copy() for f in faces])


# ---------------------------------------------------------------------------
# trim surface
# ---------------------------------------------------------------------------

_TRIM_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "mode": {
            "type": "string",
            "enum": ["standard", "mutual"],
            "default": "standard",
            "description": "standard＝用 tool（草圖、平面或曲面）修剪 surfaces；mutual＝surfaces（至少兩個）彼此互相修剪",
        },
        "tool": {
            "type": "object",
            "description": (
                "standard 的修剪工具（三選一）：平面 {\"kind\": \"datum\", \"name\": \"top\"|\"front\"|\"right\"}（基準面）、"
                "{\"kind\": \"face\", \"selector\": <面選取器>}（實體的平面）、{\"kind\": \"plane_feature\", \"feature\": <基準面特徵 id>}；"
                "曲面實體 {\"kind\": \"surface\", \"center\": [x, y, z], \"area\": 面積}；"
                "草圖 {\"kind\": \"sketch\", \"feature\": <草圖特徵 id>}（沿草圖法向貫穿一切的曲面，封閉草圖的正側是輪廓外面）"
            ),
        },
        "surfaces": {
            "type": "array",
            "items": {"type": "object"},
            "description": (
                "要修剪的曲面實體（standard 省略＝除了工具之外的所有曲面；mutual 必填、至少兩個）。" + SURFACE_LIST_TEXT
            ),
        },
        "keep": {
            "type": "string",
            "enum": ["positive", "negative"],
            "default": "positive",
            "description": "保留工具的哪一側：positive＝工具法向所指的那一側（平面＝基準面法向）、negative＝另一側；mutual 時是相對於其他曲面",
        },
        "pieces": {
            "type": "array",
            "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "description": "選填：用曲面上的點 [x, y, z] 指定要保留／移除的區塊（點落在哪一側，那一側的所有區塊就算被選到）；有給時取代 keep",
        },
        "pieces_mode": {
            "type": "string",
            "enum": ["keep", "remove"],
            "default": "keep",
            "description": "pieces 指定的區塊是要保留（keep）還是移除（remove）",
        },
    },
    "additionalProperties": False,
}


def _tool_from_ref(ctx: BuildContext, ref: object, around: list[cadquery.Shape], exclude: list[int]) -> surf.Tool:
    """The trim tool a reference stands for (``exclude`` collects the index of a surface body used as the tool)."""
    if not isinstance(ref, dict):
        raise _fail(ctx, "請選取修剪工具（草圖、平面或曲面）")
    kind = ref.get("kind")
    if kind == "surface":
        try:
            index = surf.resolve_surface_reference(ctx.shape, ref)
        except StaleReferenceError as exc:
            raise _fail(ctx, f"修剪工具的曲面失效：{exc}") from None
        exclude.append(index)
        return surf.faces_tool(surf.surface_bodies(ctx.shape)[index].Faces())
    if kind == "sketch":
        record = _record(ctx, "tool", ref.get("feature"))
        wires = profile_wires(ctx, record)
        plane = _model(ctx, record).plane
        return _kernel(ctx, lambda: surf.sketch_tool(wires, plane.normal, around), "建立草圖修剪工具")
    if kind == "face":
        try:
            index = refs.resolve_face_reference(ctx.shape, ref.get("selector"))
        except StaleReferenceError as exc:
            raise _fail(ctx, f"修剪工具的面失效：{exc}") from None
        face = ctx.shape.Faces()[index]  # type: ignore[union-attr]
        if face.geomType() != "PLANE":
            return surf.faces_tool([face])
    if kind in ("datum", "face", "plane_feature"):
        frame = resolve_plane_ref(ctx, ref, "修剪工具")
        return surf.plane_tool(frame.origin, frame.normal, around)
    raise _fail(ctx, f"修剪工具的 kind 必須是 sketch、surface、datum、face 或 plane_feature，目前為 {kind!r}")


def _build_trim(ctx: BuildContext) -> cadquery.Shape:
    ctx = _surface_params(ctx, _TRIM_SCHEMA)
    params = ctx.feature.params
    mode = ctx.choice("mode", ("standard", "mutual"), "standard")
    keep = ctx.choice("keep", ("positive", "negative"), "positive")
    points = [tuple(float(c) for c in p) for p in params.get("pieces") or []]
    points_mode = ctx.choice("pieces_mode", ("keep", "remove"), "keep")
    bodies = surf.surface_bodies(ctx.shape)
    if not bodies:
        raise _fail(ctx, "目前沒有任何曲面實體可修剪")
    if mode == "mutual":
        chosen = resolve_surface_targets(ctx, "surfaces", default_all=False, minimum=2)
        trimmed = _kernel(
            ctx, lambda: surf.trim_mutual([bodies[i] for i in chosen], keep, points or None, points_mode), "相互修剪"
        )
    else:
        exclude: list[int] = []
        tool = _tool_from_ref(ctx, params.get("tool"), bodies, exclude)
        if params.get("surfaces"):
            chosen = resolve_surface_targets(ctx, "surfaces", default_all=False)
        else:
            chosen = [i for i in range(len(bodies)) if i not in exclude]
        chosen = [i for i in chosen if i not in exclude]
        if not chosen:
            raise _fail(ctx, "沒有可修剪的曲面（修剪工具本身不會被修剪）")
        trimmed = _kernel(
            ctx, lambda: surf.trim_standard([bodies[i] for i in chosen], tool, keep, points or None, points_mode), "修剪曲面"
        )
    rest = [b for i, b in enumerate(bodies) if i not in chosen]
    return assemble(ctx, surfaces=[*rest, *trimmed])


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_TYPES = (
    FeatureType(
        name=EXTRUDED_SURFACE,
        label="伸長曲面",
        schema=_EXTRUDED_SCHEMA,
        build=_build_extruded,
        surface_aware=True,
        description=(
            "伸長曲面：把 sketch 草圖的曲線（開放或封閉皆可）沿草圖法向（或 direction_ref）拉伸成曲面實體，只有側面、沒有封口。"
            "end=blind 單向 depth、symmetric 兩側對稱、two_sided 兩側 depth／depth2；reverse 反向。曲面不影響實體。"
        ),
    ),
    FeatureType(
        name=REVOLVED_SURFACE,
        label="旋轉曲面",
        schema=_REVOLVED_SCHEMA,
        build=_build_revolved,
        surface_aware=True,
        description=(
            "旋轉曲面：把 sketch 草圖的曲線繞旋轉軸（草圖的中心線／建構線，或 axis 指定）旋轉 angle 度成曲面實體。"
            "direction 可單向、中間平面或兩個方向。"
        ),
    ),
    FeatureType(
        name=SWEPT_SURFACE,
        label="掃出曲面",
        schema=_SWEPT_SCHEMA,
        build=_build_swept,
        surface_aware=True,
        description=(
            "掃出曲面：把 profile 草圖的曲線沿 path 草圖的路徑掃出成曲面實體（輪廓可開放）。路徑的一個端點要在輪廓所在的平面上。"
            "orientation：follow_path 隨路徑轉向、keep_normal 保持與起點平行。"
        ),
    ),
    FeatureType(
        name=LOFTED_SURFACE,
        label="疊層拉伸曲面",
        schema=_LOFTED_SCHEMA,
        build=_build_lofted,
        surface_aware=True,
        description=(
            "疊層拉伸曲面：依序通過 profiles 的兩個以上輪廓草圖（各一條開放或封閉曲線，全部開放或全部封閉）產生曲面實體；"
            "ruled=true 用直線連接。"
        ),
    ),
    FeatureType(
        name=PLANAR_SURFACE,
        label="平坦曲面",
        schema=_PLANAR_SCHEMA,
        build=_build_planar,
        surface_aware=True,
        description=(
            "平坦曲面：從 sketch 草圖的封閉輪廓（內部輪廓成為孔），或從一圈封閉共平面的 edges，產生平面的曲面實體。"
        ),
    ),
    FeatureType(
        name=TRIM_SURFACE,
        label="修剪曲面",
        schema=_TRIM_SCHEMA,
        build=_build_trim,
        surface_aware=True,
        description=(
            "修剪曲面：mode=standard 用 tool（草圖、基準面／平面或另一個曲面）切開 surfaces 並只留下 keep 指定的一側"
            "（positive＝工具法向側）；也可用 pieces 的點指定要保留或移除的區塊。mode=mutual 讓 surfaces（至少兩個）彼此互相修剪。"
            "工具曲面本身不會被修剪。"
        ),
    ),
)


def register_sketch_surface_features() -> None:
    """Register the sketch-based surface feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_sketch_surface_features()
