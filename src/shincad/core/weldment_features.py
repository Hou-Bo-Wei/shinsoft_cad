"""Weldment feature types (熔接件) that work on members already built: 修剪/延伸, 頂蓋 and 角板.

``structural_member`` (結構構件) reads sketches and therefore lives in :mod:`shincad.sketch3d.member_features`; it and the
features here share the *member records* kept in the resolved data of every weldment feature: a list of dicts
(``kind`` member / cap / gusset, profile, end points, length, angles, centre, volume ...) that always describes all the
weldment bodies up to and including that feature. The cut list (:mod:`shincad.core.cutlist`) reads the last one.

Every member, cap and gusset is its own body (Wave AB multibody): the shape is a compound that is never fused.
"""

from __future__ import annotations

import math
import cadquery

from shincad.core.body_features import BODY_LIST_TEXT, resolve_body_refs
from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import PLANE_REF_TEXT, resolve_plane_ref
from shincad.core.solid_features import FACE_LIST_TEXT, _need_solid, _ref_array, _resolve_refs
from shincad.kernel import bodies as bodies_kernel
from shincad.kernel import references as refs
from shincad.kernel import weldment
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import get_face

__all__ = [
    "END_CAP",
    "GUSSET",
    "STRUCTURAL_MEMBER",
    "WELD_TRIM",
    "WELD_TYPES",
    "append_bodies",
    "fail",
    "member_index_for_body",
    "previous_members",
    "register_weldment_features",
]

STRUCTURAL_MEMBER = "structural_member"
WELD_TRIM = "weld_trim"
END_CAP = "end_cap"
GUSSET = "gusset"
WELD_TYPES = (STRUCTURAL_MEMBER, WELD_TRIM, END_CAP, GUSSET)
_MATCH_TOL = 1.0  # mm: how far a body's centre may be from the member record's centre


def fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


# ---------------------------------------------------------------------------
# member records shared between the weldment features
# ---------------------------------------------------------------------------


def previous_members(ctx: BuildContext) -> list[dict]:
    """The member records of the last weldment feature before this one (empty when there is none)."""
    last = None
    for feature_id in ctx.upstream:
        if ctx.upstream[feature_id].type in WELD_TYPES:
            last = feature_id
    if last is None:
        return []
    try:
        data = ctx.upstream_resolved(last)
    except FeatureError:
        return []
    members = data.get("members")
    return list(members) if isinstance(members, list) else []


def member_index_for_body(members: list[dict], solid: cadquery.Shape) -> int | None:
    """Index of the member record that describes ``solid`` (the nearest centre), ``None`` when none is close."""
    center = solid.Center()
    best, best_distance = None, _MATCH_TOL
    for index, record in enumerate(members):
        d = math.dist((center.x, center.y, center.z), tuple(record["center"]))
        if d <= best_distance:
            best, best_distance = index, d
    return best


def append_bodies(shape: cadquery.Shape | None, solids: list[cadquery.Shape]) -> cadquery.Shape:
    """``shape`` plus new bodies, as one compound (no boolean: every body stays separate)."""
    existing = bodies_kernel.solids_of(shape)
    return bodies_kernel.make_body_shape([*existing, *solids])


def _publish(ctx: BuildContext, members: list[dict]) -> None:
    ctx.publish_resolved({"kind": "weldment", "members": members})


def _body_members(ctx: BuildContext, key: str, members: list[dict], shape: cadquery.Shape) -> list[tuple[int, int]]:
    """``(body index, member record index)`` of the bodies named in ``params[key]``; every member when empty."""
    solids = bodies_kernel.solids_of(shape)
    if ctx.feature.params.get(key):
        indices = resolve_body_refs(ctx, key)
    else:
        indices = [i for i, s in enumerate(solids) if member_index_for_body(members, s) is not None]
    pairs = []
    for body in indices:
        record = member_index_for_body(members, solids[body])
        if record is None:
            raise fail(ctx, f"本體 {body + 1} 不是熔接件的構件（找不到它的構件資料）")
        pairs.append((body, record))
    if not pairs:
        raise fail(ctx, "沒有可處理的構件：請先建立結構構件")
    return pairs


# ---------------------------------------------------------------------------
# 修剪/延伸
# ---------------------------------------------------------------------------

_TRIM_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "members": _ref_array("要修剪／延伸的構件本體。" + BODY_LIST_TEXT, min_items=1),
        "faces": _ref_array(
            "修剪到這些平面（模型上的平面面，無限延伸）。" + FACE_LIST_TEXT + "；與 plane、bodies 可並用", min_items=0
        ),
        "plane": {"type": "object", "description": "修剪到這個平面（無限延伸）。" + PLANE_REF_TEXT},
        "bodies": _ref_array("修剪到這些本體的表面（構件端面延伸或縮短到碰到本體，並被本體切齊）。" + BODY_LIST_TEXT, min_items=0),
        "end": {
            "type": "string",
            "enum": ["auto", "start", "end"],
            "default": "auto",
            "description": "要處理構件的哪一端：auto＝離邊界最近的一端（預設）、start＝線段起點端、end＝線段終點端",
        },
    },
    "required": ["members"],
    "additionalProperties": False,
}


def _bound_planes(ctx: BuildContext, shape: cadquery.Shape) -> list[tuple[tuple, tuple]]:
    planes = []
    for index in _resolve_refs(ctx, "faces", "face"):
        try:
            frame = refs.face_plane_frame(shape, index)
        except StaleReferenceError as exc:
            raise fail(ctx, f"修剪面不是平面：{exc}") from None
        planes.append((tuple(frame.origin), tuple(frame.normal)))
    if ctx.feature.params.get("plane"):
        try:
            frame = resolve_plane_ref(ctx, ctx.feature.params["plane"], "參數 plane")
        except StaleReferenceError as exc:
            raise fail(ctx, f"修剪平面失效：{exc}") from None
        planes.append((tuple(frame.origin), tuple(frame.normal)))
    return planes


def _build_trim(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _TRIM_SCHEMA)
    shape = _need_solid(ctx)
    members = previous_members(ctx)
    if not members:
        raise fail(ctx, "之前沒有熔接件構件可以修剪（請先建立結構構件）")
    pairs = _body_members(ctx, "members", members, shape)
    planes = _bound_planes(ctx, shape)
    bound_indices = resolve_body_refs(ctx, "bodies", required=False) if ctx.feature.params.get("bodies") else []
    if not planes and not bound_indices:
        raise fail(ctx, "請選取要修剪到的面、平面或本體")
    solids = bodies_kernel.solids_of(shape)
    bound_bodies = [solids[i] for i in bound_indices]
    end = ctx.choice("end", ("auto", "start", "end"), "auto")
    for body, record in pairs:
        if body in bound_indices and len(bound_indices) == 1 and not planes:
            raise fail(ctx, "構件不能修剪到它自己")
        current, info = solids[body], members[record]
        try:
            for origin, normal in planes:
                current, info = weldment.trim_member(current, info, end=end, plane=(origin, normal))
            for other_index, other in zip(bound_indices, bound_bodies):
                if other_index == body:
                    continue
                current, info = weldment.trim_member(current, info, end=end, body=other)
        except KernelError as exc:
            raise fail(ctx, f"構件 {body + 1}：{exc}") from None
        solids[body], members[record] = current, info
    _publish(ctx, members)
    return bodies_kernel.make_body_shape(solids)


# ---------------------------------------------------------------------------
# 頂蓋
# ---------------------------------------------------------------------------

_CAP_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "members": _ref_array("要加頂蓋的構件本體（省略＝所有構件）。" + BODY_LIST_TEXT, min_items=0),
        "ends": {
            "type": "string",
            "enum": ["free", "start", "end", "both"],
            "default": "free",
            "description": "哪些端點加蓋：free＝沒有接其他構件的自由端（預設）、start、end、both",
        },
        "thickness": {"type": ["number", "string"], "default": 3, "description": "頂蓋厚度 (mm)，正數"},
        "direction": {
            "type": "string",
            "enum": ["outward", "inward"],
            "default": "outward",
            "description": "outward＝加在構件端面外側（預設）；inward＝嵌在構件端面內側（填進管子裡）",
        },
        "inset": {"type": ["number", "string"], "default": 0, "description": "頂蓋從端面往內縮的距離 (mm)，預設 0"},
    },
    "required": [],
    "additionalProperties": False,
}


def _build_cap(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _CAP_SCHEMA)
    shape = _need_solid(ctx)
    members = previous_members(ctx)
    if not members:
        raise fail(ctx, "之前沒有熔接件構件可以加頂蓋（請先建立結構構件）")
    thickness = ctx.positive("thickness", 3.0)
    inset = ctx.num("inset", 0.0)
    if inset < 0:
        raise fail(ctx, "inset 不能是負數")
    which = ctx.choice("ends", ("free", "start", "end", "both"), "free")
    inward = ctx.choice("direction", ("outward", "inward"), "outward") == "inward"
    pairs = [(b, r) for b, r in _body_members(ctx, "members", members, shape) if members[r].get("kind") == "member"]
    caps: list[cadquery.Shape] = []
    records = list(members)
    for _, record in pairs:
        info = members[record]
        if info.get("curved"):
            continue
        for end_name, key in (("start", "end1"), ("end", "end2")):
            wanted = which in ("both", end_name) or (which == "free" and info.get(key) in ("free", "through"))
            if not wanted:
                continue
            try:
                cap = weldment.end_cap(info, end_name, thickness, inward=inward, inset=inset)
            except KernelError as exc:
                raise fail(ctx, str(exc)) from None
            center = cap.Center()
            caps.append(cap)
            records.append(
                {
                    "kind": "cap",
                    "feature": ctx.feature.id,
                    "description": f"頂蓋 {info['description']}",
                    "profile": info["profile"],
                    "length": thickness,
                    "angle1": 0.0,
                    "angle2": 0.0,
                    "center": [center.x, center.y, center.z],
                    "volume": float(cap.Volume()),
                    "member": info.get("source", ""),
                }
            )
    if not caps:
        raise fail(ctx, "沒有符合條件的端點可以加頂蓋")
    for index, record in enumerate(records):
        if record.get("kind") == "cap" and record.get("feature") == ctx.feature.id:
            record["name"] = f"{ctx.feature.name}[{index + 1}]"
    _publish(ctx, records)
    return append_bodies(shape, caps)


# ---------------------------------------------------------------------------
# 角板
# ---------------------------------------------------------------------------

_GUSSET_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": _ref_array(
            "角板兩側的兩個平面（互相不平行，角板放在它們相交的角落）。" + FACE_LIST_TEXT, min_items=2
        ),
        "leg1": {"type": ["number", "string"], "default": 30, "description": "沿第一個面的邊長 (mm)"},
        "leg2": {"type": ["number", "string"], "default": 30, "description": "沿第二個面的邊長 (mm)"},
        "thickness": {"type": ["number", "string"], "default": 5, "description": "角板厚度 (mm)"},
        "position": {
            "type": ["number", "string"],
            "default": 0.5,
            "description": "沿兩面交線的位置，0＝起點、1＝終點、0.5＝中間（預設）",
        },
        "shape": {
            "type": "string",
            "enum": ["triangle", "clipped"],
            "default": "triangle",
            "description": "triangle＝三角形（預設）；clipped＝切掉角落（銲道讓位）的五邊形",
        },
        "clip": {"type": ["number", "string"], "default": 5, "description": "shape=clipped 時切掉角落的距離 (mm)"},
    },
    "required": ["faces"],
    "additionalProperties": False,
}


def _plane_normal(shape: cadquery.Shape, index: int) -> tuple[tuple, tuple]:
    face = get_face(shape, index)
    n = face.normalAt()
    c = face.Center()
    return (c.x, c.y, c.z), (n.x, n.y, n.z)


def _intersection_segment(shape: cadquery.Shape, i1: int, i2: int) -> tuple[tuple, tuple]:
    """End points of the stretch of the planes' intersection line that lies on both faces."""
    import numpy as np

    f1, f2 = get_face(shape, i1), get_face(shape, i2)
    (c1, n1), (c2, n2) = _plane_normal(shape, i1), _plane_normal(shape, i2)
    n1v, n2v = np.array(n1), np.array(n2)
    direction = np.cross(n1v, n2v)
    norm = float(np.linalg.norm(direction))
    if norm < 1e-6:
        raise KernelError("兩個面互相平行，沒有交線")
    direction /= norm
    matrix = np.vstack([n1v, n2v, direction])
    rhs = np.array([float(np.dot(n1v, c1)), float(np.dot(n2v, c2)), 0.0])
    base = np.linalg.solve(matrix, rhs)
    # sample the line inside the bounding boxes of both faces
    boxes = [f.BoundingBox() for f in (f1, f2)]
    reach = max(b.DiagonalLength for b in boxes) * 2.0 + 1.0
    def inside(t: float) -> bool:
        p = base + direction * t
        vertex = cadquery.Vertex.makeVertex(float(p[0]), float(p[1]), float(p[2]))
        return f1.distance(vertex) < 1e-3 and f2.distance(vertex) < 1e-3

    ts = np.linspace(-reach, reach, 801)
    flags = [inside(float(t)) for t in ts]
    if not any(flags):
        raise KernelError("兩個面沒有共同的邊或接觸線，角板沒有地方放")
    first, last = flags.index(True), len(flags) - 1 - flags[::-1].index(True)

    def refine(near: float, far: float) -> float:
        """Bisect between a sample on both faces (``near``) and its neighbour that is not (``far``)."""
        for _ in range(40):
            mid = (near + far) / 2.0
            near, far = (mid, far) if inside(mid) else (near, mid)
        return near

    t_lo = float(ts[first]) if first == 0 else refine(float(ts[first]), float(ts[first - 1]))
    t_hi = float(ts[last]) if last == len(ts) - 1 else refine(float(ts[last]), float(ts[last + 1]))
    a, b = base + direction * t_lo, base + direction * t_hi
    if float(np.linalg.norm(b - a)) < 1e-3:
        raise KernelError("兩個面只在一個點相交，角板沒有地方放")
    return (float(a[0]), float(a[1]), float(a[2])), (float(b[0]), float(b[1]), float(b[2]))


def _build_gusset(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _GUSSET_SCHEMA)
    shape = _need_solid(ctx)
    indices = _resolve_refs(ctx, "faces", "face")
    if len(indices) != 2:
        raise fail(ctx, f"角板需要剛好兩個面，目前選了 {len(indices)} 個")
    leg1, leg2 = ctx.positive("leg1", 30.0), ctx.positive("leg2", 30.0)
    thickness = ctx.positive("thickness", 5.0)
    position = ctx.num("position", 0.5)
    if not 0.0 <= position <= 1.0:
        raise fail(ctx, "position 必須在 0 到 1 之間")
    shape_kind = ctx.choice("shape", ("triangle", "clipped"), "triangle")
    clip = ctx.num("clip", 5.0) if shape_kind == "clipped" else 0.0
    try:
        edge = _intersection_segment(shape, indices[0], indices[1])
        n1, n2 = _plane_normal(shape, indices[0])[1], _plane_normal(shape, indices[1])[1]
        plate = weldment.gusset_plate(
            edge, n1, n2, leg1=leg1, leg2=leg2, thickness=thickness, position=position, shape=shape_kind, clip=clip
        )
    except KernelError as exc:
        raise fail(ctx, str(exc)) from None
    members = previous_members(ctx)
    center = plate.Center()
    leg_text = f"{leg1:g}x{leg2:g}" if leg1 != leg2 else f"{leg1:g}x{leg1:g}"
    members.append(
        {
            "kind": "gusset",
            "feature": ctx.feature.id,
            "name": f"{ctx.feature.name}[{sum(1 for m in members if m.get('feature') == ctx.feature.id) + 1}]",
            "description": f"角板 {leg_text} t{thickness:g}",
            "length": thickness,
            "angle1": 0.0,
            "angle2": 0.0,
            "center": [center.x, center.y, center.z],
            "volume": float(plate.Volume()),
        }
    )
    _publish(ctx, members)
    return append_bodies(shape, [plate])


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_TYPES = (
    FeatureType(
        name=WELD_TRIM,
        label="修剪/延伸",
        schema=_TRIM_SCHEMA,
        build=_build_trim,
        description=(
            "熔接件的修剪／延伸：把 members 的構件本體的一端（end：auto＝離邊界最近的一端、start、end）修剪或延伸到 faces／plane（平面，"
            "無限延伸）或 bodies（本體表面）。構件端面被切成與邊界貼齊；構件太短時會先沿軸線延伸再切齊。彎曲的構件不能修剪。"
            "要先有 structural_member 特徵。"
        ),
    ),
    FeatureType(
        name=END_CAP,
        label="頂蓋",
        schema=_CAP_SCHEMA,
        build=_build_cap,
        description=(
            "熔接件的頂蓋：在構件的端面加一片等外形的蓋板（厚度 thickness，direction＝outward 蓋在端面外側／inward 嵌入管內，"
            "inset 內縮距離）。ends 預設 free＝沒有接其他構件的自由端。members 省略＝所有構件。頂蓋是獨立的本體，會列在除料清單。"
        ),
    ),
    FeatureType(
        name=GUSSET,
        label="角板",
        schema=_GUSSET_SCHEMA,
        build=_build_gusset,
        description=(
            "熔接件的角板：選兩個相交的平面 faces（例如柱的側面與樑的底面），在它們交線上放一片三角形（或切角五邊形）板，"
            "邊長 leg1／leg2 沿兩個面，厚度 thickness，position 為沿交線的位置（0～1）。角板是獨立的本體，會列在除料清單。"
        ),
    ),
)


def register_weldment_features() -> None:
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_weldment_features()
