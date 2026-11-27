"""Semantic face/edge selectors driven by JSON-serializable specs.

A selector spec is a plain-JSON dict::

    {"filters": [<filter>, ...],     # applied in order to the candidate set
     "pick": "all",                  # optional, default "all"; also {"nth": n}
                                     # or {"nearest": [x, y, z]} (closest centre)
     "expect": {"min": 1, "max": 2}, # optional count check on the final result
     "allow_empty": False}           # optional, default False

Each filter is a single-key dict narrowing the candidate set (initially all
faces/edges of the shape). Indices returned by :func:`select_faces` /
:func:`select_edges` match the ``index`` fields of the
:mod:`shincad.kernel.topology` listings.

``expect`` always applies to the final result. ``allow_empty`` only exempts
the empty-result failure: with ``allow_empty`` and empty filters output the
result is ``[]``, and a subsequent ``expect`` check is still validated against
it (an expect contradiction still fails).
"""

from __future__ import annotations

import math
from typing import NoReturn

import cadquery

from shincad.kernel.errors import SelectorError
from shincad.kernel.topology import EdgeInfo, FaceInfo, list_edges, list_faces

_REL_TOL = 1e-9
_EXTREME_TOL = 1e-6
_ANGLE_TOL = 1.0
_MAX_DEPTH = 8
# extra slack when comparing measured angles (degrees); acos-side rounding can
# push a geometrically near-zero angle past a strict numeric bound
_ANGLE_EPS = 1e-6
# length cap for echoing user values inside error messages
_REPR_LIMIT = 60
# counts/indices beyond this magnitude are rejected up front; huge ints later
# crash float conversion in messages and comparisons with OverflowError
_INT_LIMIT = 10**9
# nesting-independent cap on logical selector/filter dict visits per run;
# shared child dicts make tiny specs walk a huge DAG of logical nodes
_NODE_BUDGET = 10_000
# max |component| below this cannot carry direction information without
# underflow; treat as zero vector instead of rescaling
_DIR_MIN_SCALE = 1e-300

_SIDE_DEFS = {
    "top": (0.0, 0.0, 1.0),
    "bottom": (0.0, 0.0, -1.0),
    "front": (0.0, -1.0, 0.0),
    "back": (0.0, 1.0, 0.0),
    "right": (1.0, 0.0, 0.0),
    "left": (-1.0, 0.0, 0.0),
}
_AXIS_NAMES = {"x": 0, "y": 1, "z": 2}
_CARDINAL_DIRS = {
    "+X": (1.0, 0.0, 0.0),
    "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0),
    "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0),
    "-Z": (0.0, 0.0, -1.0),
}
_FACE_SURFACE_TYPES = {"plane", "cylinder", "cone", "sphere", "torus", "bspline", "other"}
_EDGE_CURVE_TYPES = {"line", "circle", "ellipse", "bspline", "other"}

_FACE_FILTER_KEYS = {
    "type",
    "normal",
    "axis_parallel",
    "area",
    "radius",
    "extreme",
    "side",
    "near",
    "in_box",
    "adjacent_to",
    "index",
    "not",
}
_EDGE_FILTER_KEYS = {
    "type",
    "direction",
    "length",
    "radius",
    "extreme",
    "near",
    "in_box",
    "on_face",
    "between_faces",
    "index",
    "not",
}
_RANGE_KEYS = {"area", "length", "radius"}
_TOP_KEYS = {"filters", "pick", "expect", "allow_empty"}
_PICK_STRINGS = {"all", "first", "last", "largest", "smallest"}


def _short(value: object) -> str:
    """Repr ``value`` for error messages without dumping huge payloads."""
    try:
        text = repr(value)
    except Exception:
        return "<無法顯示>"
    if len(text) > _REPR_LIMIT:
        text = text[:_REPR_LIMIT] + "…"
    return text


def _format_keys(keys: object) -> str:
    """Echo unknown dict keys (repr-truncated, sorted) for error messages."""
    return "、".join(sorted(_short(key) for key in keys))


def _fail(message: str) -> NoReturn:
    raise SelectorError(message)


class _Budget:
    """Counter capping visited selector/filter dicts to bound DAG specs."""

    __slots__ = ("_left",)

    def __init__(self, limit: int = _NODE_BUDGET) -> None:
        self._left = limit

    def spend(self) -> None:
        self._left -= 1
        if self._left < 0:
            _fail(f"選取規格過於複雜：訪問節點數超過上限 {_NODE_BUDGET}")


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def _is_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        # huge ints cannot convert to float; NaN/inf are not finite either way
        return False


def _check_number(value: object, context: str) -> float:
    if not _is_number(value):
        _fail(f"{context} 必須是有限數值，目前為 {_short(value)}")
    return float(value)  # type: ignore[arg-type]


def _check_nonnegative(value: object, context: str) -> float:
    number = _check_number(value, context)
    if number < 0:
        _fail(f"{context} 不可為負，目前為 {_short(value)}")
    return number


def _check_range(
    value: object,
    context: str,
    *,
    nonnegative: bool,
) -> tuple[float | None, float | None]:
    if not isinstance(value, dict) or not value:
        _fail(f"{context} 必須是包含 min/max 的 dict，目前為 {_short(value)}")
    assert isinstance(value, dict)
    unknown = set(value) - {"min", "max"}
    if unknown:
        _fail(f"{context} 含未知的鍵：{_format_keys(unknown)}")
    has_min = "min" in value
    has_max = "max" in value
    if not has_min and not has_max:
        _fail(f"{context} 至少要有 min 或 max 其中一個")
    check = _check_nonnegative if nonnegative else _check_number
    lo: float | None = check(value["min"], f"{context} 的 min") if has_min else None
    hi: float | None = check(value["max"], f"{context} 的 max") if has_max else None
    if lo is not None and hi is not None and lo > hi:
        _fail(f"{context} 的 min（{lo!r}）不可大於 max（{hi!r}）")
    return lo, hi


def _check_point(value: object, context: str) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail(f"{context} 必須是長度 3 的數值 list，目前為 {_short(value)}")
    assert isinstance(value, (list, tuple))
    return tuple(  # type: ignore[return-value]
        _check_number(component, f"{context}[{i}]") for i, component in enumerate(value)
    )


def _check_direction(value: object, context: str) -> tuple[float, float, float]:
    if isinstance(value, str):
        if value not in _CARDINAL_DIRS:
            _fail(f"{context} 必須是 ±X/±Y/±Z 或長度 3 的數值 list，目前為 {_short(value)}")
        return _CARDINAL_DIRS[value]
    vec = _check_point(value, context)
    scale = max(abs(vec[0]), abs(vec[1]), abs(vec[2]))
    if scale < _DIR_MIN_SCALE:
        # rescaling before hypot keeps huge inputs finite and floats tiny but
        # directional vectors up to unit scale; below _DIR_MIN_SCALE the
        # remaining magnitude cannot carry direction information
        _fail(f"{context} 不可為零向量，目前為 {_short(value)}")
    scaled = (vec[0] / scale, vec[1] / scale, vec[2] / scale)
    length = math.hypot(scaled[0], scaled[1], scaled[2])
    return (scaled[0] / length, scaled[1] / length, scaled[2] / length)


def _check_angle_tol(value: object, context: str) -> float:
    number = _check_number(value, context)
    if number < 0 or number > 90:
        _fail(f"{context} 必須在 0~90 度範圍內，目前為 {_short(value)}")
    return number


def _check_dir_param(spec: dict, context: str) -> tuple[tuple[float, float, float], float]:
    unknown = set(spec) - {"dir", "angle_tol"}
    if unknown:
        _fail(f"{context} 含未知的鍵：{_format_keys(unknown)}")
    if "dir" not in spec:
        _fail(f"{context} 缺少 dir")
    direction = _check_direction(spec["dir"], f"{context} 的 dir")
    tol = _check_angle_tol(spec.get("angle_tol", _ANGLE_TOL), f"{context} 的 angle_tol")
    return direction, tol


def _check_string_types(value: object, context: str, allowed: set[str]) -> set[str]:
    if isinstance(value, str):
        names = [value]
    elif isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        names = list(value)
    else:
        _fail(f"{context} 必須是字串或字串 list，目前為 {_short(value)}")
    for name in names:
        if name not in allowed:
            _fail(f"{context} 含未知類別 {_short(name)}（可用：{sorted(allowed)}）")
    return set(names)


def _check_index_list(value: object, context: str) -> list[int]:
    if not isinstance(value, list) or not value:
        _fail(f"{context} 必須是非空整數 list，目前為 {_short(value)}")
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            _fail(f"{context} 內含非整數：{_short(item)}")
        if abs(item) > _INT_LIMIT:
            _fail(f"{context} 內含數值過大的編號：{_short(item)}")
    return list(value)  # type: ignore[return-value]


def _check_pick(value: object, context: str) -> object:
    if isinstance(value, str) and value in _PICK_STRINGS:
        return value
    if isinstance(value, dict):
        unknown = set(value) - {"nth", "nearest"}
        if unknown:
            _fail(f"{context} 含未知的鍵：{_format_keys(unknown)}")
        if "nearest" in value:
            if len(value) != 1:
                _fail(f"{context} 的 nearest 不可與其他鍵並用")
            return _check_point(value["nearest"], f"{context} 的 nearest")
        if "nth" not in value:
            _fail(f"{context} dict 必須剛好是 {{\"nth\": n}}")
        nth = value["nth"]
        if isinstance(nth, bool) or not isinstance(nth, int):
            _fail(f"{context} 的 nth 必須是非負整數，目前為 {_short(nth)}")
        if abs(nth) > _INT_LIMIT:
            _fail(f"{context} 的 nth 數值過大：{_short(nth)}")
        if nth < 0:
            _fail(f"{context} 的 nth 不可為負，目前為 {_short(nth)}")
        return nth
    _fail(f"{context} 必須是字串或 {{\"nth\": n}}，目前為 {_short(value)}")


def _check_expect(value: object, context: str) -> tuple[int | None, int | None]:
    """Validate and normalize an ``expect`` spec into integer bounds."""
    if not isinstance(value, dict) or not value:
        _fail(f"{context} 必須是包含 min/max 的 dict，目前為 {_short(value)}")
    assert isinstance(value, dict)
    unknown = set(value) - {"min", "max"}
    if unknown:
        _fail(f"{context} 含未知的鍵：{_format_keys(unknown)}")
    has_min = "min" in value
    has_max = "max" in value
    if not has_min and not has_max:
        _fail(f"{context} 至少要有 min 或 max 其中一個")

    def _check_count(raw: object, where: str) -> int | None:
        count: int
        if isinstance(raw, bool) or not isinstance(raw, int):
            if not _is_number(raw):
                _fail(f"{where} 必須是非負整數，目前為 {_short(raw)}")
            number = float(raw)  # type: ignore[arg-type]
            if abs(number) > _INT_LIMIT:
                _fail(f"{where} 數值過大：{_short(raw)}")
            if not number.is_integer():
                _fail(f"{where} 必須是非負整數，目前為 {_short(raw)}")
            count = int(number)
        else:
            count = raw
        if abs(count) > _INT_LIMIT:
            _fail(f"{where} 數值過大：{_short(raw)}")
        if count < 0:
            _fail(f"{where} 不可為負，目前為 {_short(raw)}")
        return count

    lo = _check_count(value["min"], f"{context} 的 min") if has_min else None
    hi = _check_count(value["max"], f"{context} 的 max") if has_max else None
    if lo is not None and hi is not None and lo > hi:
        _fail(f"{context} 的 min（{lo!r}）不可大於 max（{hi!r}）")
    return lo, hi


def _check_filter_value(key: str, value: object, kind: str, context: str, depth: int, budget: _Budget) -> None:
    allowed = _FACE_FILTER_KEYS if kind == "face" else _EDGE_FILTER_KEYS
    if key not in allowed:
        _fail(f"{context} 是未知的篩選器（可用：{sorted(allowed)}）")
    if key == "type":
        allowed_types = _FACE_SURFACE_TYPES if kind == "face" else _EDGE_CURVE_TYPES
        _check_string_types(value, f"{context} 的 type", allowed_types)
    elif key in ("normal", "axis_parallel"):
        if not isinstance(value, dict):
            _fail(f"{context} 的 {key} 必須是 dict，目前為 {_short(value)}")
        _check_dir_param(value, f"{context} 的 {key}")
    elif key in _RANGE_KEYS:
        _check_range(value, f"{context} 的 {key}", nonnegative=True)
    elif key == "direction":
        if not isinstance(value, dict):
            _fail(f"{context} 的 direction 必須是 dict，目前為 {_short(value)}")
        unknown = set(value) - {"dir", "angle_tol"}
        if unknown:
            _fail(f"{context} 的 direction 含未知的鍵：{_format_keys(unknown)}")
        if "dir" not in value:
            _fail(f"{context} 的 direction 缺少 dir")
        raw = value["dir"]
        _check_angle_tol(value.get("angle_tol", _ANGLE_TOL), f"{context} 的 direction.angle_tol")
        if isinstance(raw, str) and raw in ("vertical", "horizontal"):
            return
        _check_direction(raw, f"{context} 的 direction.dir")
    elif key == "extreme":
        if not isinstance(value, dict):
            _fail(f"{context} 的 extreme 必須是 dict，目前為 {_short(value)}")
        unknown = set(value) - {"axis", "end", "tol"}
        if unknown:
            _fail(f"{context} 的 extreme 含未知的鍵：{_format_keys(unknown)}")
        if not isinstance(value.get("axis"), str) or value["axis"] not in _AXIS_NAMES:
            _fail(f"{context} 的 extreme.axis 必須是 'x'、'y' 或 'z'，目前為 {_short(value.get('axis'))}")
        if not isinstance(value.get("end"), str) or value["end"] not in ("min", "max"):
            _fail(f"{context} 的 extreme.end 必須是 'min' 或 'max'，目前為 {_short(value.get('end'))}")
        if "tol" in value:
            _check_nonnegative(value["tol"], f"{context} 的 extreme.tol")
    elif key == "side":
        if not isinstance(value, str) or value not in _SIDE_DEFS:
            _fail(f"{context} 的 side 必須是 {sorted(_SIDE_DEFS)} 之一，目前為 {_short(value)}")
    elif key == "near":
        if not isinstance(value, dict):
            _fail(f"{context} 的 near 必須是 dict，目前為 {_short(value)}")
        unknown = set(value) - {"point", "dist"}
        if unknown:
            _fail(f"{context} 的 near 含未知的鍵：{_format_keys(unknown)}")
        if "point" not in value or "dist" not in value:
            _fail(f"{context} 的 near 需要 point 與 dist")
        _check_point(value["point"], f"{context} 的 near.point")
        _check_nonnegative(value["dist"], f"{context} 的 near.dist")
    elif key == "in_box":
        if not isinstance(value, dict):
            _fail(f"{context} 的 in_box 必須是 dict，目前為 {_short(value)}")
        unknown = set(value) - {"min", "max"}
        if unknown:
            _fail(f"{context} 的 in_box 含未知的鍵：{_format_keys(unknown)}")
        if "min" not in value or "max" not in value:
            _fail(f"{context} 的 in_box 需要 min 與 max")
        _check_point(value["min"], f"{context} 的 in_box.min")
        _check_point(value["max"], f"{context} 的 in_box.max")
    elif key == "index":
        _check_index_list(value, f"{context} 的 index")
    elif key == "adjacent_to":
        if kind != "face":
            _fail(f"{context}：邊選取器不支援 adjacent_to 篩選器")
        if depth + 1 > _MAX_DEPTH:
            _fail(f"{context}：篩選器巢狀層數過深")
        _check_selector_dict(value, "face", f"{context} 的 adjacent_to", depth + 1, budget)  # type: ignore[arg-type]
    elif key == "on_face":
        if kind != "edge":
            _fail(f"{context}：面選取器不支援 on_face 篩選器")
        if depth + 1 > _MAX_DEPTH:
            _fail(f"{context}：篩選器巢狀層數過深")
        _check_selector_dict(value, "face", f"{context} 的 on_face", depth + 1, budget)  # type: ignore[arg-type]
    elif key == "between_faces":
        if kind != "edge":
            _fail(f"{context}：面選取器不支援 between_faces 篩選器")
        if not isinstance(value, list) or len(value) != 2:
            _fail(f"{context} 的 between_faces 必須是兩個面選取器的 list，目前為 {_short(value)}")
        if depth + 1 > _MAX_DEPTH:
            _fail(f"{context}：篩選器巢狀層數過深")
        for position, sub in enumerate(value, start=1):
            if not isinstance(sub, dict):
                _fail(f"{context} 的 between_faces 第 {position} 項必須是面選取器 dict，目前為 {_short(sub)}")
            _check_selector_dict(sub, "face", f"{context} 的 between_faces 第 {position} 項", depth + 1, budget)  # type: ignore[arg-type]
    elif key == "not":
        if not isinstance(value, dict):
            _fail(f"{context} 的 not 必須是篩選器 dict，目前為 {_short(value)}")
        if depth + 1 > _MAX_DEPTH:
            _fail(f"{context}：篩選器巢狀層數過深")
        _check_filter_entry(value, kind, f"{context} 的 not", depth + 1, budget)  # type: ignore[arg-type]


def _check_filter_entry(item: object, kind: str, context: str, depth: int, budget: _Budget) -> None:
    if not isinstance(item, dict):
        _fail(f"{context} 必須是 dict，目前為 {_short(item)}")
    assert isinstance(item, dict)
    budget.spend()
    if len(item) != 1:
        _fail(f"{context} 必須剛好只有一個鍵，目前為 {_format_keys(item)}")
    key = next(iter(item))
    _check_filter_value(key, item[key], kind, context, depth, budget)


def _check_selector_dict(spec: object, kind: str, context: str, depth: int, budget: _Budget) -> None:
    if not isinstance(spec, dict):
        _fail(f"{context} 必須是選取器 dict，目前為 {_short(spec)}")
    assert isinstance(spec, dict)
    budget.spend()
    unknown = set(spec) - _TOP_KEYS
    if unknown:
        _fail(f"{context} 含未知的頂層鍵：{_format_keys(unknown)}")
    if "allow_empty" in spec and not isinstance(spec["allow_empty"], bool):
        _fail(f"{context} 的 allow_empty 必須是 bool")
    if "pick" in spec:
        _check_pick(spec["pick"], f"{context} 的 pick")
    if "expect" in spec:
        _check_expect(spec["expect"], f"{context} 的 expect")
    filters = spec.get("filters", [])
    if not isinstance(filters, list):
        _fail(f"{context} 的 filters 必須是篩選器 list，目前為 {_short(filters)}")
    for position, item in enumerate(filters, start=1):
        _check_filter_entry(item, kind, f"{context} 的第 {position} 個篩選器", depth, budget)


def validate_selector(kind: str, spec: object) -> None:
    """Validate selector structure and types; geometry is not touched.

    Raises :class:`SelectorError` on any malformed input. ``kind`` must be
    ``"face"`` or ``"edge"``.
    """
    if kind not in ("face", "edge"):
        _fail(f"kind 必須是 'face' 或 'edge'，目前為 {_short(kind)}")
    _check_selector_dict(spec, kind, "選取器", 0, _Budget())


# ---------------------------------------------------------------------------
# evaluation
# ---------------------------------------------------------------------------


class _Context:
    """Cached topology info shared by all filters of one selection run.

    Face and edge listings are each computed lazily on first access and
    cached, so an edge-only selector never pays for ``list_faces`` (and vice
    versa).
    """

    def __init__(self, shape: cadquery.Shape) -> None:
        self._shape = shape
        self._faces: list[FaceInfo] | None = None
        self._face_by_index: dict[int, FaceInfo] | None = None
        self._edges: list[EdgeInfo] | None = None
        self._edge_by_index: dict[int, EdgeInfo] | None = None
        self._face_edges: dict[int, set[int]] | None = None

    @property
    def faces(self) -> list[FaceInfo]:
        faces = self._faces
        if faces is None:
            faces = list_faces(self._shape)
            self._faces = faces
        return faces

    @property
    def face_by_index(self) -> dict[int, FaceInfo]:
        mapping = self._face_by_index
        if mapping is None:
            mapping = {f.index: f for f in self.faces}
            self._face_by_index = mapping
        return mapping

    @property
    def edges(self) -> list[EdgeInfo]:
        edges = self._edges
        if edges is None:
            edges = list_edges(self._shape)
            self._edges = edges
        return edges

    @property
    def edge_by_index(self) -> dict[int, EdgeInfo]:
        mapping = self._edge_by_index
        if mapping is None:
            mapping = {e.index: e for e in self.edges}
            self._edge_by_index = mapping
        return mapping

    @property
    def face_edges(self) -> dict[int, set[int]]:
        mapping = self._face_edges
        if mapping is None:
            face_edges: dict[int, set[int]] = {f.index: set() for f in self.faces}
            for edge in self.edges:
                for face_index in edge.face_indices:
                    if face_index in face_edges:
                        face_edges[face_index].add(edge.index)
            mapping = face_edges
            self._face_edges = mapping
        return mapping


def _dot(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _angle_deg(
    d1: tuple[float, float, float],
    d2: tuple[float, float, float],
) -> float:
    # atan2 form instead of acos(_dot): for d1 == d2 rounding can place the dot
    # product fractionally above 1.0 (clamped or not) and yield nan/spurious
    # large angles; hypot/atan2 keeps exact self-comparison at 0
    sin_half = math.hypot(
        d1[1] * d2[2] - d1[2] * d2[1],
        d1[2] * d2[0] - d1[0] * d2[2],
        d1[0] * d2[1] - d1[1] * d2[0],
    )
    cos_angle = _dot(d1, d2)
    return math.degrees(math.atan2(sin_half, cos_angle))


def _parallel_angle(
    d1: tuple[float, float, float],
    d2: tuple[float, float, float],
) -> float:
    angle = _angle_deg(d1, d2)
    return min(angle, 180.0 - angle)


def _in_range(value: float | None, lo: float | None, hi: float | None) -> bool:
    if value is None:
        return False
    if lo is not None:
        scale = max(1.0, abs(lo))
        if value < lo - _REL_TOL * scale:
            return False
    if hi is not None:
        scale = max(1.0, abs(hi))
        if value > hi + _REL_TOL * scale:
            return False
    return True


def _apply_filter(
    ctx: _Context,
    kind: str,
    candidates: set[int],
    item: dict,
    label: str,
    position: int,
    depth: int,
    budget: _Budget,
) -> set[int]:
    """Apply one validated filter to ``candidates``; returns the new set."""
    budget.spend()
    key = next(iter(item))
    value = item[key]
    where = f"{label}第 {position} 個篩選器（{key}）"

    if key == "type":
        allowed_types = _FACE_SURFACE_TYPES if kind == "face" else _EDGE_CURVE_TYPES
        wanted = _check_string_types(value, f"{where} 的 type", allowed_types)
        if kind == "face":
            return {i for i in candidates if ctx.face_by_index[i].surface_type in wanted}
        return {i for i in candidates if ctx.edge_by_index[i].curve_type in wanted}

    if key == "normal":
        direction, tol = _check_dir_param(value, f"{where} 的 normal")
        assert kind == "face"
        return {
            i
            for i in candidates
            if ctx.face_by_index[i].normal is not None
            and _angle_deg(ctx.face_by_index[i].normal, direction) <= tol + _ANGLE_EPS  # type: ignore[arg-type]
        }

    if key == "axis_parallel":
        direction, tol = _check_dir_param(value, f"{where} 的 axis_parallel")
        assert kind == "face"
        kept: set[int] = set()
        for i in candidates:
            axis = ctx.face_by_index[i].axis
            if axis is not None and _parallel_angle(axis, direction) <= tol + _ANGLE_EPS:
                kept.add(i)
        return kept

    if key in _RANGE_KEYS:
        lo, hi = _check_range(value, f"{where} 的 {key}", nonnegative=True)
        if kind == "face":
            if key == "area":
                return {i for i in candidates if _in_range(ctx.face_by_index[i].area, lo, hi)}
            return {i for i in candidates if _in_range(ctx.face_by_index[i].radius, lo, hi)}
        if key == "length":
            return {i for i in candidates if _in_range(ctx.edge_by_index[i].length, lo, hi)}
        return {i for i in candidates if _in_range(ctx.edge_by_index[i].radius, lo, hi)}

    if key == "direction":
        assert kind == "edge"
        raw = value["dir"]
        tol = _check_angle_tol(value.get("angle_tol", _ANGLE_TOL), f"{where} 的 direction.angle_tol")
        if isinstance(raw, str) and raw == "vertical":
            reference, mode = _CARDINAL_DIRS["+Z"], "parallel"
        elif isinstance(raw, str) and raw == "horizontal":
            reference, mode = _CARDINAL_DIRS["+Z"], "perpendicular"
        else:
            reference, mode = _check_direction(raw, f"{where} 的 direction.dir"), "parallel"
        kept: set[int] = set()
        for i in candidates:
            direction = ctx.edge_by_index[i].direction
            if direction is None:
                continue
            if mode == "parallel":
                if _parallel_angle(direction, reference) <= tol + _ANGLE_EPS:
                    kept.add(i)
            elif abs(_angle_deg(direction, reference) - 90.0) <= tol + _ANGLE_EPS:
                kept.add(i)
        return kept

    if key == "extreme":
        axis = _AXIS_NAMES[value["axis"]]
        end = value["end"]
        tol = float(value.get("tol", _EXTREME_TOL))
        by = ctx.face_by_index if kind == "face" else ctx.edge_by_index
        values = [by[i].center[axis] for i in candidates]
        if not values:
            return set()
        best = max(values) if end == "max" else min(values)
        if end == "max":
            return {i for i in candidates if by[i].center[axis] >= best - tol}
        return {i for i in candidates if by[i].center[axis] <= best + tol}

    if key == "side":
        assert kind == "face"
        direction = _SIDE_DEFS[value]
        planes = [
            i
            for i in candidates
            if ctx.face_by_index[i].normal is not None
            and _angle_deg(ctx.face_by_index[i].normal, direction) <= _ANGLE_TOL + _ANGLE_EPS  # type: ignore[arg-type]
        ]
        if not planes:
            return set()
        projections = {i: _dot(ctx.face_by_index[i].center, direction) for i in planes}
        best = max(projections.values())
        return {i for i in planes if projections[i] >= best - _EXTREME_TOL}

    if key == "near":
        point = _check_point(value["point"], f"{where} 的 near.point")
        dist = _check_nonnegative(value["dist"], f"{where} 的 near.dist")
        by = ctx.face_by_index if kind == "face" else ctx.edge_by_index
        kept: set[int] = set()
        for i in candidates:
            center = by[i].center
            distance = math.dist(center, point)
            if distance <= dist + _REL_TOL * max(1.0, abs(dist)):
                kept.add(i)
        return kept

    if key == "in_box":
        lo_point = _check_point(value["min"], f"{where} 的 in_box.min")
        hi_point = _check_point(value["max"], f"{where} 的 in_box.max")
        by = ctx.face_by_index if kind == "face" else ctx.edge_by_index
        kept: set[int] = set()
        for i in candidates:
            center = by[i].center
            inside = True
            for axis in range(3):
                lower = lo_point[axis]
                upper = hi_point[axis]
                if (
                    center[axis] < lower - _REL_TOL * max(1.0, abs(lower))
                    or center[axis] > upper + _REL_TOL * max(1.0, abs(upper))
                ):
                    inside = False
                    break
            if inside:
                kept.add(i)
        return kept

    if key == "index":
        indices = _check_index_list(value, f"{where} 的 index")
        total = len(ctx.faces) if kind == "face" else len(ctx.edges)
        out_of_range = [i for i in indices if i < 0 or i >= total]
        if out_of_range:
            _fail(f"{where} 的編號 {sorted(out_of_range)} 超出範圍 [0, {total - 1}]")
        return candidates & set(indices)

    if key == "adjacent_to":
        assert kind == "face"
        selected = set(
            _evaluate_selector(ctx, "face", value, f"{where} 的 adjacent_to：", depth + 1, budget)
        )
        target_edges: set[int] = set()
        for face_index in selected:
            target_edges |= ctx.face_edges[face_index]
        return {
            i for i in candidates if i not in selected and ctx.face_edges[i] & target_edges
        }

    if key == "on_face":
        assert kind == "edge"
        selected = set(
            _evaluate_selector(ctx, "face", value, f"{where} 的 on_face：", depth + 1, budget)
        )
        return {i for i in candidates if set(ctx.edge_by_index[i].face_indices) & selected}

    if key == "between_faces":
        assert kind == "edge"
        selected_a = set(
            _evaluate_selector(ctx, "face", value[0], f"{where} 的 between_faces A：", depth + 1, budget)
        )
        selected_b = set(
            _evaluate_selector(ctx, "face", value[1], f"{where} 的 between_faces B：", depth + 1, budget)
        )
        kept: set[int] = set()
        for i in candidates:
            faces_on = set(ctx.edge_by_index[i].face_indices)
            for fa in faces_on & selected_a:
                if any(fb != fa for fb in faces_on & selected_b):
                    kept.add(i)
                    break
        return kept

    if key == "not":
        excluded = _apply_filter(ctx, kind, candidates, value, label, position, depth + 1, budget)
        return candidates - excluded

    allowed = _FACE_FILTER_KEYS if kind == "face" else _EDGE_FILTER_KEYS
    _fail(f"{where} 是未知的篩選器（可用：{sorted(allowed)}）")


def _apply_filters(
    ctx: _Context,
    kind: str,
    candidates: set[int],
    filters: list,
    label: str,
    depth: int,
    budget: _Budget,
) -> tuple[set[int], int, str]:
    last_position = 0
    last_key = "初始候選集"
    for position, item in enumerate(filters, start=1):
        last_position = position
        last_key = next(iter(item))
        candidates = _apply_filter(ctx, kind, candidates, item, label, position, depth, budget)
        if not candidates:
            break
    return candidates, last_position, last_key


def _pick(
    ctx: _Context,
    kind: str,
    candidates: set[int],
    pick: object,
    label: str,
) -> list[int]:
    ordered = sorted(candidates)
    if not ordered:
        return []
    if pick == "all":
        return ordered
    if pick == "first":
        return ordered[:1]
    if pick == "last":
        return [ordered[-1]]
    if pick in ("largest", "smallest"):
        by = ctx.face_by_index if kind == "face" else ctx.edge_by_index
        attribute = "area" if kind == "face" else "length"
        values = {i: getattr(by[i], attribute) for i in ordered}
        best = max(values.values()) if pick == "largest" else min(values.values())
        # near-equal winners via relative tolerance instead of exact equality:
        # mirror faces on mirrored geometry can differ by float rounding only,
        # and the tie must resolve to the lowest listed index
        tol = _REL_TOL * max(1.0, abs(best))
        if pick == "largest":
            winners = [i for i in ordered if values[i] >= best - tol]
        else:
            winners = [i for i in ordered if values[i] <= best + tol]
        return winners[:1]
    if isinstance(pick, dict) and "nearest" in pick:
        # the candidate whose centre is closest to the stored point; equal
        # distances resolve to the lowest index
        by = ctx.face_by_index if kind == "face" else ctx.edge_by_index
        target = tuple(float(c) for c in pick["nearest"])
        return [min(ordered, key=lambda i: (math.dist(by[i].center, target), i))]
    # the raw spec value arrives here: str forms are covered above, so only
    # {"nth": n} (validated earlier) can remain
    nth = pick["nth"] if isinstance(pick, dict) else pick
    if nth >= len(ordered):
        _fail(f"{label}pick.nth={nth} 超出範圍 [0, {len(ordered) - 1}]")
    return [ordered[nth]]


def _evaluate_selector(
    ctx: _Context,
    kind: str,
    spec: dict,
    label: str,
    depth: int,
    budget: _Budget,
) -> list[int]:
    _check_selector_dict(spec, kind, label.rstrip("：") if label.endswith("：") else label, depth, budget)
    allow_empty = spec.get("allow_empty", False)
    initial = set(ctx.face_by_index) if kind == "face" else set(ctx.edge_by_index)
    remaining, last_position, last_key = _apply_filters(
        ctx, kind, initial, list(spec.get("filters", [])), label, depth, budget
    )
    if not remaining:
        if not allow_empty:
            _fail(
                f"{label}選取結果為空：經第 {last_position} 個篩選器（{last_key}）後沒有候選"
            )
        # allow_empty only exempts the empty-result failure; expect still applies
        picked = []
    else:
        picked = _pick(ctx, kind, remaining, spec.get("pick", "all"), label)
    result = sorted(picked)
    if "expect" in spec:
        lo, hi = _check_expect(spec["expect"], f"{label}的 expect")
        if lo is not None and len(result) < lo:
            _fail(f"{label}期望至少選到 {_short(lo)} 個結果，實際為 {len(result)} 個")
        if hi is not None and len(result) > hi:
            _fail(f"{label}期望至多選到 {_short(hi)} 個結果，實際為 {len(result)} 個")
    return result


def _run(kind: str, shape: cadquery.Shape, spec: object) -> list[int]:
    if kind not in ("face", "edge"):
        _fail(f"kind 必須是 'face' 或 'edge'，目前為 {_short(kind)}")
    if not isinstance(spec, dict):
        _fail(f"選取器必須是 dict，目前為 {_short(spec)}")
    validate_selector(kind, spec)
    ctx = _Context(shape)
    label = "面選取器：" if kind == "face" else "邊選取器："
    # a fresh budget is shared by re-validation and application below so a
    # runtime-run spec still pays for every logical node it walks
    return _evaluate_selector(ctx, kind, spec, label, 0, _Budget())


def select_faces(shape: cadquery.Shape, spec: dict) -> list[int]:
    """Return sorted face indices (``list_faces`` order) matching ``spec``.

    ``expect`` is always checked against the final result, regardless of
    ``allow_empty``. ``expect``'s ``min``/``max`` are non-negative counts with
    ``min <= max`` (rejected at validation otherwise). ``in_box`` does not
    reject ``min`` components greater than the matching ``max`` components;
    such a box simply matches nothing (empty-result failure unless
    ``allow_empty``).
    """
    return _run("face", shape, spec)


def select_edges(shape: cadquery.Shape, spec: dict) -> list[int]:
    """Return sorted edge indices (``list_edges`` order) matching ``spec``.

    Same ``expect``/``allow_empty``/``in_box`` contract as
    :func:`select_faces`.
    """
    return _run("edge", shape, spec)
