"""SolidWorks-style 2D sketch data model: entities, constraints and serialization."""

from __future__ import annotations

import copy
import math
import numbers
import re
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, ClassVar, Mapping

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


Entity = Point | Line | Circle | Arc

_KIND_FIELDS: dict[str, frozenset[str]] = {
    "point": frozenset({"kind", "id", "x", "y"}),
    "line": frozenset({"kind", "id", "p1", "p2", "construction"}),
    "circle": frozenset({"kind", "id", "center", "radius", "construction"}),
    "arc": frozenset({"kind", "id", "center", "start", "end", "construction"}),
}


def _entity_from_dict(record: Any, context: str) -> Entity:
    if not isinstance(record, dict):
        raise SketchError(f"{context} 必須是物件，收到：{_short_repr(record)}")
    kind = record.get("kind")
    if not isinstance(kind, str) or kind not in _KIND_FIELDS:
        raise SketchError(f"{context} 有未知 kind：{_short_repr(kind)}")
    fields = _KIND_FIELDS[kind]
    missing = fields - set(record)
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
        (("point", "line"), ("point", "circle"), ("point", "arc")),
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
        try:
            constraint = self._check_constraint(type, refs, value, None, placement, reference, conditions)
            return self._register_constraint(constraint)
        except SketchError:
            self._restore_counters(snapshot)
            raise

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
        while True:
            grown = {
                eid
                for eid, ent in self._entities.items()
                if eid not in doomed
                and any(ref in doomed for ref in _entity_point_refs(ent))
            }
            if not grown:
                break
            doomed |= grown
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

    def external_source(self, id: str) -> dict[str, Any] | None:
        source = self._externals.get(id)
        return copy.deepcopy(source) if source is not None else None

    def find_external(self, source: Mapping[str, Any]) -> str | None:
        """Id of the external entity made from the same ``source``, if the sketch has one."""
        for eid, existing in self._externals.items():
            if existing == source and eid in self._entities:
                return eid
        return None

    def add_external(self, geometry: tuple, source: Mapping[str, Any]) -> str:
        """Add a linked external reference and return the id of its entity.

        ``geometry`` is ``("point", (x, y))``, ``("line", a, b)``, ``("circle", centre, r)`` or
        ``("arc", centre, start, end)`` in sketch coordinates; the entity is a construction one,
        fixed for the solver, and ``source`` (a JSON-safe dict, see ``sketch.external``) is how
        its position is found again at every rebuild. The same source gives the same entity.
        """
        if not isinstance(source, Mapping) or not isinstance(source.get("type"), str):
            raise SketchError(f"外部參考的來源必須是含 type 的物件，收到：{_short_repr(source)}")
        source = copy.deepcopy(dict(source))
        existing = self.find_external(source)
        if existing is not None:
            return existing
        kind = geometry[0]
        snapshot = self._snapshot_counters()
        added: list[str] = []
        try:
            if kind == "point":
                eid = self.add_point(*geometry[1])
                added.append(eid)
            elif kind == "line":
                eid, p1, p2 = self.add_line_xy(*geometry[1], *geometry[2], construction=True)
                added += [eid, p1, p2]
            elif kind == "circle":
                eid, center = self.add_circle_xy(*geometry[1], geometry[2], construction=True)
                added += [eid, center]
            elif kind == "arc":
                center = self.add_point(*geometry[1])
                start = self.add_point(*geometry[2])
                end = self.add_point(*geometry[3])
                eid = self.add_arc(center, start, end, construction=True)
                added += [eid, center, start, end]
            else:
                raise SketchError(f"未知的外部參考幾何：{_short_repr(kind)}")
        except SketchError:
            for new_id in added:
                self._entities.pop(new_id, None)
            self._restore_counters(snapshot)
            raise
        self._externals[eid] = source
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
                continue
            members = {eid, *_entity_point_refs(entity)}
            if not (members & used):
                removed.extend(self.remove_entity(eid))
        return removed

    def bounding_box(self) -> tuple[float, float, float, float] | None:
        external = self.external_members()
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
            data["externals"] = [
                {"id": eid, "source": copy.deepcopy(source)} for eid, source in self._externals.items()
            ]
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Sketch":
        if not isinstance(d, dict):
            raise SketchError(f"草圖資料必須是物件，收到：{_short_repr(d)}")
        expected = {"version", "name", "plane", "entities", "constraints", "counters"}
        missing = expected - set(d)
        if missing:
            raise SketchError(f"草圖資料缺少鍵：{sorted(map(str, missing))}")
        unknown = set(d) - expected - {"externals"}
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
                or set(record) != {"id", "source"}
                or not isinstance(record["source"], dict)
                or not isinstance(record["source"].get("type"), str)
            ):
                raise SketchError(f"externals[{index}] 必須是 {{id, source: {{type, ...}}}}，收到：{_short_repr(record)}")
            if record["id"] not in sketch._entities:
                raise SketchError(f"externals[{index}] 的圖元「{record['id']}」不存在")
            sketch._externals[record["id"]] = copy.deepcopy(record["source"])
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
