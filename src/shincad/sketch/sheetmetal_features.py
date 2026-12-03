"""Sheet-metal feature types built from sketches: ``base_flange`` (基材凸緣) and ``sketched_bend`` (繪製的彎折).

A base flange turns a closed sketch profile into a flat plate of the sheet thickness, or an open
chain of lines into a bent part: the chain is one face of the sheet, the sheet grows to one side of
it and every corner becomes a bend with the sheet's inner radius. A sketched bend folds the flat part of
the sheet along one sketch line that lies on one of its faces.
"""

from __future__ import annotations


from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.sheetmetal_features import RELIEF_TYPES, sheet_settings
from shincad.core.solid_features import _ref_array, _resolve_refs
from shincad.kernel import sheetmetal as sm
from shincad.kernel import sheetmetal_ext as sme
from shincad.kernel.errors import KernelError
from shincad.kernel.extrude import extrude_faces
from shincad.sketch.features import (
    _apply_schema,
    _profile_faces,
    _upstream_sketch,
    _upstream_sketch_model,
)
from shincad.sketch.model import Line, Point, Sketch

__all__ = ["register_sheetmetal_sketch_features"]

BASE_FLANGE = "base_flange"
SKETCHED_BEND = "sketched_bend"
MITER_FLANGE = "miter_flange"

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"

_BASE_FLANGE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {
            "type": "string",
            "description": (
                "草圖特徵 id（必須排在本特徵之前）。封閉輪廓＝做成板厚的平板（有內輪廓就是開孔）；"
                "只有一條不分岔的連續直線串（開放輪廓）＝依線段折彎成鈑金，每個轉角用鈑金的彎折半徑做成彎折"
            ),
        },
        "depth": {
            **_NUMBER,
            "default": 20,
            "description": "開放輪廓的寬度（沿草圖法線方向拉伸的長度，mm）；封閉輪廓的平板不使用；" + _NUMBER_TEXT,
        },
        "mid_plane": {
            "type": "boolean",
            "default": False,
            "description": "開放輪廓的寬度對稱於草圖平面（中間平面）",
        },
        "reverse": {
            "type": "boolean",
            "default": False,
            "description": "開放輪廓的寬度往草圖法線的反方向拉伸",
        },
        "flip": {
            "type": "boolean",
            "default": False,
            "description": (
                "反轉板厚方向：封閉輪廓預設往草圖法線方向長出板厚，true＝往反方向；"
                "開放輪廓預設板厚長在線串（從 u、v 座標較小的端點走到另一端）的左側，true＝右側"
            ),
        },
    },
    "required": ["sketch"],
    "additionalProperties": False,
}

_SKETCHED_BEND_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sketch": {
            "type": "string",
            "description": (
                "草圖特徵 id（必須排在本特徵之前）：畫在鈑金某個平面上、只含一條非建構線的草圖，"
                "這條線就是折彎線，必須穿過鈑金的整個寬度"
            ),
        },
        "angle": {
            **_NUMBER,
            "default": 90,
            "description": "折彎角度（度，大於 0 且不超過 179）；數值或參數運算式",
        },
        "fixed_side": {
            "type": "string",
            "enum": ["left", "right"],
            "default": "left",
            "description": "固定側：沿折彎線方向（草圖中線的第一點到第二點，從草圖法線看）的左邊或右邊保持不動，另一邊折起",
        },
        "position": {
            "type": "string",
            "enum": list(sm.SKETCH_BEND_POSITIONS),
            "default": "bend_centerline",
            "description": (
                "折彎位置：bend_centerline＝折彎中心線（折彎區展開寬度以草圖線為中心）；material_inside＝材料在內；"
                "material_outside＝材料在外；bend_outside＝彎折在外（彎折從草圖線開始）"
            ),
        },
        "flip": {
            "type": "boolean",
            "default": False,
            "description": "反向：預設往草圖平面所朝的那一面折起，true＝往另一面折",
        },
        "bend_radius": {
            **_NUMBER,
            "description": "選填：這個折彎的內側半徑（mm）；省略＝使用鈑金特徵的彎折半徑",
        },
    },
    "required": ["sketch"],
    "additionalProperties": False,
}

_MITER_FLANGE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edges": _ref_array(
            "要加斜接凸緣的鈑金邊：鈑金端面（板厚那一側的窄面）的長直線邊，邊參照 {\"kind\": \"edge\", \"selector\": <邊選取器>} 的清單；"
            "多條邊必須首尾相連成一條鏈，相鄰兩條邊的轉角處做斜接"
        ),
        "sketch": {
            "type": "string",
            "description": (
                "選填：凸緣輪廓草圖的特徵 id（必須排在本特徵之前）：一條不分岔的直線串，離所選邊較近的端點就是起點"
                "（對到端面外側的虛擬交點），第一段要朝彎折側，之後每個轉角自動做成彎折。省略＝用 angle／length 做單純的凸緣"
            ),
        },
        "angle": {
            **_NUMBER,
            "default": 90,
            "description": "沒有輪廓草圖時的凸緣角度（度，大於 0 且不超過 179）；" + _NUMBER_TEXT,
        },
        "length": {
            **_NUMBER,
            "description": "沒有輪廓草圖時的凸緣長度（mm，正數，從 length_from 指定的位置量起）；" + _NUMBER_TEXT,
        },
        "length_from": {
            "type": "string",
            "enum": list(sm.LENGTH_FROM),
            "default": "outer_virtual",
            "description": "長度基準：outer_virtual＝外部虛擬交點；inner_virtual＝內部虛擬交點；tangent＝彎折相切處",
        },
        "position": {
            "type": "string",
            "enum": list(sm.FLANGE_POSITIONS),
            "default": "material_inside",
            "description": "凸緣位置：material_inside＝材料在內；material_outside＝材料在外；bend_outside＝彎折在外",
        },
        "flip": {"type": "boolean", "default": False, "description": "反向：預設往所選邊所在的那一面折起，true＝往另一面折"},
        "gap": {
            **_NUMBER,
            "default": 0.1,
            "description": "相鄰兩個凸緣在斜接處之間的間隙（mm，垂直於斜接面量；不小於 0）；" + _NUMBER_TEXT,
        },
        "start_offset": {**_NUMBER, "default": 0, "description": "鏈的起點內縮多少（mm，預設 0）；" + _NUMBER_TEXT},
        "end_offset": {**_NUMBER, "default": 0, "description": "鏈的終點內縮多少（mm，預設 0）；" + _NUMBER_TEXT},
        "bend_radius": {
            **_NUMBER,
            "description": "選填：彎折內側半徑（mm）；省略＝使用鈑金特徵的彎折半徑",
        },
        "relief_type": {
            "type": "string",
            "enum": list(RELIEF_TYPES),
            "description": "選填：凸緣兩端的釋放槽類型（矩形／長圓形／撕裂／無）；省略＝使用鈑金特徵的設定",
        },
        "corner_relief": {
            "type": "string",
            "enum": list(sme.CORNER_RELIEF_TYPES),
            "default": "none",
            "description": (
                "斜接角落的釋放槽（彎折交會處）：none＝無；circular＝圓形；square＝方形；obround＝長圓形（寬 corner_relief_size、"
                "長兩倍，沿角落平分線伸進鈑金）；tear＝撕裂（極窄的切縫，長 corner_relief_size，沿角落平分線）；"
                "大小由 corner_relief_size（或 corner_relief_ratio）指定"
            ),
        },
        "corner_relief_size": {
            **_NUMBER,
            "default": 0,
            "description": "角落釋放槽的直徑、邊長、寬度或縫長（mm，0＝改用 corner_relief_ratio 算）；" + _NUMBER_TEXT,
        },
        "corner_relief_ratio": {
            **_NUMBER,
            "default": 0,
            "description": "角落釋放槽大小對板厚的比例：corner_relief_size 為 0 時，大小 = 比例 × 板厚（例如 1.5；0＝不做）；" + _NUMBER_TEXT,
        },
    },
    "required": ["edges"],
    "additionalProperties": False,
}


def _chain_points(sketch: Sketch) -> list[tuple[float, float, float]]:
    """The non-construction lines of ``sketch`` as one open chain of 3D points, from its smaller (u, v) end."""
    plane = sketch.plane
    lines = [e for e in sketch.entities.values() if not getattr(e, "construction", False)]
    others = [e for e in lines if not isinstance(e, (Line, Point))]
    if others:
        raise FeatureError("開放輪廓只能由直線組成（彎折由鈑金的彎折半徑自動產生，請不要畫圓弧或曲線）")
    segments = [e for e in lines if isinstance(e, Line)]
    if not segments:
        raise FeatureError("草圖沒有可用的線")
    key = lambda xy: (round(xy[0], 6), round(xy[1], 6))  # noqa: E731
    coords: dict[tuple[float, float], tuple[float, float]] = {}
    links: dict[tuple[float, float], list[tuple[float, float]]] = {}
    for line in segments:
        a, b = sketch.get(line.p1), sketch.get(line.p2)
        ka, kb = key((a.x, a.y)), key((b.x, b.y))  # type: ignore[union-attr]
        coords[ka], coords[kb] = (a.x, a.y), (b.x, b.y)  # type: ignore[union-attr]
        links.setdefault(ka, []).append(kb)
        links.setdefault(kb, []).append(ka)
    if any(len(v) > 2 for v in links.values()):
        raise FeatureError("草圖的線在某個點分岔，開放輪廓必須是一條不分岔的連續線串")
    ends = sorted(k for k, v in links.items() if len(v) == 1)
    if len(ends) != 2:
        raise FeatureError("草圖沒有封閉輪廓，也不是單一一條開放的線串（兩個端點）")
    chain = [ends[0]]
    previous = None
    while True:
        nxt = [n for n in links[chain[-1]] if n != previous and n not in chain]
        if not nxt:
            break
        previous = chain[-1]
        chain.append(nxt[0])
    if len(chain) != len(links):
        raise FeatureError("草圖的線沒有連成一條連續的線串")
    return [plane.to_3d(*coords[k]) for k in chain]


def _build_base_flange(ctx: BuildContext) -> object:
    ctx = _apply_schema(ctx, _BASE_FLANGE_SCHEMA)
    name = ctx.feature.name
    if ctx.shape is not None and ctx.shape.Solids():
        raise FeatureError(f"特徵 {name!r}：零件已經有實體，基材凸緣只能是鈑金的第一個實體特徵（之後請用邊線凸緣）")
    settings = sheet_settings(ctx)
    record = _upstream_sketch(ctx)
    try:
        sketch = _upstream_sketch_model(ctx, record)
    except FeatureError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"特徵 {name!r} 的上游草圖 {record.name!r} 資料無法解析：{exc}") from None
    flip = bool(ctx.feature.params.get("flip", False))
    normal = sketch.plane.normal
    try:
        faces = _profile_faces(ctx, record)
    except FeatureError:
        faces = []
    try:
        if faces:
            return extrude_faces(faces, normal, end="blind", depth=settings.thickness, reverse=flip)
        points = _chain_points(sketch)
        return sm.bent_profile(
            points,
            normal,
            thickness=settings.thickness,
            bend_radius=settings.bend_radius,
            width=ctx.positive("depth"),
            side=-1 if flip else 1,
            symmetric=bool(ctx.feature.params.get("mid_plane", False)),
            reverse=bool(ctx.feature.params.get("reverse", False)),
        )
    except (KernelError, ValueError) as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


def _build_sketched_bend(ctx: BuildContext) -> object:
    ctx = _apply_schema(ctx, _SKETCHED_BEND_SCHEMA)
    name = ctx.feature.name
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise FeatureError(f"特徵 {name!r}：需要先有鈑金實體（請先建立基材凸緣）")
    settings = sheet_settings(ctx)
    record = _upstream_sketch(ctx)
    sketch = _upstream_sketch_model(ctx, record)
    lines = [e for e in sketch.entities.values() if isinstance(e, Line) and not e.construction]
    if len(lines) != 1:
        raise FeatureError(f"特徵 {name!r}：折彎線草圖必須剛好有一條非建構線，目前有 {len(lines)} 條")
    start, end = sketch.get(lines[0].p1), sketch.get(lines[0].p2)
    plane = sketch.plane
    radius = ctx.num("bend_radius") if "bend_radius" in ctx.feature.params else settings.bend_radius
    try:
        return sm.sketched_bend(
            shape,
            plane.to_3d(start.x, start.y),  # type: ignore[union-attr]
            plane.to_3d(end.x, end.y),  # type: ignore[union-attr]
            plane.normal,
            thickness=settings.thickness,
            bend_radius=radius,
            k_factor=settings.k_factor,
            angle=ctx.num("angle"),
            fixed_side=ctx.choice("fixed_side", ("left", "right"), "left"),
            position=ctx.choice("position", sm.SKETCH_BEND_POSITIONS, "bend_centerline"),
            flip=bool(ctx.feature.params.get("flip", False)),
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


def _build_miter_flange(ctx: BuildContext) -> object:
    ctx = _apply_schema(ctx, _MITER_FLANGE_SCHEMA)
    name = ctx.feature.name
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise FeatureError(f"特徵 {name!r}：需要先有鈑金實體（請先建立基材凸緣）")
    settings = sheet_settings(ctx)
    params = ctx.feature.params
    indices = _resolve_refs(ctx, "edges", "edge")
    if not indices:
        raise FeatureError(f"特徵 {name!r}：請至少選取一條鈑金邊")
    radius = ctx.num("bend_radius") if "bend_radius" in params else settings.bend_radius
    flip = bool(params.get("flip", False))
    relief = ctx.choice("relief_type", RELIEF_TYPES, settings.relief_type) if "relief_type" in params else settings.relief_type
    profile = None
    if params.get("sketch"):
        record = _upstream_sketch(ctx)
        try:
            sketch = _upstream_sketch_model(ctx, record)
        except FeatureError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise FeatureError(f"特徵 {name!r} 的上游草圖 {record.name!r} 資料無法解析：{exc}") from None
        points = _chain_points(sketch)
        try:
            profile = sme.profile_to_local(shape, indices, points, thickness=settings.thickness, flip=flip)
        except KernelError as exc:
            raise FeatureError(f"特徵 {name!r}：{exc}") from None
    elif "length" not in params:
        raise FeatureError(f"特徵 {name!r}：沒有輪廓草圖時必須指定凸緣長度 length")
    try:
        return sme.flange_chain(
            shape,
            indices,
            thickness=settings.thickness,
            bend_radius=radius,
            angle=ctx.num("angle"),
            length=ctx.positive("length") if "length" in params else None,
            length_from=ctx.choice("length_from", sm.LENGTH_FROM, "outer_virtual"),
            position=ctx.choice("position", sm.FLANGE_POSITIONS, "material_inside"),
            flip=flip,
            profile=profile,
            gap=ctx.num("gap"),
            start_offset=ctx.num("start_offset"),
            end_offset=ctx.num("end_offset"),
            relief_type=relief,
            relief_width=settings.thickness * settings.relief_ratio,
            corner_relief=ctx.choice("corner_relief", sme.CORNER_RELIEF_TYPES, "none"),
            corner_size=ctx.num("corner_relief_size") or ctx.num("corner_relief_ratio") * settings.thickness,
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


_BASE_FLANGE_TYPE = FeatureType(
    name=BASE_FLANGE,
    label="基材凸緣",
    schema=_BASE_FLANGE_SCHEMA,
    build=_build_base_flange,
    description=(
        "基材凸緣（鈑金的第一個實體）：封閉草圖輪廓做成板厚的平板；單一開放線串依線段折彎（轉角＝彎折，內側半徑取自鈑金特徵），"
        "寬度 depth。需要先有鈑金特徵（sheet_metal）。"
    ),
)
_SKETCHED_BEND_TYPE = FeatureType(
    name=SKETCHED_BEND,
    label="繪製的彎折",
    schema=_SKETCHED_BEND_SCHEMA,
    build=_build_sketched_bend,
    description=(
        "繪製的彎折：沿畫在鈑金平面上的一條草圖線折彎，angle 折彎角度，fixed_side 指定固定的一側，"
        "折彎區以彎折展開長度為寬。板厚與 K 係數取自鈑金特徵。"
    ),
)
_MITER_FLANGE_TYPE = FeatureType(
    name=MITER_FLANGE,
    label="斜接凸緣",
    schema=_MITER_FLANGE_SCHEMA,
    build=_build_miter_flange,
    description=(
        "斜接凸緣：沿一條連續的鈑金邊鏈（edges，首尾相連）加凸緣，轉角處做斜接並留 gap 間隙。"
        "凸緣形狀由輪廓草圖 sketch（一條開放直線串，轉角自動變彎折）決定，或省略草圖改用 angle／length 做單純凸緣；"
        "start_offset／end_offset 內縮鏈的兩端；corner_relief 可在斜接角落的彎折交會處加圓形或方形釋放槽。板厚與彎折半徑取自鈑金特徵。"
    ),
)


def register_sheetmetal_sketch_features() -> None:
    """Register ``base_flange``, ``sketched_bend`` and ``miter_flange``; idempotent."""
    register_feature_type(_BASE_FLANGE_TYPE, replace=True)
    register_feature_type(_SKETCHED_BEND_TYPE, replace=True)
    register_feature_type(_MITER_FLANGE_TYPE, replace=True)


register_sheetmetal_sketch_features()
