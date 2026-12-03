"""Wave AB feature types: imported bodies, multibody editing and direct face editing.

- ``imported_body`` (輸入): a STEP / IGES solid stored in the project as BREP text, a feature without history.
- ``combine`` (組合), ``move_body`` (移動／複製本體), ``delete_body`` (刪除／保留本體): work on whole bodies.
- ``move_face`` (移動面), ``offset_face`` (偏移面), ``delete_face`` (刪除面): direct editing of faces.

Bodies are picked with ``{"kind": "body", "center": [x, y, z], "volume": v}`` references and faces with the usual
persistent face references, so the features keep working after an upstream dimension changes. ``split_body`` (分割)
lives in ``shincad.sketch.split_features`` because it can use a sketch as the tool.
"""

from __future__ import annotations

import math
from typing import Any

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.reference_features import LINE_REF_TEXT, resolve_line_ref
from shincad.core.solid_features import FACE_LIST_TEXT, _need_solid, _ref_array, _resolve_refs
from shincad.kernel import bodies as bodies_kernel
from shincad.kernel import direct_edit, imported
from shincad.kernel.booleans import fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

__all__ = [
    "BODY_LIST_TEXT",
    "COMBINE",
    "DELETE_BODY",
    "DELETE_FACE",
    "IMPORTED_BODY",
    "MOVE_BODY",
    "MOVE_FACE",
    "OFFSET_FACE",
    "register_body_features",
    "resolve_body_refs",
]

IMPORTED_BODY = "imported_body"
COMBINE = "combine"
MOVE_BODY = "move_body"
DELETE_BODY = "delete_body"
MOVE_FACE = "move_face"
OFFSET_FACE = "offset_face"
DELETE_FACE = "delete_face"

BODY_LIST_TEXT = (
    "本體參照清單，每筆 {\"kind\": \"body\", \"center\": [x, y, z], \"volume\": 體積}"
    "（center 是該本體目前的質心座標、volume 是體積，重建時靠它們認出同一個本體；"
    "零件有多個本體時 summary 的 bodies 列出每個本體的 center／volume，或在 3D 點選本體上的面／在特徵管理員的「實體」資料夾點選本體）"
)
_NUMBER = {"type": ["number", "string"]}
_VECTOR = {
    "type": "array",
    "items": _NUMBER,
    "minItems": 3,
    "maxItems": 3,
}


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def resolve_body_refs(ctx: BuildContext, key: str, *, required: bool = True) -> list[int]:
    """Indices of the bodies listed in ``params[key]`` on the current shape (no duplicates)."""
    items = ctx.feature.params.get(key) or []
    if not isinstance(items, list):
        raise _fail(ctx, f"參數 {key!r} 必須是本體參照清單")
    found: list[int] = []
    for position, ref in enumerate(items):
        try:
            index = bodies_kernel.resolve_body_reference(ctx.shape, ref)
        except StaleReferenceError as exc:
            raise _fail(ctx, f"參數 {key!r} 第 {position + 1} 個本體失效：{exc}") from None
        if index not in found:
            found.append(index)
    if required and not found:
        raise _fail(ctx, "請至少選一個本體")
    return found


def _vector(ctx: BuildContext, key: str, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    raw = ctx.feature.params.get(key)
    if raw is None:
        return default
    if not isinstance(raw, list) or len(raw) != 3:
        raise _fail(ctx, f"參數 {key!r} 必須是三個數值 [x, y, z]")
    values: list[float] = []
    for item in raw:
        try:
            value = ctx.table.evaluate(item)
        except Exception as exc:  # noqa: BLE001  (ParameterError and friends)
            raise _fail(ctx, f"參數 {key!r} 無效：{exc}") from None
        if not math.isfinite(value):
            raise _fail(ctx, f"參數 {key!r} 必須是有限數值")
        values.append(float(value))
    return (values[0], values[1], values[2])


def _rotation(ctx: BuildContext) -> tuple[tuple[float, float, float], tuple[float, float, float], float] | None:
    """(point, direction, degrees) from ``axis`` + ``angle``, or ``None`` without a turn."""
    params = ctx.feature.params
    angle = ctx.num("angle", 0.0) if "angle" in params else 0.0
    if abs(angle) < 1e-12:
        return None
    if not params.get("axis"):
        raise _fail(ctx, "要旋轉必須同時指定旋轉軸 axis（直線邊、基準軸或世界座標軸）")
    point, direction = resolve_line_ref(ctx, params["axis"], "參數 axis")
    return tuple(point), tuple(direction), angle  # type: ignore[return-value]


def _run(ctx: BuildContext, action, what: str):  # type: ignore[no-untyped-def]
    try:
        return action()
    except KernelError as exc:
        raise _fail(ctx, f"{what}失敗：{exc}") from None
    except StaleReferenceError as exc:
        raise _fail(ctx, f"{what}失敗：{exc}") from None


# ---------------------------------------------------------------------------
# imported body
# ---------------------------------------------------------------------------

_IMPORTED_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "data": {
            "type": "string",
            "description": "本體的幾何資料（BREP 文字經 zlib 壓縮再 base64）。由「檔案 → 開啟／插入 → STEP／IGES」或 part_import_file 指令產生，不要手寫",
        },
        "source": {"type": "string", "default": "", "description": "來源檔名（僅供顯示）"},
        "format": {"type": "string", "enum": ["step", "iges"], "default": "step", "description": "來源檔案格式（僅供顯示）"},
        "merge": {
            "type": "boolean",
            "default": False,
            "description": "零件已有實體時：false＝當成另一個獨立本體加入；true＝與既有實體聯集成一個本體",
        },
    },
    "required": ["data"],
    "additionalProperties": False,
}


def _build_imported(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _IMPORTED_SCHEMA)
    try:
        # a private copy: the decoded shape is cached, and the same file imported twice must give two bodies
        shape = imported.unpack_shape(ctx.feature.params["data"]).copy()
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    if ctx.shape is None or not ctx.shape.Solids():
        return shape
    if ctx.feature.params["merge"]:
        return _run(ctx, lambda: fuse(ctx.shape, shape, keep_small_solids=True), "與既有實體合併")
    return bodies_kernel.make_body_shape([*ctx.shape.Solids(), *shape.Solids()])


# ---------------------------------------------------------------------------
# combine
# ---------------------------------------------------------------------------

COMBINE_MODES = ("add", "subtract", "common")

_COMBINE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "mode": {
            "type": "string",
            "enum": list(COMBINE_MODES),
            "default": "add",
            "description": (
                "組合方式：add＝加入（把 bodies 聯集成一個本體，它們必須互相接觸或重疊）；"
                "subtract＝切除（從主要本體 main 扣掉 bodies 裡的其他本體）；common＝共同（只留 bodies 的交集）"
            ),
        },
        "bodies": _ref_array("要組合的本體。subtract 時是要被扣掉的本體（刀具）。" + BODY_LIST_TEXT, min_items=0),
        "main": {"type": "object", "description": "subtract 的主要本體（被切除的那個）：{\"kind\": \"body\", ...}"},
        "keep_tools": {"type": "boolean", "default": False, "description": "subtract：保留被扣掉的本體（預設會被消耗掉）"},
    },
    "required": ["bodies"],
    "additionalProperties": False,
}


def _build_combine(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _COMBINE_SCHEMA)
    shape = _need_solid(ctx)
    mode = ctx.choice("mode", COMBINE_MODES, "add")
    indices = resolve_body_refs(ctx, "bodies", required=False)
    main: int | None = None
    if mode == "subtract":
        if not ctx.feature.params.get("main"):
            raise _fail(ctx, "切除需要指定主要本體 main")
        try:
            main = bodies_kernel.resolve_body_reference(shape, ctx.feature.params["main"])
        except StaleReferenceError as exc:
            raise _fail(ctx, f"主要本體失效：{exc}") from None
        indices = [i for i in indices if i != main]
    if not indices and mode != "subtract":
        raise _fail(ctx, "請至少選兩個本體")
    return _run(
        ctx,
        lambda: bodies_kernel.combine_bodies(
            shape, mode, indices, main=main, keep_tools=bool(ctx.feature.params["keep_tools"])
        ),
        "組合本體",
    )


# ---------------------------------------------------------------------------
# move / copy / delete bodies
# ---------------------------------------------------------------------------

_MOVE_BODY_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "bodies": _ref_array("要移動或複製的本體。" + BODY_LIST_TEXT),
        "translate": {**_VECTOR, "default": [0, 0, 0], "description": "平移量 [dx, dy, dz]（mm，數值或參數運算式）"},
        "axis": {"type": "object", "description": "選填：旋轉軸，" + LINE_REF_TEXT},
        "angle": {**_NUMBER, "default": 0, "description": "繞 axis 旋轉的角度（度，右手定則）；0 表示不旋轉"},
        "copy": {"type": "boolean", "default": False, "description": "true＝複製（原本體保留，新增 count 份副本）；false＝移動"},
        "count": {"type": "integer", "default": 1, "minimum": 1, "maximum": 200, "description": "copy=true 時的副本數；第 k 份移動 k 倍的平移量與角度"},
    },
    "required": ["bodies"],
    "additionalProperties": False,
}


def _build_move_body(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _MOVE_BODY_SCHEMA)
    shape = _need_solid(ctx)
    indices = resolve_body_refs(ctx, "bodies")
    translate = _vector(ctx, "translate")
    rotate = _rotation(ctx)
    return _run(
        ctx,
        lambda: bodies_kernel.copy_move_bodies(
            shape,
            indices,
            translate=translate,
            rotate=rotate,
            copy=bool(ctx.feature.params["copy"]),
            count=int(ctx.feature.params["count"]),
        ),
        "移動／複製本體",
    )


_DELETE_BODY_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "bodies": _ref_array("要刪除的本體（keep=true 時是要保留的本體）。" + BODY_LIST_TEXT),
        "keep": {"type": "boolean", "default": False, "description": "true＝保留 bodies 裡的本體、刪掉其他本體；false＝刪除 bodies 裡的本體"},
    },
    "required": ["bodies"],
    "additionalProperties": False,
}


def _build_delete_body(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _DELETE_BODY_SCHEMA)
    shape = _need_solid(ctx)
    indices = resolve_body_refs(ctx, "bodies")
    return _run(
        ctx,
        lambda: bodies_kernel.delete_bodies(shape, indices, keep=bool(ctx.feature.params["keep"])),
        "刪除本體",
    )


# ---------------------------------------------------------------------------
# direct editing of faces
# ---------------------------------------------------------------------------

_MOVE_FACE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": _ref_array("要移動的面（同一個本體上的面；孔、凸台、凹槽的所有面一起選就是整個特徵一起移動）。" + FACE_LIST_TEXT),
        "translate": {**_VECTOR, "default": [0, 0, 0], "description": "平移量 [dx, dy, dz]（mm，數值或參數運算式）。互相平行的平面只依法向分量偏移（周圍的面跟著延伸／修剪）"},
        "axis": {"type": "object", "description": "選填：旋轉軸，" + LINE_REF_TEXT},
        "angle": {**_NUMBER, "default": 0, "description": "繞 axis 旋轉的角度（度）；0 表示不旋轉"},
    },
    "required": ["faces"],
    "additionalProperties": False,
}


def _build_move_face(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _MOVE_FACE_SCHEMA)
    shape = _need_solid(ctx)
    faces = _resolve_refs(ctx, "faces", "face")
    translate = _vector(ctx, "translate")
    rotate = _rotation(ctx)
    return _run(ctx, lambda: direct_edit.move_faces(shape, faces, translate=translate, rotate=rotate), "移動面")


_OFFSET_FACE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": _ref_array("要偏移的面（同一個本體上的面）。" + FACE_LIST_TEXT),
        "distance": {
            **_NUMBER,
            "description": "偏移距離（mm）：沿面的外法向，正值＝往外（材料變多，孔變小），負值＝往內；周圍的面跟著延伸／修剪。數值或參數運算式",
        },
    },
    "required": ["faces", "distance"],
    "additionalProperties": False,
}


def _build_offset_face(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _OFFSET_FACE_SCHEMA)
    shape = _need_solid(ctx)
    faces = _resolve_refs(ctx, "faces", "face")
    distance = ctx.num("distance")
    return _run(ctx, lambda: direct_edit.offset_faces(shape, faces, distance), "偏移面")


_DELETE_FACE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "faces": _ref_array("要刪除並修補的面（同一個本體上的面）。刪掉圓角面會回到尖角，刪掉孔壁會把孔補平，刪掉凸台的面會把凸台削掉。" + FACE_LIST_TEXT),
        "mode": {
            "type": "string",
            "enum": ["patch", "fill"],
            "default": "patch",
            "description": (
                "patch＝刪除並修補（預設）：周圍的面延伸到相交；fill＝刪除並填補：用貼合開口邊界的曲面把開口補起來"
                "（圓角面會被一個連接兩條邊的面取代，而不是回到尖角）"
            ),
        },
    },
    "required": ["faces"],
    "additionalProperties": False,
}


def _build_delete_face(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _DELETE_FACE_SCHEMA)
    shape = _need_solid(ctx)
    faces = _resolve_refs(ctx, "faces", "face")
    if ctx.choice("mode", ("patch", "fill"), "patch") == "fill":
        return _run(ctx, lambda: direct_edit.fill_faces(shape, faces), "刪除並填補")
    return _run(ctx, lambda: direct_edit.delete_faces(shape, faces), "刪除面")


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------


def _delete_label(params: dict[str, Any]) -> str:
    return "保留本體" if params.get("keep") else "刪除本體"


_TYPES = (
    FeatureType(
        name=IMPORTED_BODY,
        label="輸入",
        schema=_IMPORTED_SCHEMA,
        build=_build_imported,
        description=(
            "輸入的本體：把 STEP／IGES 檔的實體放進零件（沒有特徵歷程，之後的特徵可以繼續加工它）。"
            "data 是幾何資料，由「檔案 → 開啟／插入」或指令 part_import_file 建立。merge=false 時當成另一個本體。"
        ),
    ),
    FeatureType(
        name=COMBINE,
        label="組合",
        schema=_COMBINE_SCHEMA,
        build=_build_combine,
        description=(
            "組合本體：mode=add 把多個本體聯集成一個；subtract 從主要本體 main 扣掉 bodies；common 只留交集。"
            "本體用 {\"kind\": \"body\", \"center\", \"volume\"} 參照。"
        ),
    ),
    FeatureType(
        name=MOVE_BODY,
        label="移動/複製本體",
        schema=_MOVE_BODY_SCHEMA,
        build=_build_move_body,
        description="移動或複製本體：translate 平移，axis＋angle 旋轉；copy=true 時保留原本體並新增 count 份副本。",
    ),
    FeatureType(
        name=DELETE_BODY,
        label="刪除本體",
        schema=_DELETE_BODY_SCHEMA,
        build=_build_delete_body,
        description="刪除 bodies 的本體；keep=true 則只保留 bodies、刪掉其他本體（至少要留下一個）。",
        label_for=_delete_label,
    ),
    FeatureType(
        name=MOVE_FACE,
        label="移動面",
        schema=_MOVE_FACE_SCHEMA,
        build=_build_move_face,
        description=(
            "直接編輯：移動面。平行的平面沿法向偏移，周圍的面延伸／修剪；孔壁、凸台等整組面可平移或繞 axis 旋轉，整個特徵跟著移動。"
        ),
    ),
    FeatureType(
        name=OFFSET_FACE,
        label="偏移面",
        schema=_OFFSET_FACE_SCHEMA,
        build=_build_offset_face,
        description="直接編輯：把 faces 沿外法向偏移 distance（正＝材料變多），周圍的面跟著延伸／修剪；圓柱面偏移就是改半徑。",
    ),
    FeatureType(
        name=DELETE_FACE,
        label="刪除面",
        schema=_DELETE_FACE_SCHEMA,
        build=_build_delete_face,
        description=(
            "直接編輯：刪除並修補面。刪掉圓角面回到尖角、刪掉孔壁補平孔、刪掉凸台面削掉凸台；周圍的面延伸到相交為止。"
            "mode=fill 則是刪除並填補：用貼合開口邊界的曲面補起來。"
        ),
    ),
)


def register_body_features() -> None:
    """Register the wave AB feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_body_features()
