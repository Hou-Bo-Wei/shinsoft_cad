"""Feature types ``wrap`` (包覆) and ``split_line`` (分割線): both read a sketch and act on the faces of the solid."""

from __future__ import annotations

import math

import cadquery
from OCP.BRepTools import BRepTools_WireExplorer

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.solid_features import _fail, _need_solid, _ref_array, _resolve_refs
from shincad.kernel import references as refs
from shincad.kernel import surfaces
from shincad.kernel import wrap as wrap_kernel
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import get_face
from shincad.sketch.features import _SKETCH_FEATURE_TYPE, _upstream_sketch_model
from shincad.sketch.profiles import sketch_to_faces, sketch_to_wire

__all__ = ["SPLIT_LINE", "WRAP", "register_wrap_features", "regions_of_sketch"]

WRAP = "wrap"
SPLIT_LINE = "split_line"

#: Points per mm of curve length when a curved edge is sampled for the wrap (min 16, max 160 per edge).
_SAMPLES_PER_MM = 1.0
_NEAR = 1e-6

_WRAP_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {
            "type": "string",
            "description": (
                "要包覆的草圖特徵 id：草圖的封閉輪廓（可含孔與文字）。圓柱面：依「草圖 x → 沿圓周的弧長、草圖 y → 沿軸向」"
                "包上去，長度與面積都保持不變，草圖平面要與圓柱的軸平行（例如通過軸的平面或與圓柱相切的平面），"
                "草圖原點落在圓柱靠近草圖平面的那一側（原點在軸上時取草圖平面法向那一側）；"
                "圓錐面：像紙樣一樣展開貼上去（長度、角度不變），草圖原點落在圓錐母線上方（離頂點的距離＝展開半徑），y 方向沿母線；"
                "平面：沿面的法向正投影到該平面上"
            ),
        },
        "face": {
            "type": "object",
            "description": (
                "要包覆的面（圓柱面、圓錐面或平面）：{\"kind\": \"face\", \"selector\": <面選取器>}（本特徵之前的實體上的面，"
                "例如 {\"filters\": [{\"type\": \"cylinder\"}]}、{\"filters\": [{\"type\": \"cone\"}]}；外圓柱與孔內壁都可以）"
            ),
        },
        "mode": {
            "type": "string",
            "enum": list(wrap_kernel.MODES),
            "default": "emboss",
            "description": "emboss＝浮凸（往面外長出 depth 的材料）；deboss＝蝕雕（往面內切除 depth）；scribe＝刻畫（只在面上刻出輪廓線，不加減材料，不需要 depth）",
        },
        "depth": {
            "type": ["number", "string"],
            "default": 1,
            "description": "浮凸高度或蝕雕深度（mm），正數；scribe 時忽略；數值或參數運算式",
        },
        "flip": {
            "type": "boolean",
            "default": False,
            "description": "反向：草圖包到圓柱的另一側（原本靠近草圖平面法向的那一側的相反側）",
        },
    },
    "required": ["sketch", "face"],
    "additionalProperties": False,
}

_SPLIT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {
            "type": "string",
            "description": (
                "要投影的草圖特徵 id：草圖上所有非建構的線、弧、雲形線（開放或封閉，不需要連成一圈）沿草圖法向投影到實體的面上，"
                "把面切成多個面（實體本身不變）；封閉輪廓在面上圍出一個獨立的面，可以單獨選取來上色、拔模或加尺寸"
            ),
        },
        "faces": _ref_array(
            "只分割這些面（{\"kind\": \"face\", \"selector\": ...} 清單）；省略或空清單＝投影碰到的所有面", min_items=0
        ),
        "direction": {
            "type": "string",
            "enum": ["one", "reverse", "both"],
            "default": "one",
            "description": "投影方向：one＝沿草圖法向（單向，預設）；reverse＝沿法向的反方向；both＝兩個方向（法向兩側的面都分割）",
        },
    },
    "required": ["sketch"],
    "additionalProperties": False,
}


# -- reading sketch geometry --------------------------------------------------------------------------


def _near(a: cadquery.Vector, b: cadquery.Vector) -> bool:
    return (a - b).Length < _NEAR


def _sample_edge(edge: cadquery.Edge, forward: bool, to_2d) -> tuple[list[tuple[float, float]], bool]:  # type: ignore[no-untyped-def]
    if edge.geomType() == "LINE":
        a, b = edge.startPoint(), edge.endPoint()
        pts = [to_2d((a.x, a.y, a.z)), to_2d((b.x, b.y, b.z))]
        smooth = False
    else:
        count = max(16, min(160, int(math.ceil(edge.Length() * _SAMPLES_PER_MM))))
        pts = []
        for k in range(count + 1):
            p = edge.positionAt(k / count)
            pts.append(to_2d((p.x, p.y, p.z)))
        smooth = True
    if not forward:
        pts.reverse()
    return pts, smooth


def _loop_of_wire(wire: cadquery.Wire, to_2d) -> wrap_kernel.Loop:  # type: ignore[no-untyped-def]
    explorer = BRepTools_WireExplorer(wire.wrapped)
    edges: list[cadquery.Edge] = []
    while explorer.More():
        edges.append(cadquery.Edge(explorer.Current()))
        explorer.Next()
    if not edges:
        raise FeatureError("草圖輪廓沒有邊")
    pieces: wrap_kernel.Loop = []
    here: cadquery.Vector | None = None
    for index, edge in enumerate(edges):
        if index == 0:
            nxt = edges[1] if len(edges) > 1 else None
            forward = True
            if nxt is not None:
                end = edge.endPoint()
                forward = _near(end, nxt.startPoint()) or _near(end, nxt.endPoint())
        else:
            forward = _near(edge.startPoint(), here)  # type: ignore[arg-type]
        pieces.append(_sample_edge(edge, forward, to_2d))
        here = edge.endPoint() if forward else edge.startPoint()
    return pieces


def regions_of_sketch(sketch) -> list[wrap_kernel.Region]:  # type: ignore[no-untyped-def]
    """The closed profiles of ``sketch`` as plain 2D regions (outer loop first, then the holes)."""
    faces = sketch_to_faces(sketch)
    if not faces:
        raise FeatureError("草圖沒有封閉輪廓")
    plane = sketch.plane
    regions: list[wrap_kernel.Region] = []
    for face in faces:
        outer = face.outerWire()
        wires = [outer] + [w for w in face.Wires() if not w.isSame(outer)]
        regions.append([_loop_of_wire(w, plane.to_2d) for w in wires])
    return regions


def _sketch_of(ctx: BuildContext):  # type: ignore[no-untyped-def]
    sketch_id = ctx.feature.params.get("sketch")
    if not isinstance(sketch_id, str):
        raise _fail(ctx, "參數 'sketch' 必須是草圖特徵 id")
    record = ctx.upstream_feature(sketch_id)
    if record.type != _SKETCH_FEATURE_TYPE:
        raise _fail(ctx, f"參數 'sketch' 指向的特徵 {record.name!r} 不是草圖")
    try:
        return _upstream_sketch_model(ctx, record), record
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"草圖 {record.name!r} 資料無法解析：{exc}") from None


# -- wrap -----------------------------------------------------------------------------------------------


def _build_wrap(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _WRAP_SCHEMA)
    shape = _need_solid(ctx)
    params = ctx.feature.params
    mode = ctx.choice("mode", wrap_kernel.MODES, "emboss")
    ref = params["face"]
    if not isinstance(ref, dict) or ref.get("kind") != "face":
        raise _fail(ctx, f"參數 'face' 必須是 face 參照，目前為 {ref!r}")
    try:
        index = refs.resolve_face_reference(shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise _fail(ctx, f"參數 'face' 失效：{exc}") from None
    face = get_face(shape, index)
    sketch, record = _sketch_of(ctx)
    try:
        regions = regions_of_sketch(sketch)
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"草圖 {record.name!r} 沒有可用的封閉輪廓：{exc}") from None
    try:
        plane = sketch.plane
        cmap = wrap_kernel.wrap_map(
            face, tuple(plane.origin), tuple(plane.x_dir), tuple(plane.y_dir), flip=bool(params.get("flip", False))
        )
        if mode == "scribe":
            return wrap_kernel.scribe(shape, cmap, regions)
        depth = ctx.positive("depth", 1.0)
        return wrap_kernel.emboss(shape, cmap, regions, depth, mode == "emboss")
    except KernelError as exc:
        raise _fail(ctx, f"包覆失敗：{exc}") from None


_WRAP_TYPE = FeatureType(
    name=WRAP,
    label="包覆",
    schema=_WRAP_SCHEMA,
    build=_build_wrap,
    description=(
        "包覆：把草圖的封閉輪廓（含文字）包到實體的圓柱面、圓錐面或平面上（平面＝正投影）。mode=emboss 浮凸（長出 depth 的材料）、deboss 蝕雕（切除 depth）、"
        "scribe 刻畫（只在面上刻輪廓線）。草圖 x 方向變成沿圓周的弧長，y 方向沿軸向，所以字與圖案不會變形；"
        "草圖平面要與圓柱軸平行。圓錐面依展開圖貼上（草圖原點在母線上方）。面 face 用面選取器指定（外圓柱或孔壁、圓錐面、平面）。需要先有實體。"
    ),
)


# -- split line -----------------------------------------------------------------------------------------


def _split_wires(sketch) -> list[cadquery.Wire]:  # type: ignore[no-untyped-def]
    wires: list[cadquery.Wire] = []
    try:
        for face in sketch_to_faces(sketch):
            outer = face.outerWire()
            wires.append(outer)
            wires.extend(w for w in face.Wires() if not w.isSame(outer))
    except Exception:  # noqa: BLE001  (an open sketch has no faces)
        wires = []
    if wires:
        return wires
    return [sketch_to_wire(sketch)]


def _build_split_line(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _SPLIT_SCHEMA)
    shape = _need_solid(ctx)
    direction = ctx.choice("direction", ("one", "reverse", "both"), "one")
    sketch, record = _sketch_of(ctx)
    try:
        wires = _split_wires(sketch)
    except Exception as exc:  # noqa: BLE001
        raise _fail(ctx, f"草圖 {record.name!r} 沒有可投影的曲線：{exc}") from None
    normal = tuple(sketch.plane.normal)
    box = shape.BoundingBox()
    plane = sketch.plane
    reach = 2.0 * box.DiagonalLength + 2.0 * math.dist(plane.origin, (box.center.x, box.center.y, box.center.z)) + 10.0
    forward = reach if direction in ("one", "both") else 0.0
    back = reach if direction in ("reverse", "both") else 0.0
    try:
        pieces = surfaces.extrude_surface(wires, normal, forward, back)
    except KernelError as exc:
        raise _fail(ctx, f"無法建立投影牆：{exc}") from None
    walls = cadquery.Compound.makeCompound([face for piece in pieces for face in piece.Faces()])
    chosen = None
    if ctx.feature.params.get("faces"):
        indices = _resolve_refs(ctx, "faces", "face")
        chosen = [get_face(shape, i) for i in indices]
    try:
        return wrap_kernel.split_faces_with_walls(shape, walls, chosen)
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None


_SPLIT_TYPE = FeatureType(
    name=SPLIT_LINE,
    label="分割線",
    schema=_SPLIT_SCHEMA,
    build=_build_split_line,
    description=(
        "分割線：把草圖的線（開放或封閉）沿草圖法向投影到實體的面上，把面切成多個面；實體形狀與體積不變。"
        "封閉輪廓會在面上圍出獨立的小面，之後可以單獨選取來上色、拔模。faces 可指定只分割哪些面（省略＝投影碰到的所有面）；"
        "direction：one＝沿法向、reverse＝反向、both＝兩個方向。需要先有實體。"
    ),
)


def register_wrap_features() -> None:
    """Register ``wrap`` and ``split_line``; idempotent."""
    register_feature_type(_WRAP_TYPE, replace=True)
    register_feature_type(_SPLIT_TYPE, replace=True)


register_wrap_features()
