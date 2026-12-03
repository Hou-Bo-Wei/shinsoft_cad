"""Forming tools of sheet metal (成形工具): the ``forming_tool`` feature and its marks in the flat pattern.

A forming tool (百葉窗 louver, 凸點 dimple, 壓筋 rib, 抽牙孔 extruded hole, 卡榫 lance) is pressed into a planar
face of the sheet at a point with a rotation (:mod:`shincad.kernel.sheetmetal_forming`). The flat pattern is made
from the sheet *without* the forming tools (the part is replayed with them suppressed) and every tool is shown as
its footprint outline plus a centre mark (:func:`attach_marks`), never flattened.
"""

from __future__ import annotations

import copy
import dataclasses
import math

import cadquery as cq
import numpy as np

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, Feature, FeatureError, FeatureType, register_feature_type
from shincad.core.sheetmetal_features import sheet_settings
from shincad.kernel import references as refs
from shincad.kernel import sheetmetal_forming as forming
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.sheetmetal import FlatMark, FlatPattern
from shincad.kernel.solid_ops import point_in_face
from shincad.kernel.topology import get_face, list_faces

__all__ = [
    "FORMING_LABELS",
    "FORMING_TOOL",
    "attach_marks",
    "clean_shape",
    "forming_features",
    "register_sheetmetal_forming_features",
]

FORMING_TOOL = "forming_tool"

FORMING_LABELS = {
    "louver": "百葉窗",
    "dimple": "凸點",
    "rib": "壓筋",
    "extruded_hole": "抽牙孔",
    "lance": "卡榫",
    "custom": "自訂成形工具",
}

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"

_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "face": {
            "type": "object",
            "description": (
                "要放成形工具的鈑金表面（平面）：面參照 {\"kind\": \"face\", \"selector\": <面選取器>}；成形工具從這個面壓進去"
            ),
        },
        "tool": {
            "type": "string",
            "enum": list(forming.ALL_TOOLS),
            "default": "dimple",
            "description": (
                "成形工具種類：louver＝百葉窗（切一道槽、板厚的片翹起 angle 度，用 length、width、angle）；"
                "dimple＝凸點（球冠形，用 diameter、height，高度不可超過半徑）；"
                "rib＝壓筋（長圓形的凸起，兩端封閉，用 length、width、height）；"
                "extruded_hole＝抽牙孔／沖孔（孔邊拉出一圈管狀的壁，用 diameter＝孔徑、height＝壁高）；"
                "lance＝卡榫（拱橋形的帶狀凸起，兩端切開，用 length＝橋長、width＝橋寬、height）；"
                "custom＝自訂成形工具（由另一個零件做成，用 tool_data／tool_faces／tool_frame；建議用 forming_tool_from_part 指令建立）"
            ),
        },
        "position": {
            "type": "array",
            "items": _NUMBER,
            "minItems": 3,
            "maxItems": 3,
            "description": "成形工具中心的位置 [x, y, z]（mm，投影到所選的面上）；省略＝所選面的中心",
        },
        "rotation": {
            **_NUMBER,
            "default": 0,
            "description": "繞面法線旋轉的角度（度）：0 時工具的長度方向沿著面的參考方向（面上最接近全域 X 的方向）；數值或參數運算式",
        },
        "flip": {
            "type": "boolean",
            "default": False,
            "description": "反向：預設往所選面的外側凸出（所選面是凸的一面），true＝往另一側壓（所選面是凹的一面）",
        },
        "length": {**_NUMBER, "default": 12, "description": "louver／rib／lance 的長度（mm，正數）；" + _NUMBER_TEXT},
        "width": {
            **_NUMBER,
            "default": 6,
            "description": "louver／rib／lance 的寬度（mm，正數）；louver 是翹起的片沿斜面量的長度；" + _NUMBER_TEXT,
        },
        "height": {**_NUMBER, "default": 3, "description": "dimple／rib／extruded_hole／lance 的凸起高度（mm，從所選面量起，正數）；" + _NUMBER_TEXT},
        "angle": {**_NUMBER, "default": 30, "description": "louver 翹起的角度（度，5～80）；" + _NUMBER_TEXT},
        "diameter": {**_NUMBER, "default": 8, "description": "dimple 的底圓直徑、extruded_hole 的孔徑（mm，正數）；" + _NUMBER_TEXT},
        "wall_angle": {
            **_NUMBER,
            "default": 15,
            "description": "rib／lance 壁面的傾斜角（度，0 = 垂直，預設 15）；" + _NUMBER_TEXT,
        },
        "tool_data": {
            "type": "string",
            "description": "tool=custom：工具本體（來源零件的實體）的 BREP 壓縮文字，由 forming_tool_from_part 指令填入，不要手寫",
        },
        "tool_faces": {
            "type": "array",
            "items": {"type": "object"},
            "description": "tool=custom：工具本體上的移除面（保持開口的面，停止面一律開口），面參照 {\"kind\": \"face\", \"selector\": ...}（選取器對 tool_data 的本體解析）",
        },
        "tool_frame": {
            "type": "object",
            "description": (
                "tool=custom：定位草圖的座標系 {\"origin\": [x,y,z], \"x_dir\": [x,y,z], \"normal\": [x,y,z]}（來源零件座標）："
                "它所在的平面就是鈑金表面，本體要朝法向那一側長出去；省略＝來源零件自己的原點平面（上視，+Z）"
            ),
        },
        "tool_name": {"type": "string", "description": "tool=custom：來源零件的名稱（僅顯示用）"},
    },
    "required": ["face", "tool"],
    "additionalProperties": False,
}


def _position(ctx: BuildContext) -> tuple[float, float, float] | None:
    raw = ctx.feature.params.get("position")
    if raw is None:
        return None
    try:
        values = [float(ctx.table.evaluate(item)) for item in raw]
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的位置無效：{exc}") from None
    if len(values) != 3 or not all(math.isfinite(v) for v in values):
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的位置必須是三個有限的數字")
    return values[0], values[1], values[2]


def _custom_tool(ctx: BuildContext) -> forming.CustomTool:
    from shincad.kernel import imported

    params = ctx.feature.params
    name = ctx.feature.name
    data = params.get("tool_data")
    if not isinstance(data, str) or not data:
        raise FeatureError(f"特徵 {name!r}：自訂成形工具需要 tool_data（請用 forming_tool_from_part 從零件建立）")
    try:
        body = imported.unpack_shape(data)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：自訂成形工具的本體無法讀取：{exc}") from None
    remove: list[int] = []
    for ref in params.get("tool_faces") or []:
        try:
            remove.append(refs.resolve_face_reference(body, ref.get("selector")))
        except (StaleReferenceError, AttributeError) as exc:
            raise FeatureError(f"特徵 {name!r}：自訂成形工具的移除面失效：{exc}") from None
    frame = params.get("tool_frame")
    try:
        parsed = None if frame is None else tuple(tuple(float(c) for c in frame[key]) for key in ("origin", "x_dir", "normal"))
    except (KeyError, TypeError, ValueError):
        raise FeatureError(f"特徵 {name!r}：tool_frame 必須有 origin、x_dir、normal 三個向量") from None
    return forming.CustomTool(body, parsed, remove)  # type: ignore[arg-type]


def _build_forming_tool(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _SCHEMA)
    name = ctx.feature.name
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise FeatureError(f"特徵 {name!r}：需要先有鈑金實體（請先建立基材凸緣）")
    settings = sheet_settings(ctx)
    ref = ctx.feature.params["face"]
    if not isinstance(ref, dict) or ref.get("kind") != "face":
        raise FeatureError(f"特徵 {name!r} 的參數 'face' 必須是 face 參照，目前為 {ref!r}")
    try:
        face_index = refs.resolve_face_reference(shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise FeatureError(f"特徵 {name!r} 的面參照失效：{exc}") from None
    tool = ctx.choice("tool", forming.ALL_TOOLS, "dimple")
    custom = _custom_tool(ctx) if tool == forming.CUSTOM_TOOL else None
    try:
        result, info = forming.apply_forming(
            shape,
            face_index,
            tool,
            thickness=settings.thickness,
            position=_position(ctx),
            rotation=ctx.num("rotation"),
            flip=bool(ctx.feature.params.get("flip", False)),
            length=ctx.num("length"),
            width=ctx.num("width"),
            height=ctx.num("height"),
            angle=ctx.num("angle"),
            diameter=ctx.num("diameter"),
            taper=ctx.num("wall_angle"),
            custom=custom,
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None
    ctx.publish_resolved(
        {
            "tool": info.tool,
            "center": list(info.center),
            "normal": list(info.normal),
            "u": list(info.u),
            "v": list(info.v),
            "outline": [list(p) for p in info.outline],
            "flip": info.flip,
            "thickness": settings.thickness,
        }
    )
    return result


_TYPE = FeatureType(
    name=FORMING_TOOL,
    label="成形工具",
    schema=_SCHEMA,
    build=_build_forming_tool,
    description=(
        "成形工具（鈑金）：在鈑金的平面上壓出 louver 百葉窗、dimple 凸點、rib 壓筋、extruded_hole 抽牙孔、lance 卡榫。"
        "face 是要壓的鈑金表面，position 是工具中心 [x,y,z]（省略＝面中心），rotation 繞面法線旋轉，flip 往另一側壓。"
        "各工具的尺寸：louver 用 length／width／angle；dimple 用 diameter／height；rib 用 length／width／height／wall_angle；"
        "extruded_hole 用 diameter／height；lance 用 length／width／height／wall_angle；custom＝由另一個零件做成的自訂工具"
        "（工具本體站在定位草圖的平面上、可指定移除面，用 forming_tool_from_part 指令建立）。工具必須整個落在所選的面內。"
        "展平圖樣不會把成形處展平，只在平板上畫出它的外形輪廓與中心標記（DXF 的 FORMING 圖層）。板厚取自鈑金特徵。"
    ),
    label_for=lambda params: FORMING_LABELS.get(str(params.get("tool", "")), "成形工具"),
)


def register_sheetmetal_forming_features() -> None:
    """Register ``forming_tool``; idempotent."""
    register_feature_type(_TYPE, replace=True)


register_sheetmetal_forming_features()


# ---------------------------------------------------------------------------
# flat pattern: the sheet without the forming tools, plus one mark per tool
# ---------------------------------------------------------------------------


def forming_features(part) -> list[Feature]:  # type: ignore[no-untyped-def]
    """The forming-tool features of ``part`` that built (in tree order)."""
    found = []
    for feature in part.features:
        status = part.statuses.get(feature.id)
        if feature.type == FORMING_TOOL and not feature.suppressed and status is not None and status.state == "ok":
            found.append(feature)
    return found


def clean_shape(part):  # type: ignore[no-untyped-def]
    """The part's solid rebuilt with every forming tool suppressed (what the flat pattern unfolds)."""
    from shincad.core.document import Part

    temp = Part(part.id, part.name)
    temp.params = copy.deepcopy(part.params)
    temp.features = [
        dataclasses.replace(f, params=copy.deepcopy(f.params), suppressed=True) if f.type == FORMING_TOOL else
        dataclasses.replace(f, params=copy.deepcopy(f.params))
        for f in part.features
    ]
    temp.rollback = part.rollback
    temp._rebuild_uncached()  # noqa: SLF001
    return temp.shape


def _flat_point(matrix: np.ndarray, point: np.ndarray) -> tuple[float, float]:
    mapped = matrix[:3, :3] @ point + matrix[:3, 3]
    return float(mapped[0]), float(mapped[1])


def _locate(fp: FlatPattern, shape: cq.Shape, center: np.ndarray, normal: np.ndarray, thickness: float):  # type: ignore[no-untyped-def]
    """``(matrix, shift)`` of the unfolded planar face that carries ``center`` (shift: along -normal, 0 or T)."""
    infos = list_faces(shape)
    for shift in (0.0, thickness):
        target = center - normal * shift
        for index, matrix in fp.face_matrices.items():
            info = infos[index]
            if info.surface_type != "plane" or info.normal is None:
                continue
            n = np.array(info.normal)
            sign = 1.0 if shift == 0.0 else -1.0
            if float(n @ normal) * sign < 0.999:
                continue
            if abs(float((target - np.array(info.center)) @ n)) > 1e-4:
                continue
            if point_in_face(get_face(shape, index), (float(target[0]), float(target[1]), float(target[2])), tol=1e-4):
                return matrix, shift
    return None


def _mark_solids(mark: FlatMark, size: float) -> list[cq.Shape]:
    """Thin raised solids that draw ``mark`` in the 3D flat display: the outline as a ring and a centre cross."""
    solids: list[cq.Shape] = []
    line = max(size * 0.02, 0.15)
    try:
        wire = cq.Wire.makePolygon([cq.Vector(x, y, 0.0) for x, y in mark.outline], close=True)
        inner = wire.offset2D(-line, "intersection")[0]
        ring = cq.Face.makeFromWires(wire, [inner])
        solids.append(cq.Solid.extrudeLinear(ring, cq.Vector(0, 0, line)))
    except Exception:  # noqa: BLE001  (a footprint too small for a ring is drawn as a filled disc)
        pass
    cx, cy = mark.center
    arm = max(size * 0.35, 0.5)
    solids.append(cq.Solid.makeBox(2 * arm, line, line, cq.Vector(cx - arm, cy - line / 2.0, 0.0)))
    solids.append(cq.Solid.makeBox(line, 2 * arm, line, cq.Vector(cx - line / 2.0, cy - arm, 0.0)))
    return solids


def attach_marks(fp: FlatPattern, part, shape: cq.Shape) -> None:  # type: ignore[no-untyped-def]
    """Add one :class:`FlatMark` per forming tool of ``part`` to ``fp`` and draw them into ``fp.solid``.

    ``shape`` is the solid that ``fp`` was unfolded from (the part without forming tools).
    """
    extra: list[cq.Shape] = []
    for feature in forming_features(part):
        data = part.resolved.get(feature.id)
        if not data:
            continue
        center = np.array(data["center"], dtype=float)
        normal = np.array(data["normal"], dtype=float)
        thickness = float(data.get("thickness", fp.thickness))
        located = _locate(fp, shape, center, normal, thickness)
        if located is None:
            continue
        matrix, shift = located
        shifted = normal * shift
        outline = [_flat_point(matrix, np.array(p, dtype=float) - shifted) for p in data["outline"]]
        mark = FlatMark(
            tool=str(data["tool"]),
            center=_flat_point(matrix, center - shifted),
            outline=outline,
            label=FORMING_LABELS.get(str(data["tool"]), "成形工具"),
        )
        fp.marks.append(mark)
        xs, ys = [p[0] for p in outline], [p[1] for p in outline]
        extra.extend(_mark_solids(mark, max(max(xs) - min(xs), max(ys) - min(ys))))
    if extra:
        fp.solid = cq.Compound.makeCompound([*fp.solid.Solids(), *extra])
