"""Threads (螺紋): ``cosmetic_thread`` (裝飾螺紋) and ``thread`` (螺紋, a modeled helical thread).

The cosmetic thread produces no geometry; it resolves to a *thread mark* (axis, diameters, length) that the viewport
draws as dashed circles and lines and that the drawing views show per ISO 6410 (thin 3/4 circle in the end view, thin
lines along the length in the side view). Tapped holes (``hole`` with ``hole_type=tapped``) yield the same marks.
:func:`thread_marks` collects all of them for a part.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import cadquery

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.solid_features import FACE_LIST_TEXT, hole_thread_spec
from shincad.kernel import patterns
from shincad.kernel import references as refs
from shincad.kernel import thread_data
from shincad.kernel import threads as kthreads
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import get_edge, get_face, list_edges

__all__ = [
    "COSMETIC_THREAD",
    "THREAD",
    "ThreadMark",
    "register_thread_features",
    "thread_marks",
]

COSMETIC_THREAD = "cosmetic_thread"
THREAD = "thread"
Vec3 = tuple[float, float, float]

_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"
_SIZES = [*thread_data.METRIC_SIZES, *thread_data.PIPE_SIZES]
_KINDS = ("auto", "external", "internal")

_TARGET = {
    "type": "object",
    "description": (
        "螺紋所在的圓柱面（外螺紋＝圓柱凸台的側面、內螺紋＝孔壁）：{\"kind\": \"face\", \"selector\": <面選取器>}；"
        "也可以給圓柱面的圓形邊 {\"kind\": \"edge\", \"selector\": …}，螺紋就從這條邊開始。" + FACE_LIST_TEXT
    ),
}


def _thread_properties(*, with_class: bool) -> dict[str, Any]:
    props: dict[str, Any] = {
        "target": _TARGET,
        "size": {
            "type": "string",
            "enum": _SIZES,
            "description": "螺紋規格：ISO 公制 M2～M24 或 ISO 7 錐管螺紋 Rc1/8～Rc2；省略時依圓柱直徑自動選最接近的公制規格",
        },
        "series": {
            "type": "string",
            "enum": ["coarse", "fine"],
            "default": "coarse",
            "description": "公制螺紋系列：coarse 粗牙（預設）、fine 細牙",
        },
        "pitch": {**_NUMBER, "description": "選填：自訂螺距（mm），覆寫 series 的標準螺距；" + _NUMBER_TEXT},
        "thread_kind": {
            "type": "string",
            "enum": list(_KINDS),
            "default": "auto",
            "description": "auto＝依圓柱面方向判斷（凸台＝外螺紋、孔壁＝內螺紋）；也可強制 external／internal",
        },
        "end": {
            "type": "string",
            "enum": ["blind", "through_all"],
            "default": "blind",
            "description": "blind＝螺紋長度 length；through_all＝沿整個圓柱面",
        },
        "length": {**_NUMBER, "description": "end=blind 的螺紋長度（mm，從起始端算起，不可超過圓柱面長度）；" + _NUMBER_TEXT},
        "reverse": {
            "type": "boolean",
            "default": False,
            "description": "反向：改從圓柱面的另一端開始（目標是邊時，改往另一個方向；通常不需要）",
        },
    }
    if with_class:
        props["thread_class"] = {
            "type": "string",
            "description": "公差等級（外螺紋預設 6g、內螺紋預設 6H），只寫在標註裡",
        }
    return props


_COSMETIC_SCHEMA: dict = {
    "type": "object",
    "properties": _thread_properties(with_class=True),
    "required": ["target"],
    "additionalProperties": False,
}

_THREAD_SCHEMA: dict = {
    "type": "object",
    "properties": {
        **_thread_properties(with_class=False),
        "mode": {
            "type": "string",
            "enum": ["cut", "add"],
            "default": "cut",
            "description": (
                "cut＝切除螺紋溝（預設；外螺紋時圓柱面是大徑、內螺紋時孔是攻牙底孔）；"
                "add＝長出螺紋牙（外螺紋時圓柱面是小徑、內螺紋時孔是大徑）"
            ),
        },
        "left_hand": {"type": "boolean", "default": False, "description": "true＝左旋螺紋（預設右旋）"},
    },
    "required": ["target"],
    "additionalProperties": False,
}


def _fail(ctx: BuildContext, message: str) -> FeatureError:
    return FeatureError(f"特徵 {ctx.feature.name!r}：{message}")


def _need_solid(ctx: BuildContext) -> cadquery.Shape:
    if ctx.shape is None or not ctx.shape.Solids():
        raise _fail(ctx, "需要先有實體（請先建立伸長或旋轉等特徵）")
    return ctx.shape


def _target_face(ctx: BuildContext, shape: cadquery.Shape) -> tuple[cadquery.Face, cadquery.Edge | None]:
    ref = ctx.feature.params.get("target")
    if not isinstance(ref, dict) or ref.get("kind") not in ("face", "edge"):
        raise _fail(ctx, f"參數 'target' 必須是 face 或 edge 參照，目前為 {ref!r}")
    try:
        if ref["kind"] == "face":
            return get_face(shape, refs.resolve_face_reference(shape, ref.get("selector"))), None
        edge_index = refs.resolve_edge_reference(shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise _fail(ctx, f"參數 'target' 失效：{exc}") from None
    for face_index in list_edges(shape)[edge_index].face_indices:
        face = get_face(shape, face_index)
        if face.geomType() == "CYLINDER":
            return face, get_edge(shape, edge_index)
    raise _fail(ctx, "所選的邊沒有相鄰的圓柱面，無法決定螺紋位置")


def _carrier(ctx: BuildContext, shape: cadquery.Shape) -> tuple[kthreads.CylinderInfo, bool]:
    face, edge = _target_face(ctx, shape)
    try:
        info = kthreads.cylinder_info(face, start_edge=edge, reverse=bool(ctx.feature.params.get("reverse", False)))
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None
    kind = ctx.choice("thread_kind", _KINDS, "auto")
    internal = (not info.external) if kind == "auto" else kind == "internal"
    return info, internal


def _spec(ctx: BuildContext, info: kthreads.CylinderInfo, internal: bool) -> thread_data.ThreadSpec:
    params = ctx.feature.params
    series = ctx.choice("series", ("coarse", "fine"), "coarse")
    pitch = ctx.positive("pitch") if "pitch" in params else None
    try:
        if "size" in params:
            if str(params["size"]).startswith("Rc"):
                return thread_data.pipe_spec(str(params["size"]))
            return thread_data.metric_spec(str(params["size"]), series, pitch)
        diameter = 2.0 * info.radius
        best, error = None, math.inf
        for size in thread_data.METRIC_SIZES:
            spec = thread_data.metric_spec(size, series)
            reference = spec.tap_drill if internal else spec.major
            if abs(reference - diameter) < error:
                best, error = size, abs(reference - diameter)
        if best is None or error > 0.5:
            raise thread_data.ThreadError(f"圓柱直徑 {diameter:g} mm 找不到對應的公制螺紋，請指定 size")
        return thread_data.metric_spec(best, series, pitch)
    except thread_data.ThreadError as exc:
        raise _fail(ctx, str(exc)) from None


def _length(ctx: BuildContext, info: kthreads.CylinderInfo) -> tuple[float, bool]:
    if ctx.choice("end", ("blind", "through_all"), "blind") == "through_all":
        return info.length, True
    if "length" not in ctx.feature.params:
        raise _fail(ctx, "end 為 blind 時必須提供 length")
    length = ctx.positive("length")
    if length > info.length + 1e-6:
        raise _fail(ctx, f"螺紋長度 {length:g} mm 超過圓柱面的長度 {info.length:g} mm")
    return length, False


# ---------------------------------------------------------------------------
# cosmetic thread
# ---------------------------------------------------------------------------


def _build_cosmetic(ctx: BuildContext) -> dict:
    ctx = _build_context(ctx, _COSMETIC_SCHEMA)
    shape = _need_solid(ctx)
    info, internal = _carrier(ctx, shape)
    spec = _spec(ctx, info, internal)
    length, _ = _length(ctx, info)
    cls = ctx.feature.params.get("thread_class") or ("" if spec.tapered else ("6H" if internal else "6g"))
    label = spec.designation + (f"-{cls}" if cls else "")
    return {
        "kind": "thread_mark",
        "origin": list(info.origin),
        "axis": list(info.axis),
        "major": spec.major,
        "minor": spec.minor_internal if internal else spec.minor_external,
        "pitch": spec.pitch,
        "length": length,
        "internal": internal,
        "designation": spec.designation,
        "label": label,
    }


# ---------------------------------------------------------------------------
# modeled thread
# ---------------------------------------------------------------------------


def _build_thread(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _THREAD_SCHEMA)
    shape = _need_solid(ctx)
    info, internal = _carrier(ctx, shape)
    spec = _spec(ctx, info, internal)
    if spec.tapered:
        raise _fail(ctx, "模型化螺紋不支援錐管螺紋；請用攻牙孔（pipe_tapped）或裝飾螺紋")
    length, through = _length(ctx, info)
    add = ctx.choice("mode", ("cut", "add"), "cut") == "add"
    try:
        return kthreads.apply_thread(
            shape,
            origin=info.origin,
            direction=info.axis,
            radius=info.radius,
            pitch=spec.pitch,
            length=length,
            internal=internal,
            add=add,
            left_hand=bool(ctx.feature.params.get("left_hand", False)),
            through=through,
        )
    except KernelError as exc:
        raise _fail(ctx, str(exc)) from None


# ---------------------------------------------------------------------------
# thread marks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ThreadMark:
    """A cosmetic thread as geometry: ``origin`` is the centre of the start circle, ``axis`` runs along the thread."""

    feature_id: str
    origin: Vec3
    axis: Vec3
    major: float
    minor: float
    length: float
    internal: bool
    label: str

    @property
    def end(self) -> Vec3:
        return (
            self.origin[0] + self.axis[0] * self.length,
            self.origin[1] + self.axis[1] * self.length,
            self.origin[2] + self.axis[2] * self.length,
        )


_PATTERNS = ("linear_pattern", "circular_pattern", "mirror")


def _evaluate(part, value) -> float | None:  # type: ignore[no-untyped-def]
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(part.params.evaluate(value))
        except Exception:  # noqa: BLE001
            return None
    return None


def _removed_solids(part, feature) -> list[cadquery.Shape]:  # type: ignore[no-untyped-def]
    """The solids a feature removed, including what the patterns of it removed."""
    before, after = part.traces[feature.id]
    out = [s for s in (patterns.feature_delta(before, after).removed or cadquery.Compound.makeCompound([])).Solids()]
    for other in part.features:
        if other.type not in _PATTERNS or other.id not in part.traces or other.suppressed:
            continue
        if other.params.get("target", "features") != "features" or feature.id not in (other.params.get("features") or []):
            continue
        delta = patterns.feature_delta(*part.traces[other.id]).removed
        if delta is not None:
            out += list(delta.Solids())
    return out


def _hole_marks(part, feature) -> list[ThreadMark]:  # type: ignore[no-untyped-def]
    params = feature.params
    try:
        spec = hole_thread_spec(params)
    except thread_data.ThreadError:
        return []
    if spec is None or params.get("cosmetic", True) is False:
        return []
    trace = part.traces.get(feature.id)
    face_ref = params.get("face")
    if trace is None or trace[0] is None or not isinstance(face_ref, dict):
        return []
    before = trace[0]
    try:
        normal = refs.face_plane_frame(before, refs.resolve_face_reference(before, face_ref.get("selector"))).normal
        solids = _removed_solids(part, feature)
    except (KernelError, StaleReferenceError):
        return []
    through = params.get("end") == "through_all"
    marks: list[ThreadMark] = []
    for solid in solids:
        heights = [v.X * normal[0] + v.Y * normal[1] + v.Z * normal[2] for v in solid.Vertices()]
        if not heights:
            continue
        top, bottom = max(heights), min(heights)
        c = solid.Center()
        lift = top - (c.x * normal[0] + c.y * normal[1] + c.z * normal[2])
        origin = (c.x + normal[0] * lift, c.y + normal[1] * lift, c.z + normal[2] * lift)
        depth = top - bottom
        if through:
            length = depth
        else:
            requested = _evaluate(part, params.get("thread_depth")) if "thread_depth" in params else None
            length = min(requested if requested else 0.8 * depth, depth)
        marks.append(
            ThreadMark(
                feature.id, origin, (-normal[0], -normal[1], -normal[2]), spec.major,
                spec.minor_internal, length, True, spec.designation,
            )
        )
    return marks


def thread_marks(part) -> list[ThreadMark]:  # type: ignore[no-untyped-def]
    """All cosmetic threads of the part's built features: cosmetic thread features and tapped holes."""
    out: list[ThreadMark] = []
    for feature in part.features:
        status = part.statuses.get(feature.id)
        if feature.suppressed or status is None or status.state != "ok":
            continue
        if feature.type == COSMETIC_THREAD:
            data = part.resolved.get(feature.id)
            if isinstance(data, dict) and data.get("kind") == "thread_mark":
                out.append(
                    ThreadMark(
                        feature.id, tuple(data["origin"]), tuple(data["axis"]), float(data["major"]), float(data["minor"]),  # type: ignore[arg-type]
                        float(data["length"]), bool(data["internal"]), str(data["label"]),
                    )
                )
        elif feature.type == "hole":
            out += _hole_marks(part, feature)
    return out


def marks_of(parts: Iterable) -> list[ThreadMark]:  # type: ignore[no-untyped-def]
    """Marks of several parts (convenience for assemblies)."""
    return [mark for part in parts for mark in thread_marks(part)]


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_TYPES = (
    FeatureType(
        name=COSMETIC_THREAD,
        label="裝飾螺紋",
        schema=_COSMETIC_SCHEMA,
        build=_build_cosmetic,
        produces_geometry=False,
        description=(
            "裝飾螺紋：在圓柱面（外螺紋＝凸台側面、內螺紋＝孔壁）或其圓形邊上加螺紋註記，不改變實體。"
            "3D 內以虛線圓與線表示，工程圖依 ISO 6410 畫（端視圖細線 3/4 圓、側視圖沿長度的細線）。"
            "size 為公制 M2～M24（或 Rc 錐管螺紋；省略則依直徑自動選）、series 粗牙／細牙、end＝blind 用 length 或 through_all、thread_class 公差等級。"
        ),
    ),
    FeatureType(
        name=THREAD,
        label="螺紋",
        schema=_THREAD_SCHEMA,
        build=_build_thread,
        description=(
            "螺紋：沿圓柱面做真正的螺旋螺紋（ISO 60 度牙形，掃出螺旋後與實體切除或聯集）。"
            "mode=cut 切螺紋溝（外螺紋時圓柱面是大徑、內螺紋時孔要先鑽成攻牙底孔直徑）、mode=add 長出螺紋牙。"
            "size／series／pitch 決定螺距，end＝blind 用 length 或 through_all，left_hand 為左旋。不支援錐管螺紋；螺紋較長時重建較慢。"
        ),
    ),
)


def register_thread_features() -> None:
    """Register the thread feature types; idempotent."""
    for feature_type in _TYPES:
        register_feature_type(feature_type, replace=True)


register_thread_features()
