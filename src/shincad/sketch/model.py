"""SolidWorks-style 2D sketch data model: entities, constraints and serialization."""

from __future__ import annotations

import copy
import math
import numbers
import re
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, ClassVar, Mapping

from . import spline as spl
from .errors import SketchError
from .plane import SketchPlane, _short_repr

_PREFIX_RE = re.compile(r"[A-Za-z_]+\Z")
_ID_SUFFIX_RE = re.compile(r"([A-Za-z_]+)([0-9]+)\Z")
_TWO_PI = 2.0 * math.pi

_RADIUS_REL_TOL = 1e-9
_RADIUS_ABS_TOL = 1e-6
_MOVABLE_ABS_TOL = 1e-6
_MOVABLE_REL_TOL = 1e-9
_ZERO_D2_TOL = 1e-12
_COLINEAR_TOL = 1e-9
_RECTANGLE_MIN_SIZE = 0.0


def _check_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise SketchError(f"{name} 必須是數字，收到：{_short_repr(value)}")
    try:
        result = float(value)
    except (OverflowError, ValueError, TypeError) as exc:
        raise SketchError(f"{name} 必須是有限數值，收到：{_short_repr(value)}") from exc
    if not math.isfinite(result):
        raise SketchError(f"{name} 必須是有限數值，收到：{_short_repr(value)}")
    return result


def _check_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise SketchError(f"{name} 必須是非空字串，收到：{_short_repr(value)}")
    return value


def _unpack_xy(value: Any, what: str) -> tuple[float, float]:
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise SketchError(f"{what} 必須是 (x, y) 序列，收到：{_short_repr(value)}")
    x = _check_number(value[0], f"{what} 的 x")
    y = _check_number(value[1], f"{what} 的 y")
    return (x, y)


@dataclass(frozen=True)
class Point:
    """2D point in sketch coordinates."""

    id: str
    x: float
    y: float
    kind: ClassVar[str] = "point"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Point id"))
        object.__setattr__(self, "x", _check_number(self.x, f"點 {self.id} 的 x"))
        object.__setattr__(self, "y", _check_number(self.y, f"點 {self.id} 的 y"))


@dataclass(frozen=True)
class Line:
    """Straight segment between two points."""

    id: str
    p1: str
    p2: str
    construction: bool = False
    kind: ClassVar[str] = "line"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Line id"))
        object.__setattr__(self, "p1", _check_id(self.p1, f"線 {self.id} 的 p1"))
        object.__setattr__(self, "p2", _check_id(self.p2, f"線 {self.id} 的 p2"))
        if self.p1 == self.p2:
            raise SketchError(f"線 {self.id} 的兩端點不可相同（{self.p1}）")
        if not isinstance(self.construction, bool):
            raise SketchError(f"線 {self.id} 的 construction 必須是 bool，收到：{_short_repr(self.construction)}")


@dataclass(frozen=True)
class Circle:
    """Full circle defined by a center point and a radius."""

    id: str
    center: str
    radius: float
    construction: bool = False
    kind: ClassVar[str] = "circle"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Circle id"))
        object.__setattr__(self, "center", _check_id(self.center, f"圓 {self.id} 的 center"))
        radius = _check_number(self.radius, f"圓 {self.id} 的 radius")
        if radius <= 0.0:
            raise SketchError(f"圓 {self.id} 的半徑必須大於 0，收到：{radius}")
        object.__setattr__(self, "radius", radius)
        if not isinstance(self.construction, bool):
            raise SketchError(f"圓 {self.id} 的 construction 必須是 bool，收到：{_short_repr(self.construction)}")


@dataclass(frozen=True)
class Arc:
    """Counterclockwise arc from start to end around center."""

    id: str
    center: str
    start: str
    end: str
    construction: bool = False
    kind: ClassVar[str] = "arc"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Arc id"))
        object.__setattr__(self, "center", _check_id(self.center, f"弧 {self.id} 的 center"))
        object.__setattr__(self, "start", _check_id(self.start, f"弧 {self.id} 的 start"))
        object.__setattr__(self, "end", _check_id(self.end, f"弧 {self.id} 的 end"))
        if self.start == self.end:
            raise SketchError(f"弧 {self.id} 的 start 與 end 不可是同一點（{self.start}）")
        if not isinstance(self.construction, bool):
            raise SketchError(f"弧 {self.id} 的 construction 必須是 bool，收到：{_short_repr(self.construction)}")


@dataclass(frozen=True)
class Spline:
    """Interpolating cubic spline (雲形線) through ``points``; see :mod:`shincad.sketch.spline`.

    ``tangents`` is empty or parallel to ``points``: a point id (tangent handle: the tangent at the
    through-point is ``handle - point``) or ``""`` for the automatic tangent.
    """

    id: str
    points: tuple[str, ...]
    closed: bool = False
    tangents: tuple[str, ...] = ()
    construction: bool = False
    kind: ClassVar[str] = "spline"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Spline id"))
        if not isinstance(self.points, (tuple, list)) or isinstance(self.points, str):
            raise SketchError(f"雲形線 {self.id} 的 points 必須是點 id 清單，收到：{_short_repr(self.points)}")
        pts = tuple(_check_id(p, f"雲形線 {self.id} 的點") for p in self.points)
        minimum = 3 if self.closed else 2
        if len(pts) < minimum:
            raise SketchError(f"雲形線 {self.id} 至少需要 {minimum} 個點，收到 {len(pts)} 個")
        if len(set(pts)) != len(pts):
            raise SketchError(f"雲形線 {self.id} 的點不可重複")
        object.__setattr__(self, "points", pts)
        if not isinstance(self.closed, bool):
            raise SketchError(f"雲形線 {self.id} 的 closed 必須是 bool，收到：{_short_repr(self.closed)}")
        tangents = tuple(self.tangents) if isinstance(self.tangents, (tuple, list)) else None
        if tangents is None or any(not isinstance(t, str) for t in tangents):
            raise SketchError(f"雲形線 {self.id} 的 tangents 必須是字串清單，收到：{_short_repr(self.tangents)}")
        if tangents and len(tangents) != len(pts):
            raise SketchError(f"雲形線 {self.id} 的 tangents 必須與 points 等長（沒有切線控制點的位置給空字串）")
        if any(t in pts for t in tangents if t):
            raise SketchError(f"雲形線 {self.id} 的切線控制點不可是它的通過點")
        object.__setattr__(self, "tangents", tangents if any(tangents) else ())
        if not isinstance(self.construction, bool):
            raise SketchError(f"雲形線 {self.id} 的 construction 必須是 bool，收到：{_short_repr(self.construction)}")

    def handle_of(self, index: int) -> str:
        return self.tangents[index] if self.tangents else ""


@dataclass(frozen=True)
class Ellipse:
    """Ellipse (橢圓) or, with ``start`` and ``end``, partial ellipse (部分橢圓, counterclockwise start -> end).

    ``center``, ``major`` and ``minor`` are points: the ends of the two radii. The minor radius is the
    component of ``minor - center`` perpendicular to the major axis (the solver keeps the axes square).
    ``major_axis`` / ``minor_axis`` are the construction lines center -> major / minor (so the radii and the
    axis angle can be dimensioned); they belong to the ellipse and are deleted with it.
    """

    id: str
    center: str
    major: str
    minor: str
    major_axis: str = ""
    minor_axis: str = ""
    start: str = ""
    end: str = ""
    construction: bool = False
    kind: ClassVar[str] = "ellipse"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Ellipse id"))
        for name in ("center", "major", "minor"):
            object.__setattr__(self, name, _check_id(getattr(self, name), f"橢圓 {self.id} 的 {name}"))
        if len({self.center, self.major, self.minor}) != 3:
            raise SketchError(f"橢圓 {self.id} 的中心、長軸端點、短軸端點必須是三個不同的點")
        for name in ("major_axis", "minor_axis", "start", "end"):
            if not isinstance(getattr(self, name), str):
                raise SketchError(f"橢圓 {self.id} 的 {name} 必須是字串（沒有時給空字串）")
        if bool(self.start) != bool(self.end):
            raise SketchError(f"部分橢圓 {self.id} 的 start 與 end 必須同時給")
        if self.start and self.start == self.end:
            raise SketchError(f"部分橢圓 {self.id} 的 start 與 end 不可是同一點")
        if not isinstance(self.construction, bool):
            raise SketchError(f"橢圓 {self.id} 的 construction 必須是 bool，收到：{_short_repr(self.construction)}")

    @property
    def partial(self) -> bool:
        return bool(self.start)


TEXT_HALIGNS = ("left", "center", "right")


@dataclass(frozen=True)
class Text:
    """Text (文字): a string drawn with a TrueType font, its first baseline starting at the point ``anchor``.

    ``height`` is the font size (mm), ``angle`` the rotation of the baseline in degrees (counterclockwise from +X),
    ``width_factor`` and ``spacing`` are percentages (100 = the font's own). With ``curve`` (a line, arc, circle,
    spline or ellipse of the sketch) the text follows that curve and starts at the point of the curve closest to
    ``anchor``; ``flip`` runs it the other way (and onto the other side). ``halign`` says where ``anchor`` sits on
    the text (left end, middle or right end). The outlines are computed by :mod:`shincad.sketch.text`.
    """

    id: str
    anchor: str
    text: str
    height: float = 10.0
    font: str = ""
    angle: float = 0.0
    bold: bool = False
    italic: bool = False
    width_factor: float = 100.0
    spacing: float = 100.0
    halign: str = "left"
    curve: str = ""
    flip: bool = False
    construction: bool = False
    kind: ClassVar[str] = "text"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Text id"))
        object.__setattr__(self, "anchor", _check_id(self.anchor, f"文字 {self.id} 的 anchor"))
        if not isinstance(self.text, str) or not self.text.strip():
            raise SketchError(f"文字 {self.id} 的內容不可是空白，收到：{_short_repr(self.text)}")
        height = _check_number(self.height, f"文字 {self.id} 的 height")
        if height <= 0.0:
            raise SketchError(f"文字 {self.id} 的高度必須大於 0，收到：{height}")
        object.__setattr__(self, "height", height)
        object.__setattr__(self, "angle", _check_number(self.angle, f"文字 {self.id} 的 angle"))
        for name in ("width_factor", "spacing"):
            value = _check_number(getattr(self, name), f"文字 {self.id} 的 {name}")
            if value <= 0.0:
                raise SketchError(f"文字 {self.id} 的 {name} 必須大於 0，收到：{value}")
            object.__setattr__(self, name, value)
        if not isinstance(self.font, str):
            raise SketchError(f"文字 {self.id} 的 font 必須是字串（預設字型給空字串），收到：{_short_repr(self.font)}")
        if self.halign not in TEXT_HALIGNS:
            raise SketchError(f"文字 {self.id} 的 halign 必須是 {'、'.join(TEXT_HALIGNS)} 其中之一，收到：{_short_repr(self.halign)}")
        if not isinstance(self.curve, str):
            raise SketchError(f"文字 {self.id} 的 curve 必須是字串（沒有時給空字串），收到：{_short_repr(self.curve)}")
        for name in ("bold", "italic", "flip", "construction"):
            if not isinstance(getattr(self, name), bool):
                raise SketchError(f"文字 {self.id} 的 {name} 必須是 bool，收到：{_short_repr(getattr(self, name))}")


Entity = Point | Line | Circle | Arc | Spline | Ellipse | Text

_KIND_FIELDS: dict[str, frozenset[str]] = {
    "point": frozenset({"kind", "id", "x", "y"}),
    "line": frozenset({"kind", "id", "p1", "p2", "construction"}),
    "circle": frozenset({"kind", "id", "center", "radius", "construction"}),
    "arc": frozenset({"kind", "id", "center", "start", "end", "construction"}),
    "spline": frozenset({"kind", "id", "points", "closed", "tangents", "construction"}),
    "ellipse": frozenset({"kind", "id", "center", "major", "minor", "major_axis", "minor_axis", "start", "end", "construction"}),
    "text": frozenset({
        "kind", "id", "anchor", "text", "height", "font", "angle", "bold", "italic", "width_factor", "spacing",
        "halign", "curve", "flip", "construction",
    }),
}
#: Keys a record may leave out (the dataclass defaults apply), so sketches saved before they existed still load.
_OPTIONAL_FIELDS: dict[str, frozenset[str]] = {
    "spline": frozenset({"closed", "tangents", "construction"}),
    "ellipse": frozenset({"major_axis", "minor_axis", "start", "end", "construction"}),
    "text": frozenset({
        "height", "font", "angle", "bold", "italic", "width_factor", "spacing", "halign", "curve", "flip", "construction",
    }),
}


def _entity_from_dict(record: Any, context: str) -> Entity:
    if not isinstance(record, dict):
        raise SketchError(f"{context} 必須是物件，收到：{_short_repr(record)}")
    kind = record.get("kind")
    if not isinstance(kind, str) or kind not in _KIND_FIELDS:
        raise SketchError(f"{context} 有未知 kind：{_short_repr(kind)}")
    fields = _KIND_FIELDS[kind]
    missing = fields - set(record) - _OPTIONAL_FIELDS.get(kind, frozenset())
    if missing:
        raise SketchError(f"{context} 缺少鍵：{sorted(map(str, missing))}")
    unknown = set(record) - fields
    if unknown:
        raise SketchError(f"{context} 有未知鍵：{sorted(map(str, unknown))}")
    try:
        if kind == "point":
            return Point(id=record["id"], x=record["x"], y=record["y"])
        if kind == "line":
            return Line(
                id=record["id"],
                p1=record["p1"],
                p2=record["p2"],
                construction=record["construction"],
            )
        if kind == "circle":
            return Circle(
                id=record["id"],
                center=record["center"],
                radius=record["radius"],
                construction=record["construction"],
            )
        if kind == "spline":
            return Spline(
                id=record["id"],
                points=record["points"],
                closed=record.get("closed", False),
                tangents=record.get("tangents", ()),
                construction=record.get("construction", False),
            )
        if kind == "ellipse":
            return Ellipse(
                id=record["id"],
                center=record["center"],
                major=record["major"],
                minor=record["minor"],
                major_axis=record.get("major_axis", ""),
                minor_axis=record.get("minor_axis", ""),
                start=record.get("start", ""),
                end=record.get("end", ""),
                construction=record.get("construction", False),
            )
        if kind == "text":
            return Text(
                id=record["id"],
                anchor=record["anchor"],
                text=record["text"],
                **{key: record[key] for key in _OPTIONAL_FIELDS["text"] if key in record},
            )
        return Arc(
            id=record["id"],
            center=record["center"],
            start=record["start"],
            end=record["end"],
            construction=record["construction"],
        )
    except SketchError as exc:
        raise SketchError(f"{context} 無效：{exc}") from exc


@dataclass(frozen=True)
class ConstraintSpec:
    """Validation rules for one constraint type."""

    label: str
    signatures: tuple[tuple[frozenset[str], ...], ...]
    value_required: bool
    value_min: float | None = None
    value_max: float | None = None
    min_exclusive: bool = False
    max_exclusive: bool = False


def _sig(*kinds: str) -> frozenset[str]:
    return frozenset(kinds)


def _specs(
    label: str,
    signatures: tuple[tuple[str, ...], ...],
    value_required: bool = False,
    value_min: float | None = None,
    value_max: float | None = None,
    min_exclusive: bool = False,
    max_exclusive: bool = False,
) -> ConstraintSpec:
    return ConstraintSpec(
        label=label,
        signatures=tuple(tuple(_sig(k) for k in sig) for sig in signatures),
        value_required=value_required,
        value_min=value_min,
        value_max=value_max,
        min_exclusive=min_exclusive,
        max_exclusive=max_exclusive,
    )



def _check_edge_conditions(kinds: list[str], conditions: Any) -> tuple[str, ...]:
    """Normalise the per-ref conditions of an edge_distance: "" for a non-curve ref, one of center/min/max otherwise."""
    if conditions is None:  # the nearest edge of every circle/arc
        return tuple("min" if kind in ("circle", "arc") else "" for kind in kinds)
    if not isinstance(conditions, (tuple, list)) or len(conditions) != len(kinds):
        raise SketchError("conditions 必須與 refs 等長")
    out: list[str] = []
    for kind, condition in zip(kinds, conditions):
        if kind in ("circle", "arc"):
            if condition not in ("center", "min", "max"):
                raise SketchError(f"圓／圓弧的條件必須是 center（中心）、min（最小）或 max（最大），收到：{_short_repr(condition)}")
            out.append(condition)
        else:
            out.append("")
    if all(c in ("", "center") for c in out):
        raise SketchError("兩邊都是中心（或點、線）時請用一般的距離尺寸；edge_distance 至少要有一個圓或圓弧用 min 或 max")
    return tuple(out)


def _same_conditions(existing: "Constraint", ref_ids: list[str], conditions: Any, kinds: list[str]) -> bool:
    try:
        wanted = _check_edge_conditions(kinds, conditions)
    except SketchError:
        return False
    return existing.conditions is not None and dict(zip(existing.refs, existing.conditions)) == dict(zip(ref_ids, wanted))


CONSTRAINT_SPECS: Mapping[str, ConstraintSpec] = MappingProxyType({
    "coincident": _specs("重合", (("point", "point"),)),
    "point_on": _specs(
        "點在圖元上",
        (("point", "line"), ("point", "circle"), ("point", "arc"), ("point", "spline"), ("point", "ellipse")),
    ),
    "midpoint": _specs("中點", (("point", "line"),)),
    "horizontal": _specs("水平", (("line",), ("point", "point"))),
    "vertical": _specs("垂直", (("line",), ("point", "point"))),
    "parallel": _specs("平行", (("line", "line"),)),
    "perpendicular": _specs("垂直相交", (("line", "line"),)),
    "tangent": _specs(
        "相切",
        (
            ("line", "arc"),
            ("line", "circle"),
            ("arc", "circle"),
            ("circle", "arc"),
            ("arc", "arc"),
            ("circle", "circle"),
            ("arc", "line"),
            ("circle", "line"),
            # a spline end tangent to a line / arc / spline that it touches at an end point
            ("spline", "line"),
            ("line", "spline"),
            ("spline", "arc"),
            ("arc", "spline"),
            ("spline", "spline"),
            # ... or one that ends anywhere on a circle / arc / line (the end point must lie on it)
            ("spline", "circle"),
            ("circle", "spline"),
        ),
    ),
    "equal": _specs(
        "相等",
        (
            ("line", "line"),
            ("circle", "circle"),
            ("circle", "arc"),
            ("arc", "circle"),
            ("arc", "arc"),
        ),
    ),
    "symmetric": _specs("對稱", (("point", "point", "line"),)),
    "fixed": _specs("固定", (("point",),)),
    "distance": _specs(
        "距離",
        (("point", "point"), ("point", "line")),
        value_required=True,
        value_min=0.0,
    ),
    # distance between the edges (or one edge and a centre / a line / a point) of circles and arcs; each
    # curve is measured at its centre, its nearest ("min") or its farthest ("max") point (Constraint.conditions)
    "edge_distance": _specs(
        "距離",
        (
            ("circle", "circle"), ("circle", "arc"), ("arc", "circle"), ("arc", "arc"),
            ("circle", "line"), ("arc", "line"), ("line", "circle"), ("line", "arc"),
            ("point", "circle"), ("point", "arc"), ("circle", "point"), ("arc", "point"),
        ),
        value_required=True,
        value_min=0.0,
    ),
    "hdistance": _specs("水平距離", (("point", "point"),), value_required=True, value_min=0.0),
    "vdistance": _specs("垂直距離", (("point", "point"),), value_required=True, value_min=0.0),
    "angle": _specs(
        "角度",
        (("line", "line"),),
        value_required=True,
        value_min=0.0,
        value_max=180.0,
        min_exclusive=True,
        max_exclusive=True,
    ),
    "radius": _specs(
        "半徑",
        (("circle",), ("arc",)),
        value_required=True,
        value_min=0.0,
        min_exclusive=True,
    ),
    "diameter": _specs(
        "直徑",
        (("circle",), ("arc",)),
        value_required=True,
        value_min=0.0,
        min_exclusive=True,
    ),
})


@dataclass(frozen=True)
class Constraint:
    """Constraint between sketch entities."""

    id: str
    type: str
    refs: tuple[str, ...]
    value: float | None = None
    #: Where the dimension's text/dimension line sits (sketch mm); display only.
    placement: tuple[float, float] | None = None
    #: A reference (driven) dimension only reports the measurement; the solver ignores it.
    reference: bool = False
    #: edge_distance only: how each ref is measured -- "center", "min" or "max" for a circle/arc, "" otherwise.
    conditions: tuple[str, ...] | None = None
    kind: ClassVar[str] = "constraint"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _check_id(self.id, "Constraint id"))
        if not isinstance(self.type, str) or not self.type:
            raise SketchError(f"約束 {self.id} 的 type 必須是非空字串，收到：{_short_repr(self.type)}")
        if isinstance(self.refs, str):
            raise SketchError(f"約束 {self.id} 的 refs 不可是字串，必須是 id 序列")
        if not isinstance(self.refs, (tuple, list)):
            raise SketchError(f"約束 {self.id} 的 refs 必須是 id 序列，收到：{_short_repr(self.refs)}")
        checked_refs: list[str] = []
        for ref in self.refs:
            if not isinstance(ref, str) or not ref:
                raise SketchError(f"約束 {self.id} 的參考必須是非空字串，收到：{_short_repr(ref)}")
            checked_refs.append(ref)
        object.__setattr__(self, "refs", tuple(checked_refs))
        seen_refs: set[str] = set()
        for ref in checked_refs:
            if ref in seen_refs:
                raise SketchError(f"約束 {self.id}（{self.type}）的參考不可重複：{ref}")
            seen_refs.add(ref)
        if self.value is not None:
            value = _check_number(self.value, f"約束 {self.id} 的 value")
            object.__setattr__(self, "value", value)
        if self.placement is not None:
            if not isinstance(self.placement, (tuple, list)) or len(self.placement) != 2:
                raise SketchError(f"約束 {self.id} 的 placement 必須是 [x, y]，收到：{_short_repr(self.placement)}")
            px = _check_number(self.placement[0], f"約束 {self.id} 的 placement[0]")
            py = _check_number(self.placement[1], f"約束 {self.id} 的 placement[1]")
            object.__setattr__(self, "placement", (px, py))
        if not isinstance(self.reference, bool):
            raise SketchError(f"約束 {self.id} 的 reference 必須是 true/false，收到：{_short_repr(self.reference)}")
        if self.conditions is not None:
            if (
                not isinstance(self.conditions, (tuple, list))
                or len(self.conditions) != len(checked_refs)
                or any(c not in ("", "center", "min", "max") for c in self.conditions)
            ):
                raise SketchError(f"約束 {self.id} 的 conditions 必須是與 refs 等長的清單（中心 center、最小 min、最大 max）")
            object.__setattr__(self, "conditions", tuple(self.conditions))


@dataclass(frozen=True)
class RectangleIds:
    """Ids returned by Sketch.add_rectangle()."""

    p1: str
    p2: str
    p3: str
    p4: str
    bottom: str
    right: str
    top: str
    left: str
    constraints: tuple[str, str, str, str]


def _entity_point_refs(entity: Entity) -> tuple[str, ...]:
    if isinstance(entity, Line):
        return (entity.p1, entity.p2)
    if isinstance(entity, Circle):
        return (entity.center,)
    if isinstance(entity, Arc):
        return (entity.center, entity.start, entity.end)
    if isinstance(entity, Spline):
        return (*entity.points, *(t for t in entity.tangents if t))
    if isinstance(entity, Ellipse):
        return tuple(p for p in (entity.center, entity.major, entity.minor, entity.start, entity.end) if p)
    if isinstance(entity, Text):
        return (entity.anchor,)
    return ()


def _entity_owned_lines(entity: Entity) -> tuple[str, ...]:
    """Ids of the lines that belong to the entity (an ellipse's construction axes)."""
    if isinstance(entity, Ellipse):
        return tuple(l for l in (entity.major_axis, entity.minor_axis) if l)
    return ()


def _arc_extremes(
    c: tuple[float, float],
    s: tuple[float, float],
    e: tuple[float, float],
) -> tuple[float, float, float, float]:
    a0 = math.atan2(s[1] - c[1], s[0] - c[0])
    a1 = math.atan2(e[1] - c[1], e[0] - c[0])
    if abs(s[0] - e[0]) < 1e-9 and abs(s[1] - e[1]) < 1e-9:
        sweep = _TWO_PI
    else:
        sweep = (a1 - a0) % _TWO_PI
    if sweep < 1e-12:
        sweep = _TWO_PI
    r = math.hypot(s[0] - c[0], s[1] - c[1])
    xmin = ymin = math.inf
    xmax = ymax = -math.inf
    for k in range(4):
        angle = k * math.pi / 2.0
        delta = (angle - a0) % _TWO_PI
        if delta <= sweep + 1e-12:
            px = c[0] + r * math.cos(angle)
            py = c[1] + r * math.sin(angle)
            xmin = min(xmin, px)
            ymin = min(ymin, py)
            xmax = max(xmax, px)
            ymax = max(ymax, py)
    xmin = min(xmin, s[0], e[0])
    ymin = min(ymin, s[1], e[1])
    xmax = max(xmax, s[0], e[0])
    ymax = max(ymax, s[1], e[1])
    return (xmin, ymin, xmax, ymax)


class Sketch:
    """SolidWorks-style 2D sketch: ordered entities plus constraints on a plane."""

    def __init__(self, plane: SketchPlane, name: str = "草圖") -> None:
        if not isinstance(plane, SketchPlane):
            raise SketchError(f"plane 必須是 SketchPlane，收到：{_short_repr(plane)}")
        if not isinstance(name, str) or not name:
            raise SketchError(f"name 必須是非空字串，收到：{_short_repr(name)}")
        self._plane = plane
        self._name = name
        self._entities: dict[str, Entity] = {}
        self._constraints: dict[str, Constraint] = {}
        self._counters: dict[str, int] = {}
        # entity id -> source record of an external reference (see ``add_external``)
        self._externals: dict[str, dict[str, Any]] = {}
        # ids of the externals that are converted model geometry (ordinary, non-construction entities)
        self._converted: set[str] = set()
        # Wave AI: traced pictures, blocks and their instances (see ``sketch.extras``); id -> record
        self._pictures: dict[str, dict[str, Any]] = {}
        self._blocks: dict[str, dict[str, Any]] = {}
        self._instances: dict[str, dict[str, Any]] = {}

    @property
    def plane(self) -> SketchPlane:
        return self._plane

    @property
    def name(self) -> str:
        return self._name

    @property
    def entities(self) -> Mapping[str, Entity]:
        return MappingProxyType(dict(self._entities))

    @property
    def constraints(self) -> list[Constraint]:
        return list(self._constraints.values())

    @property
    def points(self) -> list[Point]:
        return [e for e in self._entities.values() if isinstance(e, Point)]

    @property
    def lines(self) -> list[Line]:
        return [e for e in self._entities.values() if isinstance(e, Line)]

    @property
    def circles(self) -> list[Circle]:
        return [e for e in self._entities.values() if isinstance(e, Circle)]

    @property
    def arcs(self) -> list[Arc]:
        return [e for e in self._entities.values() if isinstance(e, Arc)]

    @property
    def splines(self) -> list[Spline]:
        return [e for e in self._entities.values() if isinstance(e, Spline)]

    @property
    def ellipses(self) -> list[Ellipse]:
        return [e for e in self._entities.values() if isinstance(e, Ellipse)]

    @property
    def texts(self) -> list[Text]:
        return [e for e in self._entities.values() if isinstance(e, Text)]

    @property
    def pictures(self) -> Mapping[str, dict[str, Any]]:
        """Pictures placed on the sketch plane, id -> record (read only; change them with ``set_picture``)."""
        return MappingProxyType(self._pictures)

    @property
    def blocks(self) -> Mapping[str, dict[str, Any]]:
        """Block definitions, id -> record (read only)."""
        return MappingProxyType(self._blocks)

    @property
    def instances(self) -> Mapping[str, dict[str, Any]]:
        """Block instances, id -> record (read only; ``set_instance`` changes the angle and scale)."""
        return MappingProxyType(self._instances)

    def expanded(self) -> "Sketch":
        """A copy with the block instances turned into real geometry (``self`` when there are none)."""
        from . import extras

        return extras.expand(self)

    def get(self, id: str) -> Entity:
        if not isinstance(id, str) or id not in self._entities:
            raise SketchError(f"找不到圖元 id「{id}」")
        return self._entities[id]

    def point_ids_of(self, entity_id: str) -> list[str]:
        """Point ids referenced by the entity (Line endpoints, Circle/Arc center...)."""
        entity = self.get(entity_id)
        if isinstance(entity, Point):
            return [entity.id]
        return list(_entity_point_refs(entity))

    def constraints_of(self, entity_id: str) -> list[Constraint]:
        """Constraints that reference the entity, in insertion order."""
        if not isinstance(entity_id, str) or entity_id not in self._entities:
            raise SketchError(f"找不到圖元 id「{entity_id}」")
        return [c for c in self._constraints.values() if entity_id in c.refs]

    def new_id(self, prefix: str) -> str:
        if not isinstance(prefix, str) or _PREFIX_RE.fullmatch(prefix) is None:
            raise SketchError(f"prefix 必須符合 [A-Za-z_]+，收到：{_short_repr(prefix)}")
        start = self._counters.get(prefix, 0)
        n = start
        while True:
            n += 1
            try:
                candidate = f"{prefix}{n}"
            except ValueError as exc:
                raise SketchError(f"prefix「{prefix}」的序號已超過可轉換為字串的上限，無法再產生新 id") from exc
            if candidate not in self._entities and candidate not in self._constraints:
                self._counters[prefix] = n
                return candidate

    def _require_point(self, pid: str, what: str) -> None:
        entity = self._entities.get(pid)
        if entity is None:
            raise SketchError(f"{what} 引用的點「{pid}」不存在")
        if entity.kind != "point":
            raise SketchError(f"{what} 需要 Point，但「{pid}」是 {entity.kind}")

    def _require_point_ref(self, pid: Any, what: str) -> str:
        pid = _check_id(pid, what)
        self._require_point(pid, what)
        return pid

    def _check_arc_geometry(self, c: tuple[float, float], s: tuple[float, float], e: tuple[float, float], ids: tuple[str, str, str]) -> None:
        arc_id, start_id, end_id = ids
        r = math.hypot(s[0] - c[0], s[1] - c[1])
        if r <= 0.0:
            raise SketchError(f"弧 {arc_id} 的圓心與起點不可重合")
        re = math.hypot(e[0] - c[0], e[1] - c[1])
        tol = max(_RADIUS_ABS_TOL, _RADIUS_REL_TOL * r)
        if abs(re - r) > tol:
            raise SketchError(
                f"弧 {arc_id} 的半徑不一致：center→start {r:.9g}、center→end {re:.9g}"
                f"（容差 {tol:.3g}）；點 {start_id}、{end_id}"
            )

    def _register(self, entity: Entity) -> str:
        if entity.id in self._entities or entity.id in self._constraints:
            raise SketchError(f"id「{entity.id}」已被使用")
        self._entities[entity.id] = entity
        return entity.id

    def _snapshot_counters(self) -> dict[str, int]:
        return dict(self._counters)

    def _restore_counters(self, snapshot: dict[str, int]) -> None:
        self._counters = snapshot

    def add_point(self, x: float, y: float) -> str:
        x = _check_number(x, "x")
        y = _check_number(y, "y")
        snapshot = self._snapshot_counters()
        try:
            return self._register(Point(id=self.new_id("pt"), x=x, y=y))
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def add_line(self, p1: str, p2: str, construction: bool = False) -> str:
        snapshot = self._snapshot_counters()
        try:
            p1 = self._require_point_ref(p1, "線的端點 p1")
            p2 = self._require_point_ref(p2, "線的端點 p2")
            if not isinstance(construction, bool):
                raise SketchError(f"construction 必須是 bool，收到：{_short_repr(construction)}")
            return self._register(Line(id=self.new_id("ln"), p1=p1, p2=p2, construction=construction))
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def add_circle(self, center: str, radius: float, construction: bool = False) -> str:
        snapshot = self._snapshot_counters()
        try:
            center = self._require_point_ref(center, "圓的圓心")
            radius = _check_number(radius, "radius")
            if radius <= 0.0:
                raise SketchError(f"半徑必須大於 0，收到：{radius}")
            if not isinstance(construction, bool):
                raise SketchError(f"construction 必須是 bool，收到：{_short_repr(construction)}")
            return self._register(Circle(id=self.new_id("ci"), center=center, radius=radius, construction=construction))
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def add_arc(self, center: str, start: str, end: str, construction: bool = False) -> str:
        snapshot = self._snapshot_counters()
        try:
            center = self._require_point_ref(center, "弧的圓心")
            start = self._require_point_ref(start, "弧的起點")
            end = self._require_point_ref(end, "弧的終點")
            if not isinstance(construction, bool):
                raise SketchError(f"construction 必須是 bool，收到：{_short_repr(construction)}")
            arc_id = self.new_id("ar")
            c = (self._entities[center].x, self._entities[center].y)
            s = (self._entities[start].x, self._entities[start].y)
            e = (self._entities[end].x, self._entities[end].y)
            self._check_arc_geometry(c, s, e, (arc_id, start, end))
            return self._register(Arc(id=arc_id, center=center, start=start, end=end, construction=construction))
        except SketchError:
            self._restore_counters(snapshot)
            raise

    # -- splines and ellipses -------------------------------------------------------------------

    def _xy_of(self, pid: str) -> tuple[float, float]:
        point = self._entities[pid]
        return (point.x, point.y)  # type: ignore[union-attr]

    def spline_segments(self, spline: "Spline | str", coords: Mapping[str, tuple[float, float]] | None = None) -> list[spl.Bezier]:
        """The cubic Bezier segments of a spline at its current point positions (or at ``coords``, id -> (x, y))."""
        entity = self.get(spline) if isinstance(spline, str) else spline
        assert isinstance(entity, Spline)
        xy_of = self._xy_of if coords is None else coords.__getitem__
        explicit = None
        if entity.tangents:
            explicit = []
            for pid, handle in zip(entity.points, entity.tangents):
                if handle:
                    p, h = xy_of(pid), xy_of(handle)
                    explicit.append((h[0] - p[0], h[1] - p[1]))
                else:
                    explicit.append(None)
        try:
            return spl.bezier_segments([xy_of(p) for p in entity.points], entity.closed, explicit)
        except spl.SplineError as exc:
            raise SketchError(f"雲形線 {entity.id}：{exc}") from exc

    def ellipse_geometry(self, ellipse: "Ellipse | str") -> spl.EllipseGeom:
        entity = self.get(ellipse) if isinstance(ellipse, str) else ellipse
        assert isinstance(entity, Ellipse)
        try:
            return spl.EllipseGeom(self._xy_of(entity.center), self._xy_of(entity.major), self._xy_of(entity.minor))
        except spl.SplineError as exc:
            raise SketchError(f"橢圓 {entity.id}：{exc}") from exc

    def ellipse_span(self, ellipse: "Ellipse | str") -> tuple[float, float]:
        """(start parameter, counterclockwise sweep) of an ellipse; a full ellipse starts at the major end."""
        entity = self.get(ellipse) if isinstance(ellipse, str) else ellipse
        assert isinstance(entity, Ellipse)
        if not entity.partial:
            return (0.0, spl.TWO_PI)
        geom = self.ellipse_geometry(entity)
        t0 = geom.param(self._xy_of(entity.start))
        t1 = geom.param(self._xy_of(entity.end))
        return (t0, spl.arc_sweep(t0, t1))

    def add_spline(
        self, points: Any, closed: bool = False, tangents: Any = None, construction: bool = False
    ) -> str:
        """A spline through existing points (in order); ``closed`` joins the last one back to the first."""
        snapshot = self._snapshot_counters()
        try:
            if isinstance(points, str) or not isinstance(points, (list, tuple)):
                raise SketchError(f"points 必須是點 id 清單，收到：{_short_repr(points)}")
            ids = [self._require_point_ref(p, "雲形線的點") for p in points]
            handles = tuple(tangents) if tangents else ()
            for handle in handles:
                if handle:
                    self._require_point(handle, "雲形線的切線控制點")
            entity = Spline(
                id=self.new_id("sp"), points=tuple(ids), closed=closed, tangents=handles, construction=construction
            )
            self.spline_segments(entity)  # validates (coincident neighbours, ...)
            return self._register(entity)
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def add_spline_xy(
        self, xy_points: Any, closed: bool = False, construction: bool = False
    ) -> tuple[str, list[str]]:
        """A spline through new points; returns ``(spline id, point ids)``."""
        snapshot = self._snapshot_counters()
        created: list[str] = []
        try:
            for item in xy_points:
                x, y = _unpack_xy(item, "雲形線的點")
                created.append(self.add_point(x, y))
            return (self.add_spline(created, closed, None, construction), created)
        except SketchError:
            for pid in created:
                self._entities.pop(pid, None)
            self._restore_counters(snapshot)
            raise

    def add_tangent_handle(self, spline_id: str, index: int, vector: Any = None) -> str:
        """Give through-point ``index`` of a spline a tangent handle point and return its id.

        ``vector`` is ``handle - point``; by default the handle sits on the automatic tangent, so the
        curve does not change until the handle is moved. An existing handle is returned as it is.
        """
        spline = self.get(spline_id)
        if not isinstance(spline, Spline):
            raise SketchError(f"「{spline_id}」不是雲形線")
        if not 0 <= index < len(spline.points):
            raise SketchError(f"雲形線 {spline_id} 沒有第 {index} 個點")
        existing = spline.handle_of(index)
        if existing:
            return existing
        pts = [self._xy_of(p) for p in spline.points]
        if vector is None:
            try:
                vec = spl.natural_handle(pts, spline.closed, index)
            except spl.SplineError as exc:
                raise SketchError(f"雲形線 {spline_id}：{exc}") from exc
        else:
            vec = _unpack_xy(vector, "切線向量")
        base = pts[index]
        snapshot = self._snapshot_counters()
        handle = ""
        try:
            handle = self.add_point(base[0] + vec[0], base[1] + vec[1])
            tangents = list(spline.tangents) if spline.tangents else [""] * len(spline.points)
            tangents[index] = handle
            self._entities[spline_id] = replace(spline, tangents=tuple(tangents))
            self.spline_segments(spline_id)
        except SketchError:
            self._entities.pop(handle, None)
            self._entities[spline_id] = spline
            self._restore_counters(snapshot)
            raise
        return handle

    def set_spline_closed(self, spline_id: str, closed: bool) -> None:
        """Open or close a spline (the last point joins the first one). Tangent relations at ends that stop being ends go."""
        spline = self.get(spline_id)
        if not isinstance(spline, Spline):
            raise SketchError(f"「{spline_id}」不是雲形線")
        if spline.closed == closed:
            return
        if closed and len(spline.points) < 3:
            raise SketchError("封閉的雲形線至少要三個點")
        if self.is_external(spline_id):
            raise SketchError("連動的轉換圖元不能改成封閉／開放，請先中斷連結")
        updated = replace(spline, closed=closed)
        previous = self._entities[spline_id]
        self._entities[spline_id] = updated
        try:
            self.spline_segments(updated)
        except SketchError:
            self._entities[spline_id] = previous
            raise
        if closed:
            for cid, c in list(self._constraints.items()):
                if c.type == "tangent" and spline_id in c.refs:
                    del self._constraints[cid]
        else:
            for cid, c in list(self._constraints.items()):  # the closing segment is gone: relations still need their end
                if c.type == "tangent" and spline_id in c.refs:
                    try:
                        self.spline_tangent_contacts(c.refs[0], c.refs[1])
                    except SketchError:
                        del self._constraints[cid]

    def add_ellipse(
        self, center: str, major: str, minor: str, *, start: str = "", end: str = "", axes: bool = True,
        construction: bool = False,
    ) -> str:
        """An ellipse from three existing points: the centre and the ends of the two radii.

        With ``start`` and ``end`` (points on the ellipse) it is a partial ellipse, counterclockwise from
        ``start`` to ``end``. ``axes`` also adds the two construction axis lines that carry the radii.
        """
        snapshot = self._snapshot_counters()
        added: list[str] = []
        try:
            ids = [self._require_point_ref(p, "橢圓的點") for p in (center, major, minor)]
            for extra in (start, end):
                if extra:
                    self._require_point(extra, "部分橢圓的端點")
            ellipse_id = self.new_id("el")
            major_axis = minor_axis = ""
            if axes:
                major_axis = self.add_line(ids[0], ids[1], construction=True)
                added.append(major_axis)
                minor_axis = self.add_line(ids[0], ids[2], construction=True)
                added.append(minor_axis)
            entity = Ellipse(
                id=ellipse_id, center=ids[0], major=ids[1], minor=ids[2], major_axis=major_axis,
                minor_axis=minor_axis, start=start, end=end, construction=construction,
            )
            geom = self.ellipse_geometry(entity)  # validates the radii
            if entity.partial:
                t0 = geom.param(self._xy_of(start))
                t1 = geom.param(self._xy_of(end))
                p0, p1 = geom.point(t0), geom.point(t1)
                if math.hypot(p0[0] - p1[0], p0[1] - p1[1]) < 1e-9:
                    raise SketchError("部分橢圓的起點與終點不可重合")
            return self._register(entity)
        except SketchError:
            for line_id in added:
                self._entities.pop(line_id, None)
            self._restore_counters(snapshot)
            raise

    def add_ellipse_xy(
        self, center: Any, major: Any, minor: Any, start: Any = None, end: Any = None, construction: bool = False
    ) -> str:
        """An ellipse from positions: centre, major-radius end, minor-radius end (SolidWorks' click order).

        ``start`` / ``end`` (optional positions) make a partial ellipse; they are moved onto the ellipse
        along the line to its centre. The minor point is moved so the axes are perpendicular.
        """
        snapshot = self._snapshot_counters()
        created: list[str] = []
        try:
            c = _unpack_xy(center, "橢圓中心")
            a_xy = _unpack_xy(major, "長軸端點")
            b_xy = _unpack_xy(minor, "短軸端點")
            try:
                geom = spl.EllipseGeom(c, a_xy, b_xy)
            except spl.SplineError as exc:
                raise SketchError(f"橢圓：{exc}") from exc
            normal = (-geom.uy, geom.ux)
            b_xy = (c[0] + normal[0] * geom.b, c[1] + normal[1] * geom.b)
            pids = [self.add_point(*xy) for xy in (c, a_xy, b_xy)]
            created.extend(pids)
            start_id = end_id = ""
            if start is not None and end is not None:
                for xy in (start, end):
                    t = geom.param(_unpack_xy(xy, "部分橢圓的端點"))
                    created.append(self.add_point(*geom.point(t)))
                start_id, end_id = created[-2], created[-1]
            return self.add_ellipse(*pids, start=start_id, end=end_id, construction=construction)
        except SketchError:
            for pid in created:
                self._entities.pop(pid, None)
            self._restore_counters(snapshot)
            raise

    def add_text(self, anchor: str, text: str, **style: Any) -> str:
        """Add a ``Text`` anchored at the existing point ``anchor``; ``style`` are the other ``Text`` fields."""
        self._require_point(anchor, "文字")
        curve = style.get("curve", "")
        if curve and (not isinstance(curve, str) or curve not in self._entities
                      or self._entities[curve].kind not in ("line", "circle", "arc", "spline", "ellipse")):
            raise SketchError(f"文字所沿的曲線「{curve}」必須是草圖中的線、圓、弧、雲形線或橢圓")
        snapshot = self._snapshot_counters()
        try:
            return self._register(Text(id=self.new_id("text"), anchor=anchor, text=text, **style))
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def add_text_xy(self, x: float, y: float, text: str, **style: Any) -> tuple[str, str]:
        """Add a point at (x, y) and a ``Text`` anchored there; returns ``(text id, point id)``."""
        snapshot = self._snapshot_counters()
        pid = self.add_point(x, y)
        try:
            return self.add_text(pid, text, **style), pid
        except SketchError:
            self.remove_entity(pid, remove_orphan_points=False)
            self._restore_counters(snapshot)
            raise

    def add_line_xy(self, x1: float, y1: float, x2: float, y2: float, construction: bool = False) -> tuple[str, str, str]:
        snapshot = self._snapshot_counters()
        try:
            if not isinstance(construction, bool):
                raise SketchError(f"construction 必須是 bool，收到：{_short_repr(construction)}")
            p1 = self.add_point(x1, y1)
            try:
                p2 = self.add_point(x2, y2)
            except SketchError:
                self.remove_entity(p1, remove_orphan_points=False)
                raise
            try:
                line_id = self.add_line(p1, p2, construction)
            except SketchError:
                self.remove_entity(p2, remove_orphan_points=False)
                self.remove_entity(p1, remove_orphan_points=False)
                raise
            return (line_id, p1, p2)
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def add_circle_xy(self, cx: float, cy: float, radius: float, construction: bool = False) -> tuple[str, str]:
        snapshot = self._snapshot_counters()
        try:
            if not isinstance(construction, bool):
                raise SketchError(f"construction 必須是 bool，收到：{_short_repr(construction)}")
            center = self.add_point(cx, cy)
            try:
                circle_id = self.add_circle(center, radius, construction)
            except SketchError:
                self.remove_entity(center, remove_orphan_points=False)
                raise
            return (circle_id, center)
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def add_arc_3pt(self, start_xy: Any, mid_xy: Any, end_xy: Any, construction: bool = False) -> tuple[str, str, str, str]:
        snapshot = self._snapshot_counters()
        try:
            return self._add_arc_3pt_impl(start_xy, mid_xy, end_xy, construction)
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def _add_arc_3pt_impl(self, start_xy: Any, mid_xy: Any, end_xy: Any, construction: bool) -> tuple[str, str, str, str]:
        if not isinstance(construction, bool):
            raise SketchError(f"construction 必須是 bool，收到：{_short_repr(construction)}")
        s = _unpack_xy(start_xy, "start_xy")
        m = _unpack_xy(mid_xy, "mid_xy")
        e = _unpack_xy(end_xy, "end_xy")
        d_sm = math.hypot(m[0] - s[0], m[1] - s[1])
        d_me = math.hypot(m[0] - e[0], m[1] - e[1])
        d_se = math.hypot(e[0] - s[0], e[1] - s[1])
        if d_sm <= _ZERO_D2_TOL or d_me <= _ZERO_D2_TOL or d_se <= _ZERO_D2_TOL:
            raise SketchError(f"三點定弧的點不可重合：{s}, {m}, {e}")
        cross = (m[0] - s[0]) * (e[1] - s[1]) - (m[1] - s[1]) * (e[0] - s[0])
        if abs(cross) <= _COLINEAR_TOL * d_sm * d_me:
            raise SketchError(f"三點定弧不可共線：{s}, {m}, {e}")
        # Circle center from perpendicular bisectors, with start as origin.
        mrx, mry = m[0] - s[0], m[1] - s[1]
        erx, ery = e[0] - s[0], e[1] - s[1]
        d2 = 2.0 * (mrx * ery - mry * erx)
        m2 = mrx * mrx + mry * mry
        e2 = erx * erx + ery * ery
        ux = (ery * m2 - mry * e2) / d2
        uy = (mrx * e2 - erx * m2) / d2
        center = (s[0] + ux, s[1] + uy)
        a_start = math.atan2(s[1] - center[1], s[0] - center[0])
        a_mid = math.atan2(m[1] - center[1], m[0] - center[0])
        a_end = math.atan2(e[1] - center[1], e[0] - center[0])
        delta_mid = (a_mid - a_start) % _TWO_PI
        delta_end = (a_end - a_start) % _TWO_PI
        first_xy, second_xy = s, e
        if not (delta_mid < delta_end):
            first_xy, second_xy = e, s
        first = self.add_point(first_xy[0], first_xy[1])
        try:
            second = self.add_point(second_xy[0], second_xy[1])
        except SketchError:
            self.remove_entity(first, remove_orphan_points=False)
            raise
        try:
            center_id = self.add_point(center[0], center[1])
        except SketchError:
            self.remove_entity(second, remove_orphan_points=False)
            self.remove_entity(first, remove_orphan_points=False)
            raise
        try:
            arc_id = self.add_arc(center_id, first, second, construction)
        except SketchError:
            for pid in (center_id, second, first):
                self.remove_entity(pid, remove_orphan_points=False)
            raise
        return (arc_id, center_id, first, second)

    def add_rectangle(self, x1: float, y1: float, x2: float, y2: float, construction: bool = False) -> RectangleIds:
        snapshot = self._snapshot_counters()
        try:
            return self._add_rectangle_impl(x1, y1, x2, y2, construction)
        except SketchError:
            self._restore_counters(snapshot)
            raise

    def _add_rectangle_impl(self, x1: float, y1: float, x2: float, y2: float, construction: bool) -> RectangleIds:
        if not isinstance(construction, bool):
            raise SketchError(f"construction 必須是 bool，收到：{_short_repr(construction)}")
        x1 = _check_number(x1, "x1")
        y1 = _check_number(y1, "y1")
        x2 = _check_number(x2, "x2")
        y2 = _check_number(y2, "y2")
        xmin, xmax = min(x1, x2), max(x1, x2)
        ymin, ymax = min(y1, y2), max(y1, y2)
        if xmax - xmin <= _RECTANGLE_MIN_SIZE or ymax - ymin <= _RECTANGLE_MIN_SIZE:
            raise SketchError(f"矩形的寬與高都必須大於 0，收到：({x1}, {y1})~({x2}, {y2})")
        bl = self.add_point(xmin, ymin)
        try:
            br = self.add_point(xmax, ymin)
        except SketchError:
            self.remove_entity(bl, remove_orphan_points=False)
            raise
        try:
            tr = self.add_point(xmax, ymax)
        except SketchError:
            for pid in (br, bl):
                self.remove_entity(pid, remove_orphan_points=False)
            raise
        try:
            tl = self.add_point(xmin, ymax)
        except SketchError:
            for pid in (tr, br, bl):
                self.remove_entity(pid, remove_orphan_points=False)
            raise
        created: list[str] = [bl, br, tr, tl]
        lines: list[str] = []
        constraints: list[str] = []
        try:
            bottom = self.add_line(bl, br, construction)
            right = self.add_line(br, tr, construction)
            top = self.add_line(tl, tr, construction)
            left = self.add_line(bl, tl, construction)
            lines = [bottom, right, top, left]
            c_bottom = self._check_constraint("horizontal", (bottom,), None)
            c_right = self._check_constraint("vertical", (right,), None)
            c_top = self._check_constraint("horizontal", (top,), None)
            c_left = self._check_constraint("vertical", (left,), None)
            constraints = [c_bottom.id, c_right.id, c_top.id, c_left.id]
            for c in (c_bottom, c_right, c_top, c_left):
                self._constraints[c.id] = c
        except SketchError:
            for cid in constraints:
                self._constraints.pop(cid, None)
            for lid in lines:
                self._entities.pop(lid, None)
            for pid in created:
                self._entities.pop(pid, None)
            raise
        return RectangleIds(
            p1=bl, p2=br, p3=tr, p4=tl,
            bottom=bottom, right=right, top=top, left=left,
            constraints=(constraints[0], constraints[1], constraints[2], constraints[3]),
        )

    def _check_constraint(
        self,
        type: str,
        refs: Any,
        value: float | None,
        cid: str | None = None,
        placement: Any = None,
        reference: Any = False,
        conditions: Any = None,
        check_contact: bool = True,
    ) -> Constraint:
        if not isinstance(type, str) or type not in CONSTRAINT_SPECS:
            available = "、".join(sorted(CONSTRAINT_SPECS))
            raise SketchError(f"未知的約束型別「{type}」，可用：{available}")
        spec = CONSTRAINT_SPECS[type]
        if isinstance(refs, str):
            raise SketchError(f"約束的 refs 不可是字串，必須是 id 序列")
        if not isinstance(refs, (tuple, list)):
            raise SketchError(f"約束的 refs 必須是 id 序列，收到：{_short_repr(refs)}")
        if len(refs) == 0:
            raise SketchError(f"約束 {type} 至少需要一個參考")
        ref_ids: list[str] = []
        for ref in refs:
            ref_ids.append(_check_id(ref, f"約束 {type} 的參考"))
        kinds: list[str] = []
        for ref in ref_ids:
            entity = self._constraints.get(ref)
            if entity is not None:
                raise SketchError(f"約束 {type} 的參考「{ref}」不可指向另一個約束")
            entity = self._entities.get(ref)
            if entity is None:
                raise SketchError(f"約束 {type} 引用的圖元「{ref}」不存在")
            kinds.append(entity.kind)
        signature_matched = None
        for signature in spec.signatures:
            if len(signature) == len(ref_ids) and all(
                kinds[i] in signature[i] for i in range(len(ref_ids))
            ):
                signature_matched = signature
                break
        if signature_matched is None:
            available = "；".join(
                "×".join("+".join(sorted(s)) for s in sig) for sig in spec.signatures
            )
            got = "×".join(f"{ref}({kind})" for ref, kind in zip(ref_ids, kinds))
            raise SketchError(
                f"約束 {type}（{spec.label}）不支援這種組合：{got}；可用：{available}"
            )
        if type == "tangent" and len(ref_ids) == 2 and ref_ids[0] == ref_ids[1]:
            raise SketchError(f"相切約束的兩個實體不可相同：{ref_ids[0]}")
        if type == "tangent" and "spline" in kinds and check_contact:
            self.spline_tangent_contacts(ref_ids[0], ref_ids[1])
        duplicate: Constraint | None = None
        key = frozenset(ref_ids)
        for existing in self._constraints.values():
            if (
                existing.type == type and frozenset(existing.refs) == key and existing.reference == reference
                and (type != "edge_distance" or _same_conditions(existing, ref_ids, conditions, kinds))
            ):
                duplicate = existing
                break
        if duplicate is not None:
            shown = "、".join(duplicate.refs)
            raise SketchError(f"重複約束：{type}（{spec.label}）已存在（{shown}）")
        if spec.value_required:
            if value is None:
                raise SketchError(f"約束 {type}（{spec.label}）必須提供 value")
            value = _check_number(value, f"約束 {type} 的 value")
            if spec.value_min is not None:
                if spec.min_exclusive and value <= spec.value_min:
                    raise SketchError(f"約束 {type}（{spec.label}）的 value 必須 > {spec.value_min}，收到：{value}")
                if not spec.min_exclusive and value < spec.value_min:
                    raise SketchError(f"約束 {type}（{spec.label}）的 value 必須 ≥ {spec.value_min}，收到：{value}")
            if spec.value_max is not None:
                if spec.max_exclusive and value >= spec.value_max:
                    raise SketchError(f"約束 {type}（{spec.label}）的 value 必須 < {spec.value_max}，收到：{value}")
                if not spec.max_exclusive and value > spec.value_max:
                    raise SketchError(f"約束 {type}（{spec.label}）的 value 必須 ≤ {spec.value_max}，收到：{value}")
        else:
            if value is not None:
                raise SketchError(f"約束 {type}（{spec.label}）不需要 value，收到：{_short_repr(value)}")
        if reference is True and not spec.value_required:
            raise SketchError(f"約束 {type}（{spec.label}）不是尺寸，不能設為從動")
        if type == "edge_distance":
            conditions = _check_edge_conditions(kinds, conditions)
        elif conditions is not None:
            raise SketchError(f"約束 {type}（{spec.label}）不使用 conditions")
        return Constraint(
            id=cid if cid is not None else self.new_id("cn"),
            type=type,
            refs=tuple(ref_ids),
            value=value,
            placement=placement,
            reference=reference,
            conditions=conditions,
        )

    def add_constraint(
        self,
        type: str,
        refs: Any,
        value: float | None = None,
        *,
        placement: Any = None,
        reference: bool = False,
        conditions: Any = None,
    ) -> str:
        snapshot = self._snapshot_counters()
        before = copy.deepcopy((self._entities, self._counters)) if type == "tangent" else None
        try:
            constraint = self._check_constraint(type, refs, value, None, placement, reference, conditions)
            if type == "tangent" and not constraint.reference:
                self._ensure_tangent_handles(constraint.refs)
            return self._register_constraint(constraint)
        except SketchError:
            if before is not None:
                self._entities, self._counters = before
            else:
                self._restore_counters(snapshot)
            raise

    def spline_tangent_contacts(self, first: str, second: str) -> list[tuple[str, int, str]]:
        """Where a tangent between two entities, at least one of them a spline, acts.

        Returns ``(spline id, index of the touching through-point, other entity's touching point id)``
        for each spline of the pair; raises a Chinese ``SketchError`` when the spline end does not touch
        the other entity. A spline end touches a line, an arc or a circle where it lies on it (a
        "點在圖元上" relation or the same position); against another spline, or at the end of a line or
        arc, it must share the end point.
        """
        out: list[tuple[str, int, str]] = []
        entities = [self._entities[first], self._entities[second]]
        for index, entity in enumerate(entities):
            if not isinstance(entity, Spline):
                continue
            other = entities[1 - index]
            ends = (0, len(entity.points) - 1)
            if entity.closed:
                raise SketchError(f"封閉的雲形線 {entity.id} 沒有端點，不能加相切；請改在 through 點上用切線控制")
            if isinstance(other, Line):
                candidates = [other.p1, other.p2]
            elif isinstance(other, Arc):
                candidates = [other.start, other.end]
            elif isinstance(other, Spline):
                if other.closed:
                    raise SketchError(f"封閉的雲形線 {other.id} 沒有端點，不能加相切")
                candidates = [other.points[0], other.points[-1]]
            elif isinstance(other, Circle):
                candidates = []
            else:
                raise SketchError(f"雲形線只能和直線、圓弧、圓、雲形線相切，收到 {other.kind}")
            found: tuple[int, str] | None = None
            for end in ends:
                for cand in candidates:
                    if self._points_touch(entity.points[end], cand):
                        found = (end, cand)
                        break
                if found is not None:
                    break
            if found is None and isinstance(other, (Line, Arc, Circle)):
                for end in ends:  # the end lies somewhere on the other curve
                    if self._point_on_entity(entity.points[end], other):
                        found = (end, entity.points[end])
                        break
            if found is None:
                if isinstance(other, (Line, Arc, Circle)):
                    raise SketchError(
                        f"雲形線 {entity.id} 的端點要先落在 {other.id} 上（加上「點在圖元上」或「重合」限制條件），才能加入相切"
                    )
                raise SketchError(
                    f"雲形線 {entity.id} 的端點要先與 {other.id} 的端點重合（加上「重合」限制條件），才能加入相切"
                )
            out.append((entity.id, found[0], found[1]))
        return out

    def _point_on_entity(self, pid: str, entity: Entity) -> bool:
        """Whether point ``pid`` lies on the line / arc / circle (geometrically, or through a point_on relation)."""
        if any(c.type == "point_on" and c.refs == (pid, entity.id) for c in self._constraints.values()):
            return True
        px, py = self._xy_of(pid)
        if isinstance(entity, Line):
            ax, ay = self._xy_of(entity.p1)
            bx, by = self._xy_of(entity.p2)
            length = math.hypot(bx - ax, by - ay)
            if length <= 0 or abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / length > 1e-6:
                return False
            along = ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / (length * length)
            return -1e-9 <= along <= 1.0 + 1e-9
        if isinstance(entity, (Circle, Arc)):
            cx, cy = self._xy_of(entity.center)
            if isinstance(entity, Circle):
                radius = entity.radius
            else:
                sx, sy = self._xy_of(entity.start)
                radius = math.hypot(sx - cx, sy - cy)
            if abs(math.hypot(px - cx, py - cy) - radius) > 1e-6:
                return False
            if isinstance(entity, Circle):
                return True
            ex, ey = self._xy_of(entity.end)
            a0 = math.atan2(sy - cy, sx - cx)
            sweep = (math.atan2(ey - cy, ex - cx) - a0) % _TWO_PI
            return (math.atan2(py - cy, px - cx) - a0) % _TWO_PI <= sweep + 1e-9
        return False

    def folded_tangent_handles(
        self, first: str, second: str, coords: Mapping[str, tuple[float, float]] | None = None
    ) -> list[tuple[str, str]]:
        """Tangent handles of a spline tangent relation that point the wrong way: ``(handle id, through-point id)``.

        Tangent means continuing in the same direction: at a joint the spline leaves in the direction the
        other curve arrives from. Parallel / perpendicular handle lines do not know the direction, so a
        solver result can put the handle on the far side and make the curve fold back (a cusp). Mirroring
        such a handle through its through-point repairs it without breaking the relation.
        """
        xy_of = self._xy_of if coords is None else coords.__getitem__
        try:
            contacts = self.spline_tangent_contacts(first, second)
        except SketchError:
            return []

        def outward(spline: Spline, index: int) -> tuple[float, float] | None:
            """Direction pointing out of the spline's body at its end ``index`` (0 = first point)."""
            handle = spline.handle_of(index)
            if not handle:
                return None
            p, h = xy_of(spline.points[index]), xy_of(handle)
            vec = (h[0] - p[0], h[1] - p[1])
            return (-vec[0], -vec[1]) if index == 0 else vec

        entities = {first: self._entities[first], second: self._entities[second]}
        bad: list[tuple[str, str]] = []
        if isinstance(entities[first], Spline) and isinstance(entities[second], Spline):
            (id_a, end_a, _pa), (id_b, end_b, _pb) = contacts
            ua, ub = outward(entities[id_a], end_a), outward(entities[id_b], end_b)  # type: ignore[arg-type]
            if ua is not None and ub is not None and ua[0] * ub[0] + ua[1] * ub[1] > 1e-12:
                sp = entities[second]
                assert isinstance(sp, Spline)
                end = end_b if id_b == second else end_a
                bad.append((sp.handle_of(end), sp.points[end]))
            return bad
        spline_id, end, _other_point = contacts[0]
        spline = entities[spline_id]
        other = entities[second if spline_id == first else first]
        assert isinstance(spline, Spline)
        u = outward(spline, end)
        if u is None:
            return []
        p = xy_of(spline.points[end])
        away: tuple[float, float] | None = None  # direction pointing out of the other curve's body at the joint
        if isinstance(other, Line):
            a, b = xy_of(other.p1), xy_of(other.p2)
            if self._points_touch(spline.points[end], other.p1):
                away = (a[0] - b[0], a[1] - b[1])
            elif self._points_touch(spline.points[end], other.p2):
                away = (b[0] - a[0], b[1] - a[1])
        elif isinstance(other, Arc):
            c = xy_of(other.center)
            radial = (p[0] - c[0], p[1] - c[1])
            if self._points_touch(spline.points[end], other.start):
                away = (radial[1], -radial[0])
            elif self._points_touch(spline.points[end], other.end):
                away = (-radial[1], radial[0])
        if away is not None and u[0] * away[0] + u[1] * away[1] > 1e-12:
            bad.append((spline.handle_of(end), spline.points[end]))
        return bad

    def _points_touch(self, a: str, b: str) -> bool:
        if a == b:
            return True
        pa, pb = self._xy_of(a), self._xy_of(b)
        if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) <= 1e-6:
            return True
        return any(
            c.type == "coincident" and set(c.refs) == {a, b} for c in self._constraints.values()
        )

    def _ensure_tangent_handles(self, refs: tuple[str, ...]) -> None:
        if len(refs) != 2 or not any(isinstance(self._entities[r], Spline) for r in refs):
            return
        for spline_id, index, _other in self.spline_tangent_contacts(refs[0], refs[1]):
            self.add_tangent_handle(spline_id, index)
        for handle, through in self.folded_tangent_handles(refs[0], refs[1]):  # start on the side the curve must leave
            p, h = self._xy_of(through), self._xy_of(handle)
            self.move_point(handle, 2.0 * p[0] - h[0], 2.0 * p[1] - h[1])

    def _register_constraint(self, constraint: Constraint) -> str:
        if constraint.id in self._entities or constraint.id in self._constraints:
            raise SketchError(f"id「{constraint.id}」已被使用")
        self._constraints[constraint.id] = constraint
        return constraint.id

    def set_constraint_value(self, id: str, value: float) -> None:
        constraint = self._constraints.get(id)
        if constraint is None:
            raise SketchError(f"找不到約束 id「{id}」")
        spec = CONSTRAINT_SPECS.get(constraint.type)
        if spec is None:
            raise SketchError(f"未知的約束型別「{constraint.type}」")
        if not spec.value_required:
            raise SketchError(f"約束 {id}（{spec.label}）不接受 value")
        value = _check_number(value, f"約束 {id} 的 value")
        if spec.value_min is not None:
            if spec.min_exclusive and value <= spec.value_min:
                raise SketchError(f"約束 {id}（{spec.label}）的 value 必須 > {spec.value_min}，收到：{value}")
            if not spec.min_exclusive and value < spec.value_min:
                raise SketchError(f"約束 {id}（{spec.label}）的 value 必須 ≥ {spec.value_min}，收到：{value}")
        if spec.value_max is not None:
            if spec.max_exclusive and value >= spec.value_max:
                raise SketchError(f"約束 {id}（{spec.label}）的 value 必須 < {spec.value_max}，收到：{value}")
            if not spec.max_exclusive and value > spec.value_max:
                raise SketchError(f"約束 {id}（{spec.label}）的 value 必須 ≤ {spec.value_max}，收到：{value}")
        self._constraints[id] = replace(constraint, value=value)

    def set_constraint_placement(self, id: str, placement: Any) -> None:
        """Move a dimension's text (``None`` resets it to the automatic position)."""
        constraint = self._constraints.get(id)
        if constraint is None:
            raise SketchError(f"找不到約束 id「{id}」")
        self._constraints[id] = replace(constraint, placement=placement)

    def set_constraint_reference(self, id: str, flag: bool) -> None:
        """Switch a dimension between driving and reference (driven)."""
        constraint = self._constraints.get(id)
        if constraint is None:
            raise SketchError(f"找不到約束 id「{id}」")
        if flag and not CONSTRAINT_SPECS[constraint.type].value_required:
            raise SketchError(f"約束 {id}（{CONSTRAINT_SPECS[constraint.type].label}）不是尺寸，不能設為從動")
        self._constraints[id] = replace(constraint, reference=bool(flag))

    def set_construction(self, id: str, flag: bool) -> None:
        entity = self._entities.get(id)
        if entity is None:
            raise SketchError(f"找不到圖元 id「{id}」")
        if isinstance(entity, Point):
            raise SketchError(f"點 {id} 不支援建構屬性")
        if not isinstance(flag, bool):
            raise SketchError(f"flag 必須是 bool，收到：{_short_repr(flag)}")
        self._entities[id] = replace(entity, construction=flag)

    def replace_entity(self, entity: Entity) -> None:
        """Swap the entity that has ``entity.id`` for ``entity`` (same kind, other points / radius).

        Used by editing operations that re-attach a line end or an arc end to another point
        without changing the entity id (so the constraints on it survive).
        """
        old = self._entities.get(entity.id)
        if old is None:
            raise SketchError(f"找不到圖元 id「{entity.id}」")
        if old.kind != entity.kind:
            raise SketchError(f"「{entity.id}」是 {old.kind}，不能換成 {entity.kind}")
        for ref in _entity_point_refs(entity):
            target = self._entities.get(ref)
            if target is None or target.kind != "point":
                raise SketchError(f"圖元 {entity.id} 引用的點「{ref}」不存在")
        if isinstance(entity, Arc):
            c, s, e = (self._entities[r] for r in (entity.center, entity.start, entity.end))
            self._check_arc_geometry((c.x, c.y), (s.x, s.y), (e.x, e.y), (entity.id, entity.start, entity.end))
        self._entities[entity.id] = entity

    def move_point(self, id: str, x: float, y: float) -> None:
        x = _check_number(x, "x")
        y = _check_number(y, "y")
        entity = self._entities.get(id)
        if entity is None:
            raise SketchError(f"找不到點 id「{id}」")
        if entity.kind != "point":
            raise SketchError(f"「{id}」是 {entity.kind}，move_point 只能移動 Point")
        new = (x, y)
        for arc in self._entities.values():
            if not isinstance(arc, Arc):
                continue
            c_id, s_id, e_id = arc.center, arc.start, arc.end
            if id not in (c_id, s_id, e_id):
                continue
            cx, cy = self._xy(c_id, id, new)
            sx, sy = self._xy(s_id, id, new)
            ex, ey = self._xy(e_id, id, new)
            rs = math.hypot(sx - cx, sy - cy)
            re = math.hypot(ex - cx, ey - cy)
            rmax = max(rs, re)
            if rmax <= 0.0:
                raise SketchError(
                    f"移動 {id} 到 ({x}, {y}) 會使弧 {arc.id} 半徑變成 0；請改用約束求解"
                )
            tol = max(_MOVABLE_ABS_TOL, _MOVABLE_REL_TOL * rmax)
            if abs(rs - re) > tol:
                raise SketchError(
                    f"移動 {id} 到 ({x}, {y}) 會破壞弧 {arc.id} 的半徑一致性"
                    f"（{rs:.9g} vs {re:.9g}，容差 {tol:.3g}）；請改用約束求解"
                )
        self._entities[id] = replace(entity, x=x, y=y)

    def _xy(self, pid: str, moved_id: str, resolved: tuple[float, float] | None) -> tuple[float, float]:
        if pid == moved_id and resolved is not None:
            return resolved
        entity = self._entities.get(pid)
        if entity is not None and entity.kind == "point":
            return (entity.x, entity.y)
        raise SketchError(f"點「{pid}」不存在")

    def set_geometry(
        self,
        points: Mapping[str, tuple[float, float]] | None = None,
        radii: Mapping[str, float] | None = None,
    ) -> None:
        """Atomically update point coordinates and circle radii.

        Solving an under-constrained arc usually moves its center and endpoints
        together, which `move_point` rejects one point at a time; this method
        applies all updates first and only then re-checks every arc's radius
        consistency (same tolerances as `move_point`).
        """
        updates: dict[str, tuple[float, float]] = {}
        if points is not None:
            if not isinstance(points, Mapping):
                raise SketchError(
                    "points 必須是「點 id → (x, y)」對應表，收到：" + repr(points)
                )
            for pid, xy in points.items():
                _check_id(pid, "點 id")
                entity = self._entities.get(pid)
                if entity is None:
                    raise SketchError(f"點「{pid}」不存在")
                if entity.kind != "point":
                    raise SketchError(f"「{pid}」是 {entity.kind}，set_geometry 的 points 只能更新 Point")
                updates[pid] = _unpack_xy(xy, f"點 {pid} 的座標")
        radius_updates: dict[str, float] = {}
        if radii is not None:
            if not isinstance(radii, Mapping):
                raise SketchError(
                    "radii 必須是「圖元 id → 半徑」對應表，收到：" + repr(radii)
                )
            for eid, radius in radii.items():
                _check_id(eid, "圓 id")
                entity = self._entities.get(eid)
                if entity is None:
                    raise SketchError(f"圖元「{eid}」不存在")
                if not isinstance(entity, Circle):
                    raise SketchError(f"「{eid}」是 {entity.kind}，set_geometry 的 radii 只能更新 Circle")
                radius = _check_number(radius, f"圓 {eid} 的半徑")
                if radius <= 0.0:
                    raise SketchError(f"圓 {eid} 的半徑必須大於 0，收到：{radius}")
                radius_updates[eid] = radius
        resolved: dict[str, tuple[float, float]] = {}
        for eid, entity in self._entities.items():
            if entity.kind == "point":
                resolved[eid] = updates.get(eid, (entity.x, entity.y))
        for arc in self._entities.values():
            if not isinstance(arc, Arc):
                continue
            cx, cy = resolved[arc.center]
            sx, sy = resolved[arc.start]
            ex, ey = resolved[arc.end]
            rs = math.hypot(sx - cx, sy - cy)
            re = math.hypot(ex - cx, ey - cy)
            r = rs
            tol = max(_MOVABLE_ABS_TOL, _MOVABLE_REL_TOL * max(rs, re))
            if max(rs, re) <= 0.0:
                raise SketchError(
                    f"更新後弧 {arc.id} 的半徑會變成 0（點 {arc.center}、{arc.start}、{arc.end}）"
                )
            if abs(rs - re) > tol:
                raise SketchError(
                    f"更新後弧 {arc.id} 的半徑不一致：center→start {rs:.9g}、center→end {re:.9g}"
                    f"（容差 {tol:.3g}）；點 {arc.center}、{arc.start}、{arc.end}"
                )

        # 檢查全部通過才落地，保證草圖要嘛整批更新要嘛完全不變
        for pid, (x, y) in updates.items():
            entity = self._entities[pid]
            self._entities[pid] = replace(entity, x=x, y=y)
        for eid, radius in radius_updates.items():
            entity = self._entities[eid]
            self._entities[eid] = replace(entity, radius=radius)

    def remove_entity(self, id: str, remove_orphan_points: bool = True) -> list[str]:
        if not isinstance(id, str) or id not in self._entities:
            raise SketchError(f"找不到圖元 id「{id}」")
        doomed: set[str] = {id}
        stripped: dict[str, set[str]] = {}  # spline id -> tangent handles that went away with their points
        while True:
            grown: set[str] = set()
            for eid, ent in self._entities.items():
                if eid in doomed:
                    continue
                if isinstance(ent, Spline):
                    if any(p in doomed for p in ent.points):
                        grown.add(eid)
                    else:
                        gone = {t for t in ent.tangents if t and t in doomed}
                        if gone:
                            stripped[eid] = gone
                    continue
                if any(ref in doomed for ref in _entity_point_refs(ent)) or any(l in doomed for l in _entity_owned_lines(ent)):
                    grown.add(eid)
            for eid in doomed:
                grown |= {l for l in _entity_owned_lines(self._entities[eid]) if l in self._entities and l not in doomed}
            if not grown:
                break
            doomed |= grown
        for eid in [e for e in stripped if e in doomed]:
            del stripped[eid]
        # text that ran along a deleted curve stays, as straight text
        unattached = [
            e for e in self._entities.values()
            if isinstance(e, Text) and e.curve in doomed and e.id not in doomed
        ]
        removed_constraints: list[str] = []
        for cid, constraint in list(self._constraints.items()):
            if any(ref in doomed for ref in constraint.refs):
                removed_constraints.append(cid)
        candidates: set[str] = set()
        for eid in doomed:
            for ref in _entity_point_refs(self._entities[eid]):
                if self._entities.get(ref) is not None and self._entities[ref].kind == "point":
                    candidates.add(ref)
        orphans: list[str] = []
        if remove_orphan_points:
            surviving_refs: set[str] = set()
            for eid, entity in self._entities.items():
                if eid not in doomed:
                    surviving_refs.update(_entity_point_refs(entity))
            surviving_con_refs: set[str] = set()
            for cid, constraint in self._constraints.items():
                if cid not in removed_constraints:
                    surviving_con_refs.update(constraint.refs)
            for pid in self._entities:
                if pid in doomed or pid not in candidates:
                    continue
                if pid not in surviving_refs and pid not in surviving_con_refs:
                    orphans.append(pid)
        for text in unattached:
            self._entities[text.id] = replace(text, curve="")
        for sid, gone in stripped.items():  # the spline stays, only without those handles (and tangent relations)
            spline = self._entities[sid]
            assert isinstance(spline, Spline)
            self._entities[sid] = replace(spline, tangents=tuple("" if t in gone else t for t in spline.tangents))
            for cid, constraint in list(self._constraints.items()):
                if constraint.type == "tangent" and sid in constraint.refs and cid not in removed_constraints:
                    removed_constraints.append(cid)
        removed_entities = [eid for eid in self._entities if eid in doomed]
        removed_all = removed_entities + removed_constraints + orphans
        for cid in removed_constraints:
            del self._constraints[cid]
        for eid in removed_entities:
            del self._entities[eid]
        if remove_orphan_points:
            for pid in orphans:
                self._entities.pop(pid, None)
        for eid in removed_entities:
            self._externals.pop(eid, None)
            self._converted.discard(eid)
        for iid in [i for i, r in self._instances.items() if r["anchor"] not in self._entities]:
            del self._instances[iid]  # a block instance goes with its anchor point
        return removed_all

    def remove_constraint(self, id: str) -> None:
        if not isinstance(id, str) or id not in self._constraints:
            raise SketchError(f"找不到約束 id「{id}」")
        del self._constraints[id]

    # -- external references ---------------------------------------------------------------------

    @property
    def externals(self) -> dict[str, dict[str, Any]]:
        """External references: entity id -> ``source`` record (a copy)."""
        return copy.deepcopy(self._externals)

    def external_members(self) -> set[str]:
        """Ids of the external entities and of the points they are made of (all fixed for the solver)."""
        members: set[str] = set()
        for eid in self._externals:
            entity = self._entities.get(eid)
            if entity is None:
                continue
            members.add(eid)
            members.update(_entity_point_refs(entity))
        return members

    def is_external(self, id: str) -> bool:
        return id in self.external_members()

    @property
    def converted(self) -> set[str]:
        """Ids of the linked converted entities (model edges / other-sketch geometry brought in with 轉換圖元)."""
        return {eid for eid in self._converted if eid in self._entities}

    def reference_members(self) -> set[str]:
        """Like :meth:`external_members` but only the pure references (the converted entities are ordinary geometry)."""
        members: set[str] = set()
        for eid in self._externals:
            entity = self._entities.get(eid)
            if entity is None or eid in self._converted:
                continue
            members.add(eid)
            members.update(_entity_point_refs(entity))
        return members

    def break_links(self, ids: Any = None) -> list[str]:
        """Make converted entities ordinary ones (SolidWorks 「中斷連結」); returns the ids that were unlinked.

        With ``ids`` None every converted entity is unlinked. They keep their geometry and stay where they
        are, but the model no longer drives them.
        """
        wanted = set(self._converted) if ids is None else set(ids)
        freed = sorted(eid for eid in wanted if eid in self._converted)
        for eid in freed:
            self._converted.discard(eid)
            self._externals.pop(eid, None)
        return freed

    def external_source(self, id: str) -> dict[str, Any] | None:
        source = self._externals.get(id)
        return copy.deepcopy(source) if source is not None else None

    def find_external(self, source: Mapping[str, Any], convert: bool = False) -> str | None:
        """Id of the external entity made from the same ``source``, if the sketch has one.

        ``convert`` looks among the converted entities, otherwise among the pure references.
        """
        for eid, existing in self._externals.items():
            if existing == source and eid in self._entities and (eid in self._converted) == convert:
                return eid
        return None

    def add_external(self, geometry: tuple, source: Mapping[str, Any], convert: bool = False) -> str:
        """Add a linked external reference and return the id of its entity.

        ``geometry`` is ``("point", (x, y))``, ``("line", a, b)``, ``("circle", centre, r)``,
        ``("arc", centre, start, end)``, ``("ellipse", centre, major end, minor end[, start, end])`` or
        ``("spline", points, closed)`` in sketch coordinates; the entity is a construction one,
        fixed for the solver, and ``source`` (a JSON-safe dict, see ``sketch.external``) is how
        its position is found again at every rebuild. The same source gives the same entity.

        With ``convert`` the entity is ordinary (non-construction) geometry that stays linked to the
        model: a converted entity (SolidWorks 「轉換圖元」, relation 「在邊線上」).
        """
        if not isinstance(source, Mapping) or not isinstance(source.get("type"), str):
            raise SketchError(f"外部參考的來源必須是含 type 的物件，收到：{_short_repr(source)}")
        source = copy.deepcopy(dict(source))
        existing = self.find_external(source, convert)
        if existing is not None:
            return existing
        kind = geometry[0]
        construction = not convert
        snapshot = self._snapshot_counters()
        added: list[str] = []
        try:
            if kind == "point":
                eid = self.add_point(*geometry[1])
                added.append(eid)
            elif kind == "line":
                eid, p1, p2 = self.add_line_xy(*geometry[1], *geometry[2], construction=construction)
                added += [eid, p1, p2]
            elif kind == "circle":
                eid, center = self.add_circle_xy(*geometry[1], geometry[2], construction=construction)
                added += [eid, center]
            elif kind == "arc":
                center = self.add_point(*geometry[1])
                start = self.add_point(*geometry[2])
                end = self.add_point(*geometry[3])
                eid = self.add_arc(center, start, end, construction=construction)
                added += [eid, center, start, end]
            elif kind == "ellipse":
                ids = [self.add_point(*xy) for xy in geometry[1:]]
                added += ids
                eid = self.add_ellipse(
                    *ids[:3], start=ids[3] if len(ids) > 3 else "", end=ids[4] if len(ids) > 3 else "",
                    axes=False, construction=construction,
                )
                added.append(eid)
            elif kind == "spline":
                eid, point_ids = self.add_spline_xy(geometry[1], bool(geometry[2]), construction)
                added += [eid, *point_ids]
            else:
                raise SketchError(f"未知的外部參考幾何：{_short_repr(kind)}")
        except SketchError:
            for new_id in added:
                self._entities.pop(new_id, None)
            self._restore_counters(snapshot)
            raise
        self._externals[eid] = source
        if convert:
            self._converted.add(eid)
        return eid

    def remove_unused_externals(self, keep: Any = ()) -> list[str]:
        """Remove external references nothing depends on (no constraint touches them); returns removed ids."""
        used: set[str] = set(keep)
        for constraint in self._constraints.values():
            used.update(constraint.refs)
        removed: list[str] = []
        for eid in list(self._externals):
            entity = self._entities.get(eid)
            if entity is None:
                del self._externals[eid]
                self._converted.discard(eid)
                continue
            if eid in self._converted:
                continue  # converted geometry is part of the sketch, not a reference nothing uses
            members = {eid, *_entity_point_refs(entity)}
            if not (members & used):
                removed.extend(self.remove_entity(eid))
        return removed

    def bounding_box(self) -> tuple[float, float, float, float] | None:
        if self._instances:
            return self.expanded().bounding_box()
        external = self.reference_members()
        if not any(eid not in external for eid in self._entities):
            return None
        xmin = ymin = math.inf
        xmax = ymax = -math.inf

        def include(px: float, py: float) -> None:
            nonlocal xmin, ymin, xmax, ymax
            xmin = min(xmin, px)
            ymin = min(ymin, py)
            xmax = max(xmax, px)
            ymax = max(ymax, py)

        for entity in self._entities.values():
            if entity.id in external:  # references follow the model; they do not make the sketch bigger
                continue
            if isinstance(entity, Point):
                include(entity.x, entity.y)
            elif isinstance(entity, Line):
                include(self._entities[entity.p1].x, self._entities[entity.p1].y)
                include(self._entities[entity.p2].x, self._entities[entity.p2].y)
            elif isinstance(entity, Circle):
                c = self._entities[entity.center]
                r = entity.radius
                include(c.x - r, c.y - r)
                include(c.x + r, c.y + r)
            elif isinstance(entity, Arc):
                c = self._entities[entity.center]
                s = self._entities[entity.start]
                e = self._entities[entity.end]
                ex, ey, ex2, ey2 = _arc_extremes((c.x, c.y), (s.x, s.y), (e.x, e.y))
                include(ex, ey)
                include(ex2, ey2)
            elif isinstance(entity, Spline):
                bx0, by0, bx1, by1 = spl.segments_bbox(self.spline_segments(entity))
                include(bx0, by0)
                include(bx1, by1)
            elif isinstance(entity, Ellipse):
                t0, sweep = self.ellipse_span(entity)
                bx0, by0, bx1, by1 = self.ellipse_geometry(entity).bbox(t0, sweep)
                include(bx0, by0)
                include(bx1, by1)
            elif isinstance(entity, Text):
                from . import text as text_engine

                try:
                    box = text_engine.text_bbox(self, entity)
                except SketchError:
                    box = None
                if box is not None:
                    include(box[0], box[1])
                    include(box[2], box[3])
        return (xmin, ymin, xmax, ymax)

    def to_dict(self) -> dict[str, Any]:
        entities: list[dict[str, Any]] = []
        for entity in self._entities.values():
            record: dict[str, Any] = {"kind": entity.kind, "id": entity.id}
            if isinstance(entity, Point):
                record["x"] = entity.x
                record["y"] = entity.y
            elif isinstance(entity, Line):
                record["p1"] = entity.p1
                record["p2"] = entity.p2
                record["construction"] = entity.construction
            elif isinstance(entity, Circle):
                record["center"] = entity.center
                record["radius"] = entity.radius
                record["construction"] = entity.construction
            elif isinstance(entity, Arc):
                record["center"] = entity.center
                record["start"] = entity.start
                record["end"] = entity.end
                record["construction"] = entity.construction
            elif isinstance(entity, Spline):
                record["points"] = list(entity.points)
                record["closed"] = entity.closed
                record["tangents"] = list(entity.tangents)
                record["construction"] = entity.construction
            elif isinstance(entity, Ellipse):
                record["center"] = entity.center
                record["major"] = entity.major
                record["minor"] = entity.minor
                record["major_axis"] = entity.major_axis
                record["minor_axis"] = entity.minor_axis
                record["start"] = entity.start
                record["end"] = entity.end
                record["construction"] = entity.construction
            elif isinstance(entity, Text):
                for key in ("anchor", "text", "height", "font", "angle", "bold", "italic", "width_factor", "spacing",
                            "halign", "curve", "flip", "construction"):
                    record[key] = getattr(entity, key)
            entities.append(record)
        constraints = []
        for c in self._constraints.values():
            record_c: dict[str, Any] = {"id": c.id, "type": c.type, "refs": list(c.refs), "value": c.value}
            # optional keys are written only when set, so older readers/files stay valid
            if c.placement is not None:
                record_c["placement"] = [c.placement[0], c.placement[1]]
            if c.reference:
                record_c["reference"] = True
            if c.conditions is not None:
                record_c["conditions"] = list(c.conditions)
            constraints.append(record_c)
        data: dict[str, Any] = {
            "version": 1,
            "name": self._name,
            "plane": self._plane.to_dict(),
            "entities": entities,
            "constraints": constraints,
            "counters": dict(self._counters),
        }
        if self._externals:  # written only when used, so sketches without references stay as before
            data["externals"] = []
            for eid, source in self._externals.items():
                item: dict[str, Any] = {"id": eid, "source": copy.deepcopy(source)}
                if eid in self._converted:  # written only for converted entities, so older files read the same
                    item["convert"] = True
                data["externals"].append(item)
        # Wave AI extras: written only when used, so older files and readers are unaffected
        if self._pictures:
            data["pictures"] = copy.deepcopy(list(self._pictures.values()))
        if self._blocks:
            data["blocks"] = copy.deepcopy(list(self._blocks.values()))
        if self._instances:
            data["instances"] = copy.deepcopy(list(self._instances.values()))
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Sketch":
        if not isinstance(d, dict):
            raise SketchError(f"草圖資料必須是物件，收到：{_short_repr(d)}")
        expected = {"version", "name", "plane", "entities", "constraints", "counters"}
        missing = expected - set(d)
        if missing:
            raise SketchError(f"草圖資料缺少鍵：{sorted(map(str, missing))}")
        unknown = set(d) - expected - {"externals", "pictures", "blocks", "instances"}
        if unknown:
            raise SketchError(f"草圖資料有未知鍵：{sorted(map(str, unknown))}")
        version = d["version"]
        if isinstance(version, bool) or not isinstance(version, int) or version != 1:
            raise SketchError(f"不支援的草圖版本：{_short_repr(version)}")
        name = d["name"]
        if not isinstance(name, str) or not name:
            raise SketchError(f"name 必須是非空字串，收到：{_short_repr(name)}")
        try:
            plane = SketchPlane.from_dict(d["plane"])
        except SketchError as exc:
            raise SketchError(f"草圖平面無效：{exc}") from exc
        if not isinstance(d["entities"], list):
            raise SketchError(f"entities 必須是 list，收到：{_short_repr(d['entities'])}")
        if not isinstance(d["constraints"], list):
            raise SketchError(f"constraints 必須是 list，收到：{_short_repr(d['constraints'])}")
        sketch = cls(plane=plane, name=name)
        for index, record in enumerate(d["entities"]):
            entity = _entity_from_dict(record, f"entities[{index}]")
            if entity.id in sketch._entities:
                raise SketchError(f"entities[{index}] 的 id「{entity.id}」重複")
            sketch._entities[entity.id] = entity
        for index, record in enumerate(d["entities"]):
            entity = sketch._entities[record["id"]]
            for ref in _entity_point_refs(entity):
                target = sketch._entities.get(ref)
                if target is None:
                    raise SketchError(f"entities[{index}]（{entity.id}）引用的點「{ref}」不存在")
                if target.kind != "point":
                    raise SketchError(
                        f"entities[{index}]（{entity.id}）的參考「{ref}」必須是 Point，實際是 {target.kind}"
                    )
            if isinstance(entity, Text) and entity.curve and (
                entity.curve not in sketch._entities or sketch._entities[entity.curve].kind in ("point", "text")
            ):
                raise SketchError(f"entities[{index}]（{entity.id}）所沿的曲線「{entity.curve}」不存在")
            for line_ref in _entity_owned_lines(entity):
                owned = sketch._entities.get(line_ref)
                if owned is None or owned.kind != "line":
                    raise SketchError(f"entities[{index}]（{entity.id}）的軸線「{line_ref}」必須是存在的 Line")
        for index, record in enumerate(d["entities"]):
            entity = sketch._entities[record["id"]]
            if isinstance(entity, Arc):
                record_c = record
                c = (sketch._entities[record_c["center"]].x, sketch._entities[record_c["center"]].y)
                s = (sketch._entities[record_c["start"]].x, sketch._entities[record_c["start"]].y)
                e = (sketch._entities[record_c["end"]].x, sketch._entities[record_c["end"]].y)
                try:
                    sketch._check_arc_geometry(c, s, e, (entity.id, entity.start, entity.end))
                except SketchError as exc:
                    raise SketchError(f"entities[{index}] 無效：{exc}") from exc
        for index, record in enumerate(d["constraints"]):
            if not isinstance(record, dict):
                raise SketchError(f"constraints[{index}] 必須是物件，收到：{_short_repr(record)}")
            expected_c = {"id", "type", "refs", "value"}
            missing_c = expected_c - set(record)
            if missing_c:
                raise SketchError(f"constraints[{index}] 缺少鍵：{sorted(map(str, missing_c))}")
            unknown_c = set(record) - expected_c - {"placement", "reference", "conditions"}
            if unknown_c:
                raise SketchError(f"constraints[{index}] 有未知鍵：{sorted(map(str, unknown_c))}")
            cid = record["id"]
            if not isinstance(cid, str) or not cid:
                raise SketchError(f"constraints[{index}] 的 id 必須是非空字串，收到：{_short_repr(cid)}")
            if cid in sketch._entities:
                raise SketchError(f"constraints[{index}] 的 id「{cid}」與圖元 id 重複")
            if cid in sketch._constraints:
                raise SketchError(f"constraints[{index}] 的 id「{cid}」重複")
            try:
                constraint = sketch._check_constraint(
                    record["type"], record["refs"], record["value"], cid,
                    record.get("placement"), record.get("reference", False), record.get("conditions"),
                    check_contact=False,
                )
            except SketchError as exc:
                raise SketchError(f"constraints[{index}] 無效：{exc}") from exc
            sketch._constraints[constraint.id] = constraint
        raw_externals = d.get("externals", [])
        if not isinstance(raw_externals, list):
            raise SketchError(f"externals 必須是 list，收到：{_short_repr(raw_externals)}")
        for index, record in enumerate(raw_externals):
            if (
                not isinstance(record, dict)
                or not {"id", "source"} <= set(record) <= {"id", "source", "convert"}
                or not isinstance(record["source"], dict)
                or not isinstance(record["source"].get("type"), str)
            ):
                raise SketchError(f"externals[{index}] 必須是 {{id, source: {{type, ...}}}}，收到：{_short_repr(record)}")
            if record["id"] not in sketch._entities:
                raise SketchError(f"externals[{index}] 的圖元「{record['id']}」不存在")
            sketch._externals[record["id"]] = copy.deepcopy(record["source"])
            if record.get("convert"):
                sketch._converted.add(record["id"])
        if "pictures" in d or "blocks" in d or "instances" in d:
            from . import extras

            sketch._pictures = extras.check_pictures(d.get("pictures", []))
            sketch._blocks = extras.check_blocks(d.get("blocks", []))
            sketch._instances = extras.check_instances(d.get("instances", []), sketch)
        counters = d["counters"]
        if not isinstance(counters, dict):
            raise SketchError(f"counters 必須是物件，收到：{_short_repr(counters)}")
        for prefix, value in counters.items():
            if not isinstance(prefix, str) or _PREFIX_RE.fullmatch(prefix) is None:
                raise SketchError(f"counters 的前綴必須符合 [A-Za-z_]+，收到：{_short_repr(prefix)}")
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise SketchError(f"counters[{prefix}] 必須是非負整數，收到：{_short_repr(value)}")
            sketch._counters[prefix] = value
        for used_id in list(sketch._entities) + list(sketch._constraints):
            match = _ID_SUFFIX_RE.match(used_id)
            if match is None:
                continue
            prefix, suffix = match.group(1), match.group(2)
            try:
                suffix_num = int(suffix)
            except ValueError as exc:
                raise SketchError(f"id「{used_id[:72]}...」的後綴數字過長，無法解析") from exc
            current = sketch._counters.get(prefix, 0)
            sketch._counters[prefix] = max(current, suffix_num)
        return sketch

    def copy(self) -> "Sketch":
        return copy.deepcopy(self)
