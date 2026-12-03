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
from shincad.kernel import thread_data, threads as kthreads
from shincad.kernel.booleans import cut
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import get_edge, get_face, list_edges, list_faces
from shincad.kernel.volume import measure_volume

__all__ = [
    "FILLET_TYPES",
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

FILLET_TYPES = ("constant", "variable", "face", "full")

_FILLET_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "fillet_type": {
            "type": "string",
            "enum": list(FILLET_TYPES),
            "default": "constant",
            "description": (
                "圓角種類：constant＝固定半徑（edges 的邊或 faces 的所有邊，需 radius）；"
                "variable＝可變半徑（edges 是連成一條的邊鏈，radii 給鏈上每個頂點的半徑）；"
                "face＝面圓角（faces 與 faces2 兩組面相接的邊，需 radius）；"
                "full＝完全圓角（faces 是兩個互相平行的側面，center_face 是夾在中間的面，被一個半圓取代，半徑自動＝兩側面距離的一半）"
            ),
        },
        "edges": _ref_array("constant／variable 要做圓角的邊。" + EDGE_LIST_TEXT, min_items=0),
        "faces": _ref_array(
            "constant＝對這些面的所有邊做圓角（可與 edges 並用）；face＝第一組面；full＝兩個側面。" + FACE_LIST_TEXT,
            min_items=0,
        ),
        "faces2": _ref_array("fillet_type=face 的第二組面。" + FACE_LIST_TEXT, min_items=0),
        "center_face": {
            "type": "object",
            "description": "fillet_type=full 的中間面：{\"kind\": \"face\", \"selector\": <面選取器>}，必須與兩個側面各共用一條邊",
        },
        "radius": {**_NUMBER, "description": "constant／face 的圓角半徑（mm），正數；" + _NUMBER_TEXT},
        "radii": {
            "type": "array",
            "items": _NUMBER,
            "minItems": 2,
            "description": (
                "fillet_type=variable 的半徑清單（mm）：依邊鏈的頂點順序每個頂點一個（開放的鏈＝邊數＋1 個，封閉的鏈＝邊數個）。"
                "順序：開放的鏈從座標較小的一端（先比 x、再 y、再 z）開始，reverse=true 則反過來；頂點之間半徑平滑變化。"
                "每個值可為數值或引用零件參數的運算式字串"
            ),
        },
        "reverse": {"type": "boolean", "default": False, "description": "fillet_type=variable：反轉半徑的頂點順序"},
        "tangent_propagation": {
            "type": "boolean",
            "default": True,
            "description": (
                "沿相切的邊連續做圓角（預設 true）。幾何核心對相切連接的邊一定會延伸，"
                "設為 false 只表示不主動延伸，不保證會停在所選的邊。"
            ),
        },
    },
    "required": [],
    "additionalProperties": False,
}


def _face_set(ctx: BuildContext, key: str, shape: cadquery.Shape) -> list[cadquery.Face]:
    return [get_face(shape, i) for i in _resolve_refs(ctx, key, "face")]


def _build_fillet(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _FILLET_SCHEMA)
    params = ctx.feature.params
    kind = ctx.choice("fillet_type", FILLET_TYPES, "constant")
    shape = _need_solid(ctx)
    if kind == "variable":
        if "radii" not in params:
            raise _fail(ctx, "fillet_type 為 variable 時必須提供 radii（邊鏈上每個頂點的半徑）")
        radii = [ctx.table.evaluate(r) if isinstance(r, str) else float(r) for r in params["radii"]]
        edge_ids = _resolve_refs(ctx, "edges", "edge")
        if not edge_ids:
            raise _fail(ctx, "可變半徑圓角請選取組成邊鏈的邊")
        edges = [get_edge(shape, i) for i in edge_ids]
        return _apply_kernel(
            ctx, lambda: solid_ops.fillet_variable(shape, edges, radii, bool(params["reverse"])), "可變半徑圓角"
        )
    if kind == "face":
        radius = ctx.positive("radius")
        first, second = _face_set(ctx, "faces", shape), _face_set(ctx, "faces2", shape)
        if not first or not second:
            raise _fail(ctx, "面圓角需要兩組面：faces 與 faces2 各至少選一個面")
        edges = solid_ops.face_edges_between(shape, first, second)
        if not edges:
            raise _fail(ctx, "兩組面之間沒有共用的邊（面圓角目前只支援相接的面；相隔的面請改用完全圓角或加填料）")
        return _apply_kernel(ctx, lambda: solid_ops.fillet_edges(shape, edges, radius), "面圓角")
    if kind == "full":
        sides = _face_set(ctx, "faces", shape)
        if len(sides) != 2:
            raise _fail(ctx, f"完全圓角需要剛好兩個側面（faces），目前選了 {len(sides)} 個")
        ref = params.get("center_face")
        if not isinstance(ref, dict) or ref.get("kind") != "face":
            raise _fail(ctx, "完全圓角需要 center_face（夾在兩個側面之間的面）")
        try:
            center = get_face(shape, refs.resolve_face_reference(shape, ref.get("selector")))
        except StaleReferenceError as exc:
            raise _fail(ctx, f"參數 'center_face' 失效：{exc}") from None
        return _apply_kernel(
            ctx, lambda: solid_ops.fillet_full_round(shape, sides[0], center, sides[1]), "完全圓角"
        )
    radius = ctx.positive("radius")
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
HOLE_TYPES = ("simple", "counterbore", "countersink", "tapped", "pipe_tapped")
HOLE_ENDS = ("blind", "through_all")
_HOLE_CIRCLE_SAMPLES = 24

_HOLE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "face": {
            "type": "object",
            "description": (
                "要打孔的面：{\"kind\": \"face\", \"selector\": <面選取器>}（本特徵之前的實體上的面）；孔朝實體內部鑽。"
                "平面用 [u, v] 平面座標指定孔位；圓柱面等曲面用 [x, y, z] 世界座標（會投影到面上，孔軸沿該點的面法向）"
            ),
        },
        "points": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 3},
            "description": (
                "孔中心清單。平面：每筆 [u, v]（mm），座標在該面的平面座標系：原點是世界原點在該面上的投影，"
                "水平面 u＝世界 +X、v＝世界 +Y；垂直面 u 沿水平方向、v 朝上（世界 +Z）。"
                "曲面（圓柱面、圓錐面、球面…）：每筆 [x, y, z] 世界座標，會投影到最近的面上，孔軸垂直於該點的面（沿面法向往實體內鑽）。"
            ),
        },
        "hole_type": {
            "type": "string",
            "enum": list(HOLE_TYPES),
            "default": "simple",
            "description": (
                "孔的種類：simple 是直孔；counterbore 是柱孔（需 cbore_diameter 與 cbore_depth）；countersink 是錐孔（需 csk_diameter 與 csk_angle）；"
                "tapped 是攻牙孔（ISO 公制螺紋，需 thread_size，孔徑自動用底孔直徑）；pipe_tapped 是錐管螺紋孔（ISO 7 Rc，需 pipe_size，錐度 1:16）"
            ),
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
        "thread_size": {
            "type": "string",
            "enum": list(thread_data.METRIC_SIZES),
            "description": "hole_type=tapped 的公制螺紋規格 M2～M24；孔徑會用該規格的攻牙底孔直徑（可用 diameter 覆寫）",
        },
        "thread_series": {
            "type": "string",
            "enum": ["coarse", "fine"],
            "default": "coarse",
            "description": "hole_type=tapped 的螺紋系列：coarse 粗牙（預設）、fine 細牙",
        },
        "thread_depth": {
            **_NUMBER,
            "description": "hole_type=tapped／pipe_tapped 的螺紋深度（mm，不超過孔深）；省略時為孔深的 80%；end=through_all 時貫穿整個孔",
        },
        "pipe_size": {
            "type": "string",
            "enum": list(thread_data.PIPE_SIZES),
            "description": "hole_type=pipe_tapped 的 ISO 7 錐管螺紋規格（Rc1/8～Rc2）；孔徑為大端底孔直徑，往孔底縮小 1:16",
        },
        "cosmetic": {
            "type": "boolean",
            "default": True,
            "description": "攻牙孔是否顯示裝飾螺紋（3D 內的虛線圓與線、工程圖內依 ISO 6410 的細線表示）",
        },
        "scope": {
            "type": "string",
            "enum": ["all", "selected"],
            "default": "all",
            "description": "特徵範圍：all＝所有本體（預設）；selected＝只切 scope_bodies 指定的本體（多本體零件）",
        },
        "scope_bodies": {
            "type": "array",
            "items": {"type": "object"},
            "description": "scope=selected 時要鑽孔的本體，每筆 {\"kind\": \"body\", \"center\": [x, y, z], \"volume\": 體積}",
        },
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


def hole_thread_spec(params: dict) -> thread_data.ThreadSpec | None:
    """The thread of a tapped / pipe-tapped hole's parameters; ``None`` for the other hole types.

    Raises ``thread_data.ThreadError`` (zh-TW message) when the size is missing or unknown.
    """
    hole_type = params.get("hole_type", "simple")
    if hole_type == "tapped":
        if "thread_size" not in params:
            raise thread_data.ThreadError("攻牙孔必須指定 thread_size（M2～M24）")
        return thread_data.metric_spec(str(params["thread_size"]), str(params.get("thread_series", "coarse")))
    if hole_type == "pipe_tapped":
        if "pipe_size" not in params:
            raise thread_data.ThreadError("錐管螺紋孔必須指定 pipe_size（Rc1/8～Rc2）")
        return thread_data.pipe_spec(str(params["pipe_size"]))
    return None


def _build_hole(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _HOLE_SCHEMA)
    params = ctx.feature.params
    hole_type = ctx.choice("hole_type", HOLE_TYPES, "simple")
    end = ctx.choice("end", HOLE_ENDS, "blind")
    try:
        thread = hole_thread_spec(params)
    except thread_data.ThreadError as exc:
        raise _fail(ctx, str(exc)) from None
    if thread is not None and thread.tapered and end != "blind":
        raise _fail(ctx, "錐管螺紋孔需要指定深度（end=blind）")
    size = HOLE_SIZES.get(params["size"]) if "size" in params else None
    diameter = _hole_dimension(ctx, "diameter", thread.tap_drill if thread else (size.clearance if size else None))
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
    except StaleReferenceError as exc:
        raise _fail(ctx, f"參數 'face' 失效：{exc}") from None
    face = get_face(shape, face_index)
    curved = face.geomType() != "PLANE"
    frame = None
    if not curved:
        try:
            frame = refs.face_plane_frame(shape, face_index)
        except StaleReferenceError as exc:
            raise _fail(ctx, f"參數 'face' 失效：{exc}") from None

    if end == "blind":
        depth = ctx.positive("depth") if "depth" in params else None
        if depth is None:
            raise _fail(ctx, "end 為 blind 時必須提供 depth")
        if cbore_h is not None and depth <= cbore_h:
            raise _fail(ctx, f"孔深 {depth:g} 必須大於柱孔深度 {cbore_h:g}")
        if thread is not None and "thread_depth" in params and ctx.positive("thread_depth") > depth + 1e-9:
            raise _fail(ctx, f"螺紋深度 {ctx.positive('thread_depth'):g} 不可超過孔深 {depth:g}")
    else:
        box = shape.BoundingBox()
        depth = math.sqrt(box.xlen**2 + box.ylen**2 + box.zlen**2) + 1.0

    widest = max(v for v in (diameter, cbore_d, csk_d) if v is not None) / 2.0
    result = shape
    scoped: list[int] | None = None
    if params.get("scope") == "selected":
        from shincad.core.body_features import resolve_body_refs

        scoped = resolve_body_refs(ctx, "scope_bodies")
    for position, point in enumerate(params["points"]):
        label = f"第 {position + 1} 個孔（{', '.join(f'{float(c):g}' for c in point)}）"
        if curved:
            if len(point) != 3:
                raise _fail(ctx, f"{label}：曲面上的孔位要用 [x, y, z] 世界座標（會投影到面上）")
            try:
                origin, outward, inside = solid_ops.project_to_face(face, tuple(float(c) for c in point))
            except KernelError as exc:
                raise _fail(ctx, f"{label}：{exc}") from None
            if not inside:
                raise _fail(ctx, f"{label}投影後不在所選的面上；請把孔位移到面內")
            inward = (-outward[0], -outward[1], -outward[2])
        else:
            assert frame is not None
            if len(point) != 2:
                raise _fail(ctx, f"{label}：平面上的孔位要用 [u, v]")
            u, v = float(point[0]), float(point[1])
            origin = tuple(frame.origin[i] + u * frame.x_dir[i] + v * frame.y_dir[i] for i in range(3))
            inward = (-frame.normal[0], -frame.normal[1], -frame.normal[2])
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
        if thread is not None and thread.tapered:
            tool = kthreads.tapered_hole_tool(origin, inward, diameter=diameter, depth=depth, taper=thread_data.PIPE_TAPER)
        else:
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
            if scoped is not None:
                from shincad.kernel.bodies import scoped_cut

                result = scoped_cut(result, tool, scoped)
            else:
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
            "圓角，fillet_type 選種類：constant（預設，固定半徑：edges 的邊或 faces 的所有邊，預設沿相切的邊延伸，"
            "半徑過大時回報最大可行值）、variable（可變半徑：edges 是一條連續的邊鏈，radii 依頂點順序給半徑）、"
            "face（面圓角：faces 與 faces2 兩組面相接的邊）、full（完全圓角：faces 兩個平行側面、center_face 中間面，"
            "中間面被半圓取代）。需要先有實體。"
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
            "異型孔：在實體的一個面上依 points 的位置鑽孔（朝實體內）；平面用 [u, v]，圓柱面等曲面用 [x, y, z] 世界座標，孔軸垂直於面。"
            "hole_type 可為 simple（直孔）、counterbore（柱孔）、countersink（錐孔）；"
            "end=blind 用 depth，end=through_all 完全貫穿；size 填 M3～M12 可補上常用孔徑。"
            "hole_type=tapped 是攻牙孔（thread_size M2～M24、thread_series coarse／fine、thread_depth 螺紋深度；孔徑自動為底孔直徑，"
            "cosmetic 顯示裝飾螺紋，工程圖孔標註會寫成 M6x1.0 ▽12）；hole_type=pipe_tapped 是 ISO 7 錐管螺紋孔（pipe_size Rc1/8～Rc2，需 depth）。"
            "多本體零件可用 scope=selected＋scope_bodies 只在所選本體鑽孔。"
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
