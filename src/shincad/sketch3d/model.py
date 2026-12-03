"""Data model of a 3D sketch (points, lines, 3-point arcs and splines in model space, plus relations).

Pure data: no Qt, no VTK. A 3D sketch lives in world coordinates (mm). Arcs and splines are defined by points
(an arc by start, a point on the arc and end; a spline by the points it passes through), so every relation acts on
points and lines. ``Sketch3D.curves()`` / ``polylines()`` / ``polyline()`` are the clean read API for other modules
(sweep paths, weldments, assembly curves).
"""

from __future__ import annotations

import copy
import math
import numbers
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "AXIS_TYPES",
    "CONSTRAINT3_SPECS",
    "Arc3",
    "Constraint3",
    "Constraint3Spec",
    "Curve3",
    "Line3",
    "Point3",
    "Sketch3D",
    "Sketch3DError",
    "Spline3",
]

Vec3 = tuple[float, float, float]
_JOIN_TOL = 1e-5


class Sketch3DError(ValueError):
    """Invalid 3D sketch data or operation (the message is user-facing, zh-TW)."""


@dataclass(frozen=True)
class Constraint3Spec:
    """What a relation needs: reference kinds (``p`` point, ``l`` line), alternatives, a value."""

    label: str
    #: allowed reference patterns, e.g. ("l", "pp") means one line or two points
    patterns: tuple[str, ...]
    value: str | None = None  # None: no value; "number": a length / coordinate; "point": [x, y, z]
    description: str = ""


CONSTRAINT3_SPECS: dict[str, Constraint3Spec] = {
    "along_x": Constraint3Spec("沿 X", ("l", "pp"), description="直線（或兩點）平行於 X 軸"),
    "along_y": Constraint3Spec("沿 Y", ("l", "pp"), description="直線（或兩點）平行於 Y 軸"),
    "along_z": Constraint3Spec("沿 Z", ("l", "pp"), description="直線（或兩點）平行於 Z 軸"),
    "parallel": Constraint3Spec("平行", ("ll",), description="兩條直線平行"),
    "perpendicular": Constraint3Spec("垂直", ("ll",), description="兩條直線互相垂直"),
    "coincident": Constraint3Spec("重合", ("pp",), description="兩個點重合"),
    "fixed": Constraint3Spec("固定", ("p",), value="point", description="把點固定在目前的位置（value＝[x, y, z]）"),
    "equal": Constraint3Spec("相等", ("ll",), description="兩條直線等長"),
    "distance": Constraint3Spec("距離", ("pp",), value="number", description="兩點距離 (mm)"),
    "length": Constraint3Spec("長度", ("l",), value="number", description="直線長度 (mm)"),
    "coord_x": Constraint3Spec("X 座標", ("p",), value="number", description="點的 X 座標 (mm)"),
    "coord_y": Constraint3Spec("Y 座標", ("p",), value="number", description="點的 Y 座標 (mm)"),
    "coord_z": Constraint3Spec("Z 座標", ("p",), value="number", description="點的 Z 座標 (mm)"),
}
AXIS_TYPES = {"along_x": 0, "along_y": 1, "along_z": 2}
#: Relations that carry a dimension value (they are shown as dimensions in the editor).
DIMENSION_TYPES = tuple(name for name, spec in CONSTRAINT3_SPECS.items() if spec.value == "number")


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise Sketch3DError(f"{name} 必須是數字，收到 {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise Sketch3DError(f"{name} 必須是有限數值，收到 {value!r}")
    return result


@dataclass
class Point3:
    id: str
    x: float
    y: float
    z: float
    #: standalone construction point (not part of any wire)
    construction: bool = False

    @property
    def xyz(self) -> Vec3:
        return (self.x, self.y, self.z)


@dataclass
class Line3:
    id: str
    p1: str
    p2: str
    construction: bool = False


@dataclass
class Arc3:
    """Circular arc through ``start``, ``mid`` (a point on the arc) and ``end``."""

    id: str
    start: str
    mid: str
    end: str
    construction: bool = False


@dataclass
class Spline3:
    id: str
    points: list[str]
    closed: bool = False
    construction: bool = False


@dataclass
class Constraint3:
    id: str
    type: str
    refs: list[str]
    value: Any = None


@dataclass
class Curve3:
    """One drawn curve as seen by other modules: end points and a tessellation."""

    id: str
    kind: str  # "line" | "arc" | "spline"
    start: Vec3
    end: Vec3
    polyline: list[Vec3]
    length: float
    construction: bool = False
    #: ids of the end points in the sketch
    start_id: str = ""
    end_id: str = ""

    def reversed(self) -> "Curve3":
        return Curve3(
            self.id, self.kind, self.end, self.start, list(reversed(self.polyline)), self.length,
            self.construction, self.end_id, self.start_id,
        )


@dataclass
class Sketch3D:
    """Points, lines, arcs, splines and relations in world coordinates."""

    points: dict[str, Point3] = field(default_factory=dict)
    lines: dict[str, Line3] = field(default_factory=dict)
    arcs: dict[str, Arc3] = field(default_factory=dict)
    splines: dict[str, Spline3] = field(default_factory=dict)
    constraints: dict[str, Constraint3] = field(default_factory=dict)

    # -- ids ---------------------------------------------------------------------------------

    def _new_id(self, prefix: str) -> str:
        used = 0
        for table in (self.points, self.lines, self.arcs, self.splines, self.constraints):
            for key in table:
                if key.startswith(prefix) and key[len(prefix):].isdigit():
                    used = max(used, int(key[len(prefix):]))
        return f"{prefix}{used + 1}"

    # -- building ------------------------------------------------------------------------------

    def add_point(self, x: float, y: float, z: float, *, construction: bool = False) -> Point3:
        point = Point3(
            self._new_id("p"), _finite(x, "x"), _finite(y, "y"), _finite(z, "z"), construction=construction
        )
        self.points[point.id] = point
        return point

    def _need_point(self, point_id: str) -> Point3:
        if point_id not in self.points:
            raise Sketch3DError(f"找不到點 {point_id!r}")
        return self.points[point_id]

    def add_line(self, p1: str, p2: str, *, construction: bool = False) -> Line3:
        self._need_point(p1)
        self._need_point(p2)
        if p1 == p2:
            raise Sketch3DError("直線的兩個端點不能是同一個點")
        line = Line3(self._new_id("l"), p1, p2, construction)
        self.lines[line.id] = line
        return line

    def add_arc(self, start: str, mid: str, end: str, *, construction: bool = False) -> Arc3:
        for point_id in (start, mid, end):
            self._need_point(point_id)
        if len({start, mid, end}) != 3:
            raise Sketch3DError("圓弧需要三個不同的點")
        arc = Arc3(self._new_id("a"), start, mid, end, construction)
        self.arcs[arc.id] = arc
        return arc

    def add_spline(self, points: list[str], *, closed: bool = False, construction: bool = False) -> Spline3:
        if len(points) < 2:
            raise Sketch3DError("雲形線至少需要兩個點")
        for point_id in points:
            self._need_point(point_id)
        spline = Spline3(self._new_id("s"), list(points), bool(closed), construction)
        self.splines[spline.id] = spline
        return spline

    def kind_of(self, entity_id: str) -> str | None:
        """"point", "line", "arc", "spline", "constraint" or None."""
        for kind, table in (
            ("point", self.points), ("line", self.lines), ("arc", self.arcs), ("spline", self.splines),
            ("constraint", self.constraints),
        ):
            if entity_id in table:
                return kind
        return None

    def add_constraint(self, ctype: str, refs: list[str], value: Any = None) -> Constraint3:
        spec = CONSTRAINT3_SPECS.get(ctype)
        if spec is None:
            raise Sketch3DError(f"不認得的限制條件 {ctype!r}")
        kinds = "".join("p" if self.kind_of(r) == "point" else "l" if self.kind_of(r) == "line" else "?" for r in refs)
        if kinds not in spec.patterns:
            raise Sketch3DError(f"{spec.label}需要的參照是：{'或'.join(_PATTERN_TEXT[p] for p in spec.patterns)}")
        if len(set(refs)) != len(refs):
            raise Sketch3DError(f"{spec.label}的兩個參照不能相同")
        if spec.value == "number":
            if value is None:
                raise Sketch3DError(f"{spec.label}需要數值")
            value = _finite(value, "value")
            if ctype in ("distance", "length") and value <= 0:
                raise Sketch3DError(f"{spec.label}必須大於 0")
        elif spec.value == "point":
            if value is None:
                point = self.points[refs[0]]
                value = [point.x, point.y, point.z]
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                raise Sketch3DError("固定的 value 必須是 [x, y, z]")
            value = [_finite(v, "value") for v in value]
        else:
            value = None
        constraint = Constraint3(self._new_id("c"), ctype, list(refs), value)
        self.constraints[constraint.id] = constraint
        return constraint

    def remove(self, entity_id: str) -> list[str]:
        """Delete an entity (with everything that depends on it); returns the ids that went away."""
        removed: list[str] = []
        if entity_id in self.constraints:
            del self.constraints[entity_id]
            return [entity_id]
        if entity_id in self.points:
            for line in list(self.lines.values()):
                if entity_id in (line.p1, line.p2):
                    removed += self.remove(line.id)
            for arc in list(self.arcs.values()):
                if entity_id in (arc.start, arc.mid, arc.end):
                    removed += self.remove(arc.id)
            for spline in list(self.splines.values()):
                if entity_id in spline.points:
                    removed += self.remove(spline.id)
            for constraint in list(self.constraints.values()):
                if entity_id in constraint.refs:
                    removed += self.remove(constraint.id)
            del self.points[entity_id]
            return removed + [entity_id]
        for table in (self.lines, self.arcs, self.splines):
            if entity_id in table:
                del table[entity_id]
                for constraint in list(self.constraints.values()):
                    if entity_id in constraint.refs:
                        removed += self.remove(constraint.id)
                return removed + [entity_id]
        raise Sketch3DError(f"找不到 {entity_id!r}")

    def remove_with_points(self, entity_id: str) -> list[str]:
        """Delete a curve and the points only it used (a point that ends a line stays when another curve uses it)."""
        points = self.entity_points(entity_id) if self.kind_of(entity_id) in ("line", "arc", "spline") else []
        removed = self.remove(entity_id)
        for point_id in points:
            if point_id in self.points and not self.point_used(point_id):
                removed += self.remove(point_id)
        return removed

    def point_used(self, point_id: str) -> bool:
        return (
            any(point_id in (l.p1, l.p2) for l in self.lines.values())
            or any(point_id in (a.start, a.mid, a.end) for a in self.arcs.values())
            or any(point_id in s.points for s in self.splines.values())
            or any(point_id in c.refs for c in self.constraints.values())
        )

    def entity_points(self, entity_id: str) -> list[str]:
        if entity_id in self.points:
            return [entity_id]
        if entity_id in self.lines:
            line = self.lines[entity_id]
            return [line.p1, line.p2]
        if entity_id in self.arcs:
            arc = self.arcs[entity_id]
            return [arc.start, arc.mid, arc.end]
        if entity_id in self.splines:
            return list(self.splines[entity_id].points)
        raise Sketch3DError(f"找不到 {entity_id!r}")

    def set_point(self, point_id: str, x: float, y: float, z: float) -> None:
        point = self._need_point(point_id)
        point.x, point.y, point.z = _finite(x, "x"), _finite(y, "y"), _finite(z, "z")

    def set_constraint_value(self, constraint_id: str, value: float) -> None:
        constraint = self.constraints.get(constraint_id)
        if constraint is None:
            raise Sketch3DError(f"找不到限制條件 {constraint_id!r}")
        if CONSTRAINT3_SPECS[constraint.type].value != "number":
            raise Sketch3DError(f"{CONSTRAINT3_SPECS[constraint.type].label}沒有數值")
        value = _finite(value, "value")
        if constraint.type in ("distance", "length") and value <= 0:
            raise Sketch3DError("數值必須大於 0")
        constraint.value = value

    def is_empty(self) -> bool:
        return not (self.points or self.lines or self.arcs or self.splines)

    def entities(self) -> Iterator[str]:
        yield from self.points
        yield from self.lines
        yield from self.arcs
        yield from self.splines

    # -- geometry (read API) ------------------------------------------------------------------

    def curves(self, include_construction: bool = False) -> list[Curve3]:
        """The lines, arcs and splines as tessellated curves, in creation order (lines, arcs, splines)."""
        from shincad.sketch3d import geometry

        return geometry.curves_of(self, include_construction)

    def polylines(self, include_construction: bool = False) -> list[list[Vec3]]:
        """One polyline per curve (the tessellation); the drawing and picking code uses it."""
        return [c.polyline for c in self.curves(include_construction)]

    def chains(self, include_construction: bool = False) -> list[list[Curve3]]:
        """Curves joined end to end (end points within 1e-5 mm), each chain oriented head to tail."""
        from shincad.sketch3d import geometry

        return geometry.chains_of(self.curves(include_construction))

    def polyline(self, include_construction: bool = False) -> list[Vec3]:
        """The longest connected chain as one polyline (``[]`` for an empty sketch).

        This is the stable entry point for consumers that need a path (assembly curves, a sweep path preview).
        """
        chains = self.chains(include_construction)
        if not chains:
            return []
        best = max(chains, key=lambda chain: sum(c.length for c in chain))
        points: list[Vec3] = []
        for curve in best:
            piece = curve.polyline
            points.extend(piece[1:] if points else piece)
        return points

    def bounding_box(self) -> tuple[Vec3, Vec3] | None:
        if not self.points:
            return None
        xs = [p.x for p in self.points.values()]
        ys = [p.y for p in self.points.values()]
        zs = [p.z for p in self.points.values()]
        return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))

    # -- (de)serialisation ------------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "dim": 3,
            "points": [
                {"id": p.id, "x": p.x, "y": p.y, "z": p.z, **({"construction": True} if p.construction else {})}
                for p in self.points.values()
            ],
            "lines": [
                {"id": l.id, "p1": l.p1, "p2": l.p2, **({"construction": True} if l.construction else {})}
                for l in self.lines.values()
            ],
            "arcs": [
                {"id": a.id, "start": a.start, "mid": a.mid, "end": a.end, **({"construction": True} if a.construction else {})}
                for a in self.arcs.values()
            ],
            "splines": [
                {
                    "id": s.id, "points": list(s.points), **({"closed": True} if s.closed else {}),
                    **({"construction": True} if s.construction else {}),
                }
                for s in self.splines.values()
            ],
            "constraints": [
                {"id": c.id, "type": c.type, "refs": list(c.refs), **({"value": copy.deepcopy(c.value)} if c.value is not None else {})}
                for c in self.constraints.values()
            ],
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Sketch3D":
        if not isinstance(data, dict):
            raise Sketch3DError("3D 草圖資料必須是物件")
        sketch = cls()
        try:
            for item in data.get("points", []):
                point = Point3(
                    str(item["id"]), _finite(item["x"], "x"), _finite(item["y"], "y"), _finite(item["z"], "z"),
                    bool(item.get("construction", False)),
                )
                sketch.points[point.id] = point
            for item in data.get("lines", []):
                line = Line3(str(item["id"]), str(item["p1"]), str(item["p2"]), bool(item.get("construction", False)))
                sketch.lines[line.id] = line
            for item in data.get("arcs", []):
                arc = Arc3(
                    str(item["id"]), str(item["start"]), str(item["mid"]), str(item["end"]),
                    bool(item.get("construction", False)),
                )
                sketch.arcs[arc.id] = arc
            for item in data.get("splines", []):
                spline = Spline3(
                    str(item["id"]), [str(p) for p in item["points"]], bool(item.get("closed", False)),
                    bool(item.get("construction", False)),
                )
                sketch.splines[spline.id] = spline
            for item in data.get("constraints", []):
                constraint = Constraint3(str(item["id"]), str(item["type"]), [str(r) for r in item["refs"]], item.get("value"))
                sketch.constraints[constraint.id] = constraint
        except (KeyError, TypeError) as exc:
            raise Sketch3DError(f"3D 草圖資料格式不正確：{exc}") from None
        sketch.validate()
        return sketch

    def validate(self) -> None:
        """Every reference must exist and every relation must fit its type."""
        for line in self.lines.values():
            for point_id in (line.p1, line.p2):
                self._need_point(point_id)
        for arc in self.arcs.values():
            for point_id in (arc.start, arc.mid, arc.end):
                self._need_point(point_id)
        for spline in self.splines.values():
            if len(spline.points) < 2:
                raise Sketch3DError(f"雲形線 {spline.id} 至少需要兩個點")
            for point_id in spline.points:
                self._need_point(point_id)
        for constraint in self.constraints.values():
            spec = CONSTRAINT3_SPECS.get(constraint.type)
            if spec is None:
                raise Sketch3DError(f"限制條件 {constraint.id} 的型別 {constraint.type!r} 不認得")
            kinds = "".join(
                "p" if self.kind_of(r) == "point" else "l" if self.kind_of(r) == "line" else "?" for r in constraint.refs
            )
            if kinds not in spec.patterns:
                raise Sketch3DError(f"限制條件 {constraint.id}（{spec.label}）的參照不正確：{constraint.refs}")
            if spec.value == "number":
                _finite(constraint.value, f"限制條件 {constraint.id} 的 value")

    def copy(self) -> "Sketch3D":
        return Sketch3D.from_dict(self.to_dict())


_PATTERN_TEXT = {"p": "一個點", "pp": "兩個點", "l": "一條直線", "ll": "兩條直線"}
