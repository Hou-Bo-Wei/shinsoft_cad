"""Surface feature types that need no sketch (曲面): offset, fill, extend, knit, thicken, cut with a surface, delete.

The sketch-based ones (extruded / revolved / swept / lofted / planar surface and 修剪曲面) are in
:mod:`shincad.sketch.surface_features`.

Surface features see the whole part shape (``surface_aware``): its solids and its *surface bodies*, the faces that
belong to no solid (see :mod:`shincad.kernel.surfaces`). A surface body is referenced by
``{"kind": "surface", "center": [x, y, z], "area": a}``; faces and edges by the usual selector references.
"""

from __future__ import annotations

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.solid_features import _resolve_refs
from shincad.kernel import bodies as kernel_bodies
from shincad.kernel import surfaces as surf
from shincad.kernel.booleans import fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

__all__ = [
    "SURFACE_LIST_TEXT",
    "assemble",
    "register_surface_features",
    "resolve_surface_targets",
]

OFFSET_SURFACE = "offset_surface"
FILL_SURFACE = "fill_surface"
EXTEND_SURFACE = "extend_surface"
KNIT_SURFACE = "knit_surface"
THICKEN = "thicken"
SURFACE_CUT = "surface_cut"
DELETE_SURFACE_FACES = "delete_surface_faces"
DELETE_SURFACE = "delete_surface"

_NUMBER = {"type": ["number", "string"]}

SURFACE_LIST_TEXT = (
    "曲面實體參照清單，每筆 {\"kind\": \"surface\", \"center\": [x, y, z], \"area\": 面積}"
    "（取最接近該重心與面積的曲面實體；模型摘要的 surfaces 欄位列出現有曲面的 center／area）"
)
_FACE_LIST_TEXT = "面參照清單，每筆 {\"kind\": \"face\", \"selector\": <面選取器>}（可以是實體的面或曲面的面）"
_EDGE_LIST_TEXT = "邊參照清單，每筆 {\"kind\": \"edge\", \"selector\": <邊選取器>}"


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


# ---------------------------------------------------------------------------
# helpers shared with the sketch-based surface features
# ---------------------------------------------------------------------------


def resolve_surface_targets(ctx: BuildContext, key: str, *, default_all: bool, minimum: int = 1) -> list[int]:
    """Indices (in ``surface_bodies(ctx.shape)`` order) of the surface bodies listed in ``params[key]``.

    An empty or missing list means every surface body when ``default_all``.
    """
    items = ctx.feature.params.get(key)
    available = surf.list_surface_bodies(ctx.shape)
    if not available:
        raise _fail(ctx, "目前沒有任何曲面實體（請先建立曲面）")
    if not items:
        if not default_all:
            raise _fail(ctx, f"請在參數 {key!r} 選取曲面實體")
        found = [info.index for info in available]
    else:
        if not isinstance(items, list):
            raise _fail(ctx, f"參數 {key!r} 必須是曲面參照清單")
        try:
            found = surf.resolve_surfaces(ctx.shape, items)
        except StaleReferenceError as exc:
            raise _fail(ctx, f"參數 {key!r} 的曲面失效：{exc}") from None
    if len(found) < minimum:
        raise _fail(ctx, f"參數 {key!r} 至少需要 {minimum} 個曲面實體，目前 {len(found)} 個")
    return found


def assemble(
    ctx: BuildContext,
    *,
    solids: list[cadquery.Shape] | None = None,
    surfaces: list[cadquery.Shape] | None = None,
) -> cadquery.Shape:
    """The part shape of the given solids and surface bodies (``None``: what the context already has)."""
    shape = ctx.shape
    solid_list = list(kernel_bodies.solids_of(shape)) if solids is None else solids
    surface_list = surf.surface_bodies(shape) if surfaces is None else surfaces
    solid_shape = kernel_bodies.make_body_shape(solid_list) if solid_list else None
    result = surf.join_bodies(solid_shape, surface_list)
    if result is None:
        raise _fail(ctx, "結果沒有任何實體或曲面")
    return result


def _kernel(ctx: BuildContext, action, what: str):  # type: ignore[no-untyped-def]
    try:
        return action()
    except KernelError as exc:
        raise _fail(ctx, f"{what}失敗：{exc}") from None


def _edges_of(ctx: BuildContext, key: str) -> list[cadquery.Edge]:
    indices = _resolve_refs(ctx, key, "edge")
    if not indices:
        raise _fail(ctx, f"請在 {key} 選取邊")
    edges = ctx.shape.Edges()  # type: ignore[union-attr]
    return [edges[i] for i in indices]


def _faces_of(ctx: BuildContext, key: str) -> list[cadquery.Face]:
    indices = _resolve_refs(ctx, key, "face")
    faces = ctx.shape.Faces()  # type: ignore[union-attr]
    return [faces[i] for i in indices]


# ---------------------------------------------------------------------------
# offset surface
# ---------------------------------------------------------------------------

_OFFSET_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": {
            "type": "array",
            "items": {"type": "object"},
            "description": "要偏移的面（實體的面或曲面的面）；與 surfaces 至少要有一個。" + _FACE_LIST_TEXT,
        },
        "surfaces": {
            "type": "array",
            "items": {"type": "object"},
            "description": "要偏移的整個曲面實體。" + SURFACE_LIST_TEXT,
        },
        "distance": {**_NUMBER, "description": "偏移距離（mm），沿面的法向；0 = 複製曲面。數值或參數運算式"},
        "reverse": {"type": "boolean", "default": False, "description": "true 時往法向的反方向偏移"},
    },
    "required": ["distance"],
    "additionalProperties": False,
}


def _build_offset(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _OFFSET_SCHEMA)
    inputs: list[cadquery.Shape] = _faces_of(ctx, "faces")
    if ctx.feature.params.get("surfaces"):
        bodies = surf.surface_bodies(ctx.shape)
        inputs.extend(bodies[i] for i in resolve_surface_targets(ctx, "surfaces", default_all=False))
    if not inputs:
        raise _fail(ctx, "請選取要偏移的面或曲面實體")
    distance = ctx.num("distance")
    if ctx.feature.params["reverse"]:
        distance = -distance
    made = _kernel(ctx, lambda: surf.offset_surface(inputs, distance), "偏移曲面")
    return assemble(ctx, surfaces=[*surf.surface_bodies(ctx.shape), *made])


# ---------------------------------------------------------------------------
# fill surface
# ---------------------------------------------------------------------------

_FILL_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edges": {
            "type": "array",
            "items": {"type": "object"},
            "minItems": 1,
            "description": "圍成封閉邊界的邊（曲面的自由邊、實體的邊都可以）。" + _EDGE_LIST_TEXT,
        },
        "tangent": {
            "type": "boolean",
            "default": False,
            "description": "true＝與邊所屬的相鄰面相切（G1）；false＝只接觸（G0）",
        },
    },
    "required": ["edges"],
    "additionalProperties": False,
}


def _adjacent_face(shape: cadquery.Shape, edge: cadquery.Edge) -> cadquery.Face | None:
    for face in shape.Faces():
        if any(e.wrapped.IsSame(edge.wrapped) for e in face.Edges()):
            return face
    return None


def _build_fill(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _FILL_SCHEMA)
    edges = _edges_of(ctx, "edges")
    faces = [_adjacent_face(ctx.shape, e) if ctx.feature.params["tangent"] else None for e in edges]  # type: ignore[arg-type]
    made = _kernel(ctx, lambda: surf.fill_surface(edges, faces), "填補曲面")
    return assemble(ctx, surfaces=[*surf.surface_bodies(ctx.shape), made])


# ---------------------------------------------------------------------------
# extend surface
# ---------------------------------------------------------------------------

_EXTEND_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edges": {
            "type": "array",
            "items": {"type": "object"},
            "minItems": 1,
            "description": "要延伸的曲面自由邊。" + _EDGE_LIST_TEXT,
        },
        "distance": {**_NUMBER, "description": "延伸距離（mm），正數。數值或參數運算式"},
        "mode": {
            "type": "string",
            "enum": ["linear", "same_surface"],
            "default": "linear",
            "description": "linear＝沿邊的切線方向加一條直的延伸面；same_surface＝沿原曲面本身延伸（只支援單一面的曲面，做不到時退回 linear）",
        },
    },
    "required": ["edges", "distance"],
    "additionalProperties": False,
}


def _build_extend(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _EXTEND_SCHEMA)
    edges = _edges_of(ctx, "edges")
    distance = ctx.positive("distance")
    bodies = surf.surface_bodies(ctx.shape)
    grouped: dict[int, list[cadquery.Edge]] = {}
    for edge in edges:
        owner = next(
            (i for i, body in enumerate(bodies) if any(e.wrapped.IsSame(edge.wrapped) for e in body.Edges())), None
        )
        if owner is None:
            raise _fail(ctx, "所選的邊不屬於任何曲面實體（只能延伸曲面的邊）")
        grouped.setdefault(owner, []).append(edge)
    linear = ctx.feature.params["mode"] == "linear"
    new_bodies = list(bodies)
    for index, owner_edges in grouped.items():
        new_bodies[index] = _kernel(
            ctx, lambda i=index, e=owner_edges: surf.extend_surface(bodies[i], e, distance, linear), "延伸曲面"
        )
    return assemble(ctx, surfaces=new_bodies)


# ---------------------------------------------------------------------------
# knit
# ---------------------------------------------------------------------------

_KNIT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "surfaces": {
            "type": "array",
            "items": {"type": "object"},
            "description": "要縫織的曲面實體（省略＝所有曲面實體）。" + SURFACE_LIST_TEXT,
        },
        "try_solid": {
            "type": "boolean",
            "default": True,
            "description": "嘗試形成實體：縫織後的曲面若完全封閉就變成實體本體",
        },
        "tolerance": {**_NUMBER, "default": 0.01, "description": "縫織公差（mm），邊與邊的間隙小於它就接在一起"},
    },
    "additionalProperties": False,
}


def _build_knit(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _KNIT_SCHEMA)
    chosen = resolve_surface_targets(ctx, "surfaces", default_all=True)
    bodies = surf.surface_bodies(ctx.shape)
    tolerance = ctx.positive("tolerance", 0.01)
    new_solids, shells = _kernel(
        ctx,
        lambda: surf.knit([bodies[i] for i in chosen], tolerance, bool(ctx.feature.params["try_solid"])),
        "縫織曲面",
    )
    rest = [b for i, b in enumerate(bodies) if i not in chosen]
    solids = [*kernel_bodies.solids_of(ctx.shape), *new_solids]
    return assemble(ctx, solids=solids, surfaces=[*rest, *shells])


# ---------------------------------------------------------------------------
# thicken
# ---------------------------------------------------------------------------

_THICKEN_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "surfaces": {
            "type": "array",
            "items": {"type": "object"},
            "description": "要加厚的曲面實體（省略＝所有曲面實體）。加厚後這些曲面變成實體本體。" + SURFACE_LIST_TEXT,
        },
        "thickness": {**_NUMBER, "description": "厚度（mm），正數。數值或參數運算式"},
        "side": {
            "type": "string",
            "enum": ["side1", "side2", "both"],
            "default": "side1",
            "description": "side1＝往曲面法向那一側加厚；side2＝往反方向；both＝兩側各一半（總厚度＝thickness）。封閉曲面用 side1／side2 分別做出外加厚／內加厚（中空殼）",
        },
        "merge": {
            "type": "boolean",
            "default": False,
            "description": "true＝與接觸的既有實體合併成一個本體；false＝成為獨立本體",
        },
    },
    "required": ["thickness"],
    "additionalProperties": False,
}


def _build_thicken(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _THICKEN_SCHEMA)
    chosen = resolve_surface_targets(ctx, "surfaces", default_all=True)
    bodies = surf.surface_bodies(ctx.shape)
    thickness = ctx.positive("thickness")
    side = ctx.choice("side", ("side1", "side2", "both"), "side1")
    made = _kernel(ctx, lambda: surf.thicken([bodies[i] for i in chosen], thickness, side), "加厚")
    solids: list[cadquery.Shape] = list(kernel_bodies.solids_of(ctx.shape))
    if ctx.feature.params["merge"] and solids:
        base = kernel_bodies.make_body_shape(solids)
        for solid in made:
            try:
                base = fuse(base, solid, keep_small_solids=True)
            except KernelError as exc:
                raise _fail(ctx, f"加厚的結果無法與既有實體合併：{exc}") from None
        solids = list(base.Solids())
    else:
        solids.extend(made)
    rest = [b for i, b in enumerate(bodies) if i not in chosen]
    return assemble(ctx, solids=solids, surfaces=rest)


# ---------------------------------------------------------------------------
# cut with a surface
# ---------------------------------------------------------------------------

_SURFACE_CUT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "surface": {
            "type": "object",
            "description": (
                "當刀具的曲面實體（一個，必須貫穿整個實體）："
                "{\"kind\": \"surface\", \"center\": [x, y, z], \"area\": 面積}（取最接近的曲面實體）"
            ),
        },
        "bodies": {
            "type": "array",
            "items": {"type": "object"},
            "description": (
                "要切的實體本體（省略＝所有實體）。每筆 "
                "{\"kind\": \"body\", \"center\": [x, y, z], \"volume\": v}"
            ),
        },
        "reverse": {
            "type": "boolean",
            "default": False,
            "description": "false＝移除曲面法向所指的那一側；true＝移除另一側（預覽的箭頭方向就是被移除的一側）",
        },
    },
    "required": ["surface"],
    "additionalProperties": False,
}


def _build_surface_cut(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SURFACE_CUT_SCHEMA)
    solids = list(kernel_bodies.solids_of(ctx.shape))
    if not solids:
        raise _fail(ctx, "需要先有實體才能以曲面除料")
    try:
        index = surf.resolve_surface_reference(ctx.shape, ctx.feature.params["surface"])
    except StaleReferenceError as exc:
        raise _fail(ctx, f"參數 'surface' 的曲面失效：{exc}") from None
    body = surf.surface_bodies(ctx.shape)[index]
    chosen: list[int]
    if ctx.feature.params.get("bodies"):
        try:
            chosen = kernel_bodies.resolve_bodies(ctx.shape, ctx.feature.params["bodies"])
        except StaleReferenceError as exc:
            raise _fail(ctx, f"參數 'bodies' 的本體失效：{exc}") from None
    else:
        chosen = list(range(len(solids)))
    tool = surf.faces_tool(body.Faces())
    remove = "negative" if ctx.feature.params["reverse"] else "positive"
    cut = _kernel(ctx, lambda: surf.cut_with_surface([solids[i] for i in chosen], tool, remove), "以曲面除料")
    result = [s for i, s in enumerate(solids) if i not in chosen] + cut
    return assemble(ctx, solids=result)


# ---------------------------------------------------------------------------
# delete faces / surface bodies
# ---------------------------------------------------------------------------

_DELETE_FACES_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": {
            "type": "array",
            "items": {"type": "object"},
            "minItems": 1,
            "description": "要刪除的面（不修補）。實體少了面就變成曲面實體；曲面少了面就是挖洞或剪短。" + _FACE_LIST_TEXT,
        },
    },
    "required": ["faces"],
    "additionalProperties": False,
}


def _build_delete_faces(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _DELETE_FACES_SCHEMA)
    indices = _resolve_refs(ctx, "faces", "face")
    if not indices:
        raise _fail(ctx, "請選取要刪除的面")
    return _kernel(ctx, lambda: surf.delete_faces_to_surface(ctx.shape, indices), "刪除面")  # type: ignore[arg-type]


_DELETE_SURFACE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "surfaces": {
            "type": "array",
            "items": {"type": "object"},
            "minItems": 1,
            "description": "要刪除的曲面實體。" + SURFACE_LIST_TEXT,
        },
        "keep": {
            "type": "boolean",
            "default": False,
            "description": "true＝保留所選曲面、刪除其他曲面實體；false＝刪除所選曲面",
        },
    },
    "required": ["surfaces"],
    "additionalProperties": False,
}


def _build_delete_surface(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _DELETE_SURFACE_SCHEMA)
    chosen = resolve_surface_targets(ctx, "surfaces", default_all=False)
    bodies = surf.surface_bodies(ctx.shape)
    keep = bool(ctx.feature.params["keep"])
    rest = [b for i, b in enumerate(bodies) if (i in chosen) == keep]
    return assemble(ctx, surfaces=rest)


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_TYPES = (
    FeatureType(
        name=OFFSET_SURFACE,
        label="偏移曲面",
        schema=_OFFSET_SCHEMA,
        build=_build_offset,
        surface_aware=True,
        description=(
            "偏移曲面：把實體的面（faces）或曲面實體（surfaces）沿法向偏移 distance mm，產生一個新的曲面實體，原件保留；"
            "distance=0 是複製曲面；reverse=true 往反方向。"
        ),
    ),
    FeatureType(
        name=FILL_SURFACE,
        label="填補曲面",
        schema=_FILL_SCHEMA,
        build=_build_fill,
        surface_aware=True,
        description=(
            "填補曲面：在 edges 圍成的封閉邊界裡補一片曲面（修補孔、補洞）。tangent=true 時與邊所屬的相鄰面相切（G1），"
            "否則只接觸。邊界必須封閉。"
        ),
    ),
    FeatureType(
        name=EXTEND_SURFACE,
        label="延伸曲面",
        schema=_EXTEND_SCHEMA,
        build=_build_extend,
        surface_aware=True,
        description=(
            "延伸曲面：把曲面實體的自由邊（edges）往外延伸 distance mm，延伸部分與原曲面縫成同一個曲面實體。"
            "mode=linear 沿邊的切線方向直線延伸，same_surface 沿原曲面本身延伸（單一面曲面）。"
        ),
    ),
    FeatureType(
        name=KNIT_SURFACE,
        label="縫織曲面",
        schema=_KNIT_SCHEMA,
        build=_build_knit,
        surface_aware=True,
        description=(
            "縫織曲面：把多個曲面實體縫成一個曲面實體（邊界重合的邊接在一起）。try_solid=true 且縫織後完全封閉時變成實體本體"
            "（例如六個平面縫成方塊）。tolerance 是縫織公差。"
        ),
    ),
    FeatureType(
        name=THICKEN,
        label="加厚",
        schema=_THICKEN_SCHEMA,
        build=_build_thicken,
        surface_aware=True,
        description=(
            "加厚：把曲面實體加厚成實體。side=side1 往曲面法向、side2 往反方向、both 兩側各一半；merge=true 與既有實體合併。"
            "封閉曲面加厚會得到中空的殼。被加厚的曲面實體會被消耗。"
        ),
    ),
    FeatureType(
        name=SURFACE_CUT,
        label="以曲面除料",
        schema=_SURFACE_CUT_SCHEMA,
        build=_build_surface_cut,
        surface_aware=True,
        description=(
            "以曲面除料：用一個曲面實體（surface）把實體切開並移除一側。預設移除曲面法向所指的那一側，reverse=true 移除另一側。"
            "曲面必須貫穿整個實體。曲面實體本身保留。"
        ),
    ),
    FeatureType(
        name=DELETE_SURFACE_FACES,
        label="刪除面（不修補）",
        schema=_DELETE_FACES_SCHEMA,
        build=_build_delete_faces,
        surface_aware=True,
        description=(
            "刪除面（不修補）：刪除所選的面。實體少了面會變成曲面實體（例如把盒子的頂面刪掉剩下開口的曲面）；"
            "曲面少了面就是挖洞或剪短。要修補請用直接編輯的 delete_face。"
        ),
    ),
    FeatureType(
        name=DELETE_SURFACE,
        label="刪除曲面實體",
        schema=_DELETE_SURFACE_SCHEMA,
        build=_build_delete_surface,
        surface_aware=True,
        description="刪除曲面實體：刪除所選的曲面實體（keep=true 則保留所選、刪除其他曲面實體）。實體不受影響。",
    ),
)


def register_surface_features() -> None:
    """Register the surface feature types of this module; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_surface_features()
