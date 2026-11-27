"""Dress-up feature types: ``fillet`` (圓角), ``chamfer`` (倒角), ``hole`` (孔), ``shell`` (薄殼), ``draft`` (拔模).

They all work on the solid built so far and pick faces and edges through
persistent references (``{"kind": "face"|"edge", "selector": ...}``, see
``core.reference_features``), never by index, so they keep working after an
upstream dimension changes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import PLANE_REF_TEXT, resolve_plane_ref
from shincad.kernel import references as refs
from shincad.kernel import solid_ops
from shincad.kernel.booleans import cut
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import get_edge, get_face, list_edges, list_faces
from shincad.kernel.volume import measure_volume

__all__ = [
    "HOLE_SIZES",
    "HoleSize",
    "register_solid_features",
]

FILLET = "fillet"
CHAMFER = "chamfer"
HOLE = "hole"
SHELL = "shell"
DRAFT = "draft"

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"

FACE_LIST_TEXT = (
    "面參照清單，每筆 {\"kind\": \"face\", \"selector\": <面選取器>}（本特徵之前的實體上的面；"
    "選取器可由 3D 點選產生，例如頂面 {\"filters\": [{\"type\": \"plane\"}, {\"side\": \"top\"}]}）"
)
EDGE_LIST_TEXT = (
    "邊參照清單，每筆 {\"kind\": \"edge\", \"selector\": <邊選取器>}（本特徵之前的實體上的邊）"
)


def _ref_array(description: str, *, min_items: int = 1) -> dict:
    return {"type": "array", "items": {"type": "object"}, "minItems": min_items, "description": description}


# ---------------------------------------------------------------------------
# reference resolution
# ---------------------------------------------------------------------------


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def _need_solid(ctx: BuildContext) -> cadquery.Shape:
    if ctx.shape is None or not ctx.shape.Solids():
        raise _fail(ctx, "需要先有實體（請先建立伸長或旋轉等特徵）")
    return ctx.shape


def _resolve_refs(ctx: BuildContext, key: str, kind: str) -> list[int]:
    """Indices of the faces or edges listed in ``params[key]`` on the current shape, deduplicated."""
    items = ctx.feature.params.get(key) or []
    if not isinstance(items, list):
        raise _fail(ctx, f"參數 {key!r} 必須是參照清單")
    found: list[int] = []
    label = "面" if kind == "face" else "邊"
    for position, ref in enumerate(items):
        if not isinstance(ref, dict) or ref.get("kind") != kind:
            raise _fail(ctx, f"參數 {key!r} 第 {position + 1} 筆必須是 {kind} 參照，目前為 {ref!r}")
        resolver = refs.resolve_face_reference if kind == "face" else refs.resolve_edge_reference
        try:
            index = resolver(ctx.shape, ref.get("selector"))
        except StaleReferenceError as exc:
            raise _fail(ctx, f"參數 {key!r} 第 {position + 1} 個{label}失效：{exc}") from None
        if index not in found:
            found.append(index)
    return found


def _edge_targets(ctx: BuildContext) -> dict[int, int | None]:
    """Edge index -> index of the selected face it came from (None when picked directly)."""
    shape = _need_solid(ctx)
    edge_ids = _resolve_refs(ctx, "edges", "edge")
    face_ids = _resolve_refs(ctx, "faces", "face")
    if not edge_ids and not face_ids:
        raise _fail(ctx, "請至少選取一條邊或一個面")
    targets: dict[int, int | None] = {index: None for index in edge_ids}
    if face_ids:
        for info in list_edges(shape):
            owners = [f for f in face_ids if f in info.face_indices]
            if owners:
                targets[info.index] = owners[0]
    return targets


def _apply_kernel(ctx: BuildContext, action, what: str):  # type: ignore[no-untyped-def]
    try:
        return action()
    except KernelError as exc:
        raise _fail(ctx, f"{what}失敗：{exc}") from None


# ---------------------------------------------------------------------------
# fillet
# ---------------------------------------------------------------------------

_FILLET_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edges": _ref_array("要做圓角的邊。" + EDGE_LIST_TEXT, min_items=0),
        "faces": _ref_array("對這些面的所有邊做圓角（可與 edges 並用）。" + FACE_LIST_TEXT, min_items=0),
        "radius": {**_NUMBER, "description": "圓角半徑（mm），正數；" + _NUMBER_TEXT},
        "tangent_propagation": {
            "type": "boolean",
            "default": True,
            "description": (
                "沿相切的邊連續做圓角（預設 true）。幾何核心對相切連接的邊一定會延伸，"
                "設為 false 只表示不主動延伸，不保證會停在所選的邊。"
            ),
        },
    },
    "required": ["radius"],
    "additionalProperties": False,
}


def _build_fillet(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _FILLET_SCHEMA)
    radius = ctx.positive("radius")
    shape = _need_solid(ctx)
    targets = _edge_targets(ctx)
    edges = [get_edge(shape, index) for index in targets]
    return _apply_kernel(ctx, lambda: solid_ops.fillet_edges(shape, edges, radius), "圓角")


# ---------------------------------------------------------------------------
# chamfer
# ---------------------------------------------------------------------------

CHAMFER_MODES = ("distance", "angle_distance")

_CHAMFER_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edges": _ref_array("要倒角的邊。" + EDGE_LIST_TEXT, min_items=0),
        "faces": _ref_array("對這些面的所有邊倒角（可與 edges 並用）；距離 1 量在這些面上。" + FACE_LIST_TEXT, min_items=0),
        "mode": {
            "type": "string",
            "enum": list(CHAMFER_MODES),
            "default": "distance",
            "description": (
                "distance＝距離–距離（只給 distance 時兩邊相等；再給 distance2 則兩邊不同）；"
                "angle_distance＝角度–距離（沿面量 distance，倒角面與該面夾 angle 度）"
            ),
        },
        "distance": {**_NUMBER, "description": "倒角距離（mm），正數；" + _NUMBER_TEXT},
        "distance2": {**_NUMBER, "description": "mode=distance 時選填：第二個距離（mm）；省略表示與 distance 相等"},
        "angle": {**_NUMBER, "default": 45, "description": "mode=angle_distance 的角度（度，0～90 之間），預設 45"},
        "flip": {
            "type": "boolean",
            "default": False,
            "description": "不相等距離或角度–距離時，改量在邊的另一個相鄰面上",
        },
    },
    "required": ["distance"],
    "additionalProperties": False,
}


def _build_chamfer(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _CHAMFER_SCHEMA)
    params = ctx.feature.params
    mode = ctx.choice("mode", CHAMFER_MODES, "distance")
    distance = ctx.positive("distance")
    distance2 = ctx.positive("distance2") if mode == "distance" and "distance2" in params else None
    angle = ctx.num("angle", 45.0) if mode == "angle_distance" else None
    shape = _need_solid(ctx)
    targets = _edge_targets(ctx)
    infos = {info.index: info for info in list_edges(shape)}
    needs_face = distance2 is not None or angle is not None
    items: list[tuple[cadquery.Edge, cadquery.Face | None]] = []
    for edge_index, owner in targets.items():
        face_index: int | None = None
        if needs_face:
            adjacent = list(infos[edge_index].face_indices)
            if owner is not None and not params["flip"]:
                face_index = owner
            elif owner is not None:
                others = [f for f in adjacent if f != owner]
                face_index = others[0] if others else owner
            elif adjacent:
                face_index = adjacent[-1 if params["flip"] else 0]
            if face_index is None:
                raise _fail(ctx, "所選的邊沒有相鄰的面，無法指定距離的量測面")
        items.append(
            (get_edge(shape, edge_index), get_face(shape, face_index) if face_index is not None else None)
        )
    return _apply_kernel(
        ctx, lambda: solid_ops.chamfer_edges(shape, items, distance, distance2, angle), "倒角"
    )


# ---------------------------------------------------------------------------
# hole
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HoleSize:
    """Common hole diameters of a metric screw size (mm); look the real standard up for production."""

    clearance: float
    cbore_diameter: float
    cbore_depth: float
    csk_diameter: float


#: Normal-fit clearance holes (ISO 273 medium), socket-head counterbores (ISO 15065)
#: and flat-head countersinks, by thread size.
HOLE_SIZES: dict[str, HoleSize] = {
    "M3": HoleSize(3.4, 6.0, 3.4, 6.9),
    "M4": HoleSize(4.5, 8.0, 4.4, 9.2),
    "M5": HoleSize(5.5, 10.0, 5.4, 11.5),
    "M6": HoleSize(6.6, 11.0, 6.5, 13.8),
    "M8": HoleSize(9.0, 15.0, 8.6, 18.3),
    "M10": HoleSize(11.0, 18.0, 10.8, 22.0),
    "M12": HoleSize(13.5, 20.0, 13.0, 26.0),
}
HOLE_TYPES = ("simple", "counterbore", "countersink")
HOLE_ENDS = ("blind", "through_all")
_HOLE_CIRCLE_SAMPLES = 24

_HOLE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "face": {
            "type": "object",
            "description": "要打孔的平面：{\"kind\": \"face\", \"selector\": <面選取器>}（本特徵之前的實體上的平面）；孔朝實體內部鑽",
        },
        "points": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
            "description": (
                "孔中心清單，每筆 [u, v]（mm），座標在該面的平面座標系：原點是世界原點在該面上的投影，"
                "水平面 u＝世界 +X、v＝世界 +Y；垂直面 u 沿水平方向、v 朝上（世界 +Z）。"
            ),
        },
        "hole_type": {
            "type": "string",
            "enum": list(HOLE_TYPES),
            "default": "simple",
            "description": "孔的種類：simple 是直孔；counterbore 是柱孔（需 cbore_diameter 與 cbore_depth）；countersink 是錐孔（需 csk_diameter 與 csk_angle）",
        },
        "size": {
            "type": "string",
            "enum": list(HOLE_SIZES),
            "description": "選填：螺絲規格 M3～M12；省略的直徑、柱孔與錐孔尺寸會用該規格的常用值（普通級間隙孔）補上",
        },
        "diameter": {**_NUMBER, "description": "孔徑（mm）；省略時用 size 的間隙孔徑；" + _NUMBER_TEXT},
        "end": {
            "type": "string",
            "enum": list(HOLE_ENDS),
            "default": "blind",
            "description": "blind＝指定深度 depth；through_all＝完全貫穿",
        },
        "depth": {**_NUMBER, "description": "end=blind 的孔深（mm，從面算起）；" + _NUMBER_TEXT},
        "cbore_diameter": {**_NUMBER, "description": "hole_type=counterbore 的柱孔直徑（mm）"},
        "cbore_depth": {**_NUMBER, "description": "hole_type=counterbore 的柱孔深度（mm）"},
        "csk_diameter": {**_NUMBER, "description": "hole_type=countersink 的錐孔開口直徑（mm）"},
        "csk_angle": {**_NUMBER, "default": 90, "description": "hole_type=countersink 的錐孔夾角（度，預設 90）"},
    },
    "required": ["face", "points"],
    "additionalProperties": False,
}


def _hole_dimension(ctx: BuildContext, key: str, standard: float | None) -> float:
    if key in ctx.feature.params:
        return ctx.positive(key)
    if standard is None:
        raise _fail(ctx, f"必須提供 {key}（或選擇 size 螺絲規格）")
    return standard


def _build_hole(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _HOLE_SCHEMA)
    params = ctx.feature.params
    hole_type = ctx.choice("hole_type", HOLE_TYPES, "simple")
    end = ctx.choice("end", HOLE_ENDS, "blind")
    size = HOLE_SIZES.get(params["size"]) if "size" in params else None
    diameter = _hole_dimension(ctx, "diameter", size.clearance if size else None)
    cbore_d = cbore_h = csk_d = None
    csk_angle = 90.0
    if hole_type == "counterbore":
        cbore_d = _hole_dimension(ctx, "cbore_diameter", size.cbore_diameter if size else None)
        cbore_h = _hole_dimension(ctx, "cbore_depth", size.cbore_depth if size else None)
        if cbore_d <= diameter:
            raise _fail(ctx, f"柱孔直徑 {cbore_d:g} 必須大於孔徑 {diameter:g}")
    elif hole_type == "countersink":
        csk_d = _hole_dimension(ctx, "csk_diameter", size.csk_diameter if size else None)
        csk_angle = ctx.num("csk_angle", 90.0)
        if csk_d <= diameter:
            raise _fail(ctx, f"錐孔直徑 {csk_d:g} 必須大於孔徑 {diameter:g}")
        if not 0.0 < csk_angle < 180.0:
            raise _fail(ctx, f"錐孔夾角必須介於 0 與 180 度之間（不含），目前為 {csk_angle:g}")
    shape = _need_solid(ctx)
    ref = params["face"]
    if not isinstance(ref, dict) or ref.get("kind") != "face":
        raise _fail(ctx, f"參數 'face' 必須是 face 參照，目前為 {ref!r}")
    try:
        face_index = refs.resolve_face_reference(shape, ref.get("selector"))
        frame = refs.face_plane_frame(shape, face_index)
    except StaleReferenceError as exc:
        raise _fail(ctx, f"參數 'face' 失效：{exc}") from None
    face = get_face(shape, face_index)
    normal = frame.normal
    inward = (-normal[0], -normal[1], -normal[2])

    if end == "blind":
        depth = ctx.positive("depth") if "depth" in params else None
        if depth is None:
            raise _fail(ctx, "end 為 blind 時必須提供 depth")
        if cbore_h is not None and depth <= cbore_h:
            raise _fail(ctx, f"孔深 {depth:g} 必須大於柱孔深度 {cbore_h:g}")
    else:
        box = shape.BoundingBox()
        depth = math.sqrt(box.xlen**2 + box.ylen**2 + box.zlen**2) + 1.0

    widest = max(v for v in (diameter, cbore_d, csk_d) if v is not None) / 2.0
    result = shape
    for position, point in enumerate(params["points"]):
        u, v = float(point[0]), float(point[1])
        origin = tuple(
            frame.origin[i] + u * frame.x_dir[i] + v * frame.y_dir[i] for i in range(3)
        )
        label = f"第 {position + 1} 個孔（u={u:g}, v={v:g}）"
        if not solid_ops.point_in_face(face, origin):
            raise _fail(ctx, f"{label}的中心不在所選的面上")
        for k in range(_HOLE_CIRCLE_SAMPLES):
            angle = 2.0 * math.pi * k / _HOLE_CIRCLE_SAMPLES
            sample = tuple(
                origin[i] + widest * (math.cos(angle) * frame.x_dir[i] + math.sin(angle) * frame.y_dir[i])
                for i in range(3)
            )
            if not solid_ops.point_in_face(face, sample):
                raise _fail(ctx, f"{label}超出所選面的邊界（或與其他孔、邊重疊）；請移動位置或縮小孔徑")
        tool = solid_ops.hole_tool(
            origin,
            inward,
            diameter=diameter,
            depth=depth,
            cbore_diameter=cbore_d,
            cbore_depth=cbore_h,
            csk_diameter=csk_d,
            csk_angle=csk_angle,
        )
        before = measure_volume(result).value
        try:
            result = cut(result, tool, keep_small_solids=True)
        except KernelError as exc:
            raise _fail(ctx, f"{label}切除失敗：{exc}") from None
        if measure_volume(result).value >= before - 1e-9:
            raise _fail(ctx, f"{label}沒有移除任何材料")
    return result


# ---------------------------------------------------------------------------
# shell
# ---------------------------------------------------------------------------

_SHELL_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": _ref_array("要移除（開口）的面，至少一個。" + FACE_LIST_TEXT),
        "thickness": {**_NUMBER, "description": "壁厚（mm），正數；" + _NUMBER_TEXT},
        "outward": {
            "type": "boolean",
            "default": False,
            "description": "false（預設）＝壁向內長，外形不變；true＝壁向外長，內腔是原本的外形",
        },
    },
    "required": ["faces", "thickness"],
    "additionalProperties": False,
}


def _build_shell(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SHELL_SCHEMA)
    thickness = ctx.positive("thickness")
    shape = _need_solid(ctx)
    indices = _resolve_refs(ctx, "faces", "face")
    if not indices:
        raise _fail(ctx, "請至少選取一個要移除的面")
    faces = [get_face(shape, i) for i in indices]
    return _apply_kernel(
        ctx, lambda: solid_ops.shell_solid(shape, faces, thickness, ctx.feature.params["outward"]), "薄殼"
    )


# ---------------------------------------------------------------------------
# draft
# ---------------------------------------------------------------------------

_DRAFT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "neutral": {
            "type": "object",
            "description": "中立面（拔模時位置不變的平面），" + PLANE_REF_TEXT + "。拔模方向預設為該平面的法向（面朝外）",
        },
        "faces": _ref_array("要拔模的面（平面、圓柱面或圓錐面）。" + FACE_LIST_TEXT),
        "angle": {**_NUMBER, "description": "拔模角度（度），0～90 之間；" + _NUMBER_TEXT},
        "flip": {"type": "boolean", "default": False, "description": "反轉拔模方向（斷面改成朝反側變大）"},
    },
    "required": ["neutral", "faces", "angle"],
    "additionalProperties": False,
}


def _build_draft(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _DRAFT_SCHEMA)
    angle = ctx.num("angle")
    shape = _need_solid(ctx)
    frame = resolve_plane_ref(ctx, ctx.feature.params["neutral"], "參數 neutral")
    indices = _resolve_refs(ctx, "faces", "face")
    if not indices:
        raise _fail(ctx, "請至少選取一個要拔模的面")
    pull = frame.normal
    if ctx.feature.params["flip"]:
        pull = (-pull[0], -pull[1], -pull[2])
    faces = [get_face(shape, i) for i in indices]
    infos = list_faces(shape)
    for position, index in enumerate(indices):
        info = infos[index]
        if info.surface_type == "plane" and info.normal is not None:
            dot = sum(a * b for a, b in zip(info.normal, pull))
            if abs(dot) > 0.999999:
                raise _fail(ctx, f"第 {position + 1} 個面與中立面平行，無法拔模")
    return _apply_kernel(
        ctx, lambda: solid_ops.draft_faces(shape, faces, frame.origin, pull, angle), "拔模"
    )


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_TYPES = (
    FeatureType(
        name=FILLET,
        label="圓角",
        schema=_FILLET_SCHEMA,
        build=_build_fillet,
        description=(
            "固定半徑圓角：對 edges 列出的邊（或 faces 列出的面的所有邊）倒圓角，"
            "預設沿相切的邊連續延伸。半徑過大時會回報最大可行值。需要先有實體。"
        ),
    ),
    FeatureType(
        name=CHAMFER,
        label="倒角",
        schema=_CHAMFER_SCHEMA,
        build=_build_chamfer,
        description=(
            "倒角：mode=distance 為距離–距離（只給 distance 則兩邊相等，另給 distance2 則不等），"
            "mode=angle_distance 為角度–距離。對 edges 的邊或 faces 的所有邊。需要先有實體。"
        ),
    ),
    FeatureType(
        name=HOLE,
        label="孔",
        schema=_HOLE_SCHEMA,
        build=_build_hole,
        description=(
            "異型孔：在實體的一個平面上依 points 的位置鑽孔（朝實體內）。"
            "hole_type 可為 simple（直孔）、counterbore（柱孔）、countersink（錐孔）；"
            "end=blind 用 depth，end=through_all 完全貫穿；size 填 M3～M12 可補上常用孔徑。"
        ),
    ),
    FeatureType(
        name=SHELL,
        label="薄殼",
        schema=_SHELL_SCHEMA,
        build=_build_shell,
        description="薄殼：把實體挖空成壁厚 thickness 的殼，faces 列出的面被移除成為開口。預設向內，outward=true 向外。",
    ),
    FeatureType(
        name=DRAFT,
        label="拔模",
        schema=_DRAFT_SCHEMA,
        build=_build_draft,
        description=(
            "拔模：把 faces 的面相對中立面 neutral 傾斜 angle 度。拔模方向為中立面的法向（面朝外），"
            "斷面沿該方向變大；flip 反向。"
        ),
    ),
)


def register_solid_features() -> None:
    """Register the dress-up feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)
