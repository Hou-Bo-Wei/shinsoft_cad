"""Relations the sketch editor offers on top of the engine's constraint types (pure, no Qt/VTK).

* Composite relations 共線 and 同心 are built from several engine constraints.
* A dimension typed as 0 (or an angle of 0 / 180 degrees) is degenerate for the solver; SolidWorks
  users expect it to mean a relation, so :func:`zero_relation` names the relation to use instead.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from shincad.gui.sketch.geometry2d import dist, point_line_distance, xy
from shincad.sketch.errors import SketchError
from shincad.sketch.model import CONSTRAINT_SPECS, Arc, Circle, Line, Point, Sketch
from shincad.sketch.solver import solve_sketch

#: Relations built from several engine constraints (name -> label).
COMPOSITE_RELATIONS = {"collinear": "共線", "concentric": "同心"}
#: Labels of the relations a zero dimension can turn into (where they differ from the engine's label).
RELATION_NOUNS = {
    "point_on": "點在線上", "coincident": "重合", "parallel": "平行", "tangent": "相切", **COMPOSITE_RELATIONS,
}

#: Two lines closer than this (degrees) to parallel count as parallel when picking the relation.
PARALLEL_DEG = 0.1
_TOL = 1e-6
_ZERO = 1e-9


#: 「點在圖元上」 for a spline / an ellipse target.
POINT_ON_LABELS = {"spline": "點在雲形線上", "ellipse": "點在橢圓上"}


def relation_label(name: str) -> str:
    """The user-facing name of a constraint type or composite relation."""
    return COMPOSITE_RELATIONS.get(name) or CONSTRAINT_SPECS[name].label


def relation_label_for(sketch: Sketch, name: str, refs: Iterable[str]) -> str:
    """Like :func:`relation_label`, but a point on a spline / ellipse says so (點在雲形線上 / 點在橢圓上)."""
    refs = list(refs)
    if name == "point_on" and len(refs) == 2:
        target = sketch.entities.get(refs[1])
        if target is not None and target.kind in POINT_ON_LABELS:
            return POINT_ON_LABELS[target.kind]
    return relation_label(name)


def constraint_display_name(sketch: Sketch, constraint_id: str) -> str:
    """A readable name for a constraint in messages: 「平行8」, 「水平距離3（50 mm）」 (not the internal id ``cn8``)."""
    constraint = next((c for c in sketch.constraints if c.id == constraint_id), None)
    if constraint is None:
        return constraint_id
    number = "".join(ch for ch in constraint.id if ch.isdigit())
    spec = CONSTRAINT_SPECS.get(constraint.type)
    if spec is not None and spec.value_required and constraint.value is not None:
        unit = "°" if constraint.type == "angle" else " mm"
        return f"{spec.label}尺寸{number}（{constraint.value:g}{unit}）"
    return f"{relation_label_for(sketch, constraint.type, constraint.refs)}{number}"


# -- typed values ------------------------------------------------------------------------------------


def check_dimension_value(dim_type: str, value: float) -> None:
    """Reject values no dimension can have, with a message for the user (zh-TW)."""
    if dim_type in ("distance", "hdistance", "vdistance") and value < 0.0:
        label = {"distance": "距離", "hdistance": "水平距離", "vdistance": "垂直距離"}[dim_type]
        raise SketchError(f"{label}不可為負值")
    if dim_type in ("radius", "diameter") and value <= 0.0:
        raise SketchError(f"{'半徑' if dim_type == 'radius' else '直徑'}必須大於 0")
    if dim_type == "angle" and not 0.0 <= value <= 180.0:
        raise SketchError("角度必須介於 0° 與 180° 之間")


def zero_relation(
    sketch: Sketch, dim_type: str, refs: tuple[str, ...], value: float, conditions: tuple[str, ...] | None = None
) -> tuple[str, tuple[str, ...]] | None:
    """The relation a degenerate value stands for, as ``(name, refs)``; None for an ordinary value.

    angle 0 / 180 -> 平行 · distance 0: point-point -> 重合 (centres: 同心), point-line -> 點在線上,
    parallel lines -> 共線 · edge distance 0 (nearest edges): circle-circle / circle-line -> 相切,
    point or centre to a circle's edge -> 點在圓上 (the farthest edge cannot touch).
    """
    entities = [sketch.get(r) for r in refs]
    if dim_type == "edge_distance":
        return _edge_zero_relation(sketch, refs, value, conditions or ())
    if dim_type == "angle":
        if abs(value) < _ZERO or abs(value - 180.0) < _ZERO:
            return "parallel", tuple(refs)
        return None
    if dim_type != "distance" or abs(value) >= _ZERO:
        return None
    first, second = entities
    assert isinstance(first, Point)
    if isinstance(second, Point):
        if any({ln.p1, ln.p2} == {first.id, second.id} for ln in sketch.lines):
            raise SketchError("線段長度必須大於 0")
        return "coincident", tuple(refs)
    assert isinstance(second, Line)
    if first.id in (second.p1, second.p2):
        raise SketchError("點是這條線的端點，距離本來就是 0")
    other = _parallel_line_through(sketch, first.id, second)
    if other is not None:
        return "collinear", (second.id, other.id)
    return "point_on", tuple(refs)


def _edge_zero_relation(
    sketch: Sketch, refs: tuple[str, ...], value: float, conditions: tuple[str, ...]
) -> tuple[str, tuple[str, ...]] | None:
    if abs(value) >= _ZERO:
        return None
    entities = [sketch.get(r) for r in refs]
    curves = [i for i, e in enumerate(entities) if isinstance(e, (Circle, Arc))]
    if any(conditions[i] == "max" for i in curves):
        raise SketchError("最大距離不可為 0（最遠的邊不會相碰）")
    nearest = [i for i in curves if conditions[i] == "min"]
    if len(curves) == 2 and len(nearest) == 2:
        return "tangent", tuple(refs)
    if len(curves) == 1:
        other = 1 - curves[0]
        if isinstance(entities[other], Line):
            return "tangent", tuple(refs)
        return "point_on", (refs[other], refs[curves[0]])
    edge = nearest[0]  # one centre, one nearest edge
    centre = entities[1 - edge].center  # type: ignore[union-attr]
    return "point_on", (centre, refs[edge])


def _parallel_line_through(sketch: Sketch, point_id: str, line: Line) -> Line | None:
    """The line that ends at ``point_id`` and is parallel to ``line`` (the pair a line-to-line distance is about)."""
    a, b = xy(sketch, line.p1), xy(sketch, line.p2)
    d1 = (b[0] - a[0], b[1] - a[1])
    for other in sketch.lines:
        if other.id == line.id or point_id not in (other.p1, other.p2):
            continue
        c, d = xy(sketch, other.p1), xy(sketch, other.p2)
        d2 = (d[0] - c[0], d[1] - c[1])
        norm = math.hypot(*d1) * math.hypot(*d2)
        if norm == 0.0:
            continue
        sine = abs(d1[0] * d2[1] - d1[1] * d2[0]) / norm
        if math.degrees(math.asin(min(1.0, sine))) < PARALLEL_DEG:
            return other
    return None


# -- what already holds ------------------------------------------------------------------------------


def linked_points(sketch: Sketch, a: str, b: str) -> bool:
    """True when two points are the same or joined by (a chain of) coincident constraints."""
    groups: dict[str, str] = {}

    def find(x: str) -> str:
        while groups.get(x, x) != x:
            x = groups[x]
        return x

    for c in sketch.constraints:
        if c.type == "coincident":
            groups[find(c.refs[0])] = find(c.refs[1])
    return find(a) == find(b)


def has_constraint(sketch: Sketch, type_name: str, refs: Iterable[str]) -> bool:
    key = frozenset(refs)
    return any(c.type == type_name and frozenset(c.refs) == key and not c.reference for c in sketch.constraints)


def _holds(sketch: Sketch, type_name: str, refs: tuple[str, ...]) -> bool:
    """Whether the current geometry already satisfies the relation (only for the types used here)."""
    entities = [sketch.get(r) for r in refs]
    if type_name == "coincident":
        return dist(xy(sketch, refs[0]), xy(sketch, refs[1])) < _TOL
    if type_name == "point_on":
        point, target = entities
        assert isinstance(point, Point)
        if isinstance(target, Line):
            return point_line_distance(xy(sketch, point.id), xy(sketch, target.p1), xy(sketch, target.p2)) < _TOL
        if isinstance(target, Circle):
            return abs(dist(xy(sketch, point.id), xy(sketch, target.center)) - target.radius) < _TOL
        if isinstance(target, Arc):
            centre = xy(sketch, target.center)
            return abs(dist(xy(sketch, point.id), centre) - dist(centre, xy(sketch, target.start))) < _TOL
        return False
    if type_name == "parallel":
        first, second = entities
        assert isinstance(first, Line) and isinstance(second, Line)
        a, b, c, d = (xy(sketch, p) for p in (first.p1, first.p2, second.p1, second.p2))
        d1, d2 = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1])
        norm = math.hypot(*d1) * math.hypot(*d2)
        return norm > 0.0 and abs(d1[0] * d2[1] - d1[1] * d2[0]) / norm < _TOL
    return False


def _fails(sketch: Sketch) -> bool:
    return solve_sketch(sketch, apply=False).status in ("inconsistent", "over_constrained")


def is_implied(sketch: Sketch, type_name: str, refs: tuple[str, ...]) -> bool:
    """True when the relation already holds and adding it would only be redundant.

    The engine cannot tell a redundant constraint from a contradicting one, so this is: it holds in
    the geometry now, and the sketch solves now but not with the constraint added.
    """
    if not _holds(sketch, type_name, refs) or _fails(sketch):
        return False
    probe = sketch.copy()
    probe.add_constraint(type_name, list(refs))
    return _fails(probe)


def add_independent(sketch: Sketch, type_name: str, refs: tuple[str, ...]) -> str | None:
    """Add a constraint unless it exists or is implied by the others; the new id, or None."""
    if has_constraint(sketch, type_name, refs) or is_implied(sketch, type_name, refs):
        return None
    return sketch.add_constraint(type_name, list(refs))


def add_relation(sketch: Sketch, name: str, refs: tuple[str, ...]) -> list[str]:
    """Add relation ``name`` (an engine type or a composite one); ids added, empty when it already holds."""
    if name not in COMPOSITE_RELATIONS:
        added = add_independent(sketch, name, tuple(refs))
        return [added] if added else []
    entities = [sketch.get(r) for r in refs]
    added_ids: list[str | None] = []
    if name == "concentric":
        if len(refs) != 2 or not all(isinstance(e, (Circle, Arc)) for e in entities):
            raise SketchError("同心需要選取兩個圓或圓弧")
        first, second = entities[0].center, entities[1].center  # type: ignore[union-attr]
        if not linked_points(sketch, first, second):
            added_ids.append(add_independent(sketch, "coincident", (first, second)))
    else:
        if len(refs) != 2 or not all(isinstance(e, Line) for e in entities):
            raise SketchError("共線需要選取兩條直線")
        fixed = sketch.external_members()
        line_a, line_b = entities  # type: ignore[misc]
        if line_b.id in fixed and line_a.id not in fixed:
            line_a, line_b = line_b, line_a  # the model's line stays, the sketch's line moves
        if line_a.id in fixed and line_b.id in fixed:
            raise SketchError("兩條都是模型參考，無法加入共線")
        added_ids.append(add_independent(sketch, "parallel", (line_a.id, line_b.id)))
        touching = any(linked_points(sketch, p, q) for p in (line_a.p1, line_a.p2) for q in (line_b.p1, line_b.p2))
        if not touching:
            added_ids.append(add_independent(sketch, "point_on", (line_a.p1, line_b.id)))
    return [i for i in added_ids if i]
