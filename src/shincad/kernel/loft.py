"""Loft (疊層拉伸) with guide curves and start / end constraints.

A plain loft through the outlines of the profiles is one kernel call (``sweep.loft_faces``). Guide
curves and end constraints are done by building the sections ourselves: every outline is sampled
edge by edge into points, the sections between two profiles are interpolated from those points, a
guide pulls each section onto the guide curve, a constraint adds a section a little way along the
required direction after the first (or before the last) profile, and the kernel lofts through all
of them. Straight edges stay straight, curved ones become splines through the samples.

Pure geometry on ``cadquery`` shapes; failures raise ``KernelError`` with a zh-TW message.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cadquery
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.TopAbs import TopAbs_REVERSED
from OCP.gp import gp_Pnt, gp_Vec

from shincad.kernel import solid_ops
from shincad.kernel.errors import KernelError
from shincad.kernel.sweep import _Curve, _check_solid

__all__ = ["END_KINDS", "EndConstraint", "loft_sections"]

Vec3 = tuple[float, float, float]
Points = list[list[Vec3]]  # per edge, the sample points along it

END_KINDS = ("none", "normal", "direction", "face")

_CURVE_SAMPLES = 12  # segments per curved edge
_INTERIOR_SECTIONS = 7  # extra sections between two profiles when a guide shapes them
_GUIDE_SAMPLES = 400
_MAX_TANGENT_FRACTION = 0.35


@dataclass
class EndConstraint:
    """How the loft leaves its first profile or arrives at its last one."""

    kind: str = "none"
    #: ``direction``: the travel direction at this end (not necessarily unit).
    direction: Vec3 | None = None
    #: ``face``: faces of the model the loft surface continues tangentially.
    faces: list[cadquery.Face] = field(default_factory=list)
    #: Strength of the constraint: 1 is the usual, larger bulges more before turning to the next profile.
    length: float = 1.0


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a: Vec3, k: float) -> Vec3:
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _len(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a: Vec3) -> Vec3:
    n = _len(a)
    if n < 1e-12:
        raise KernelError("方向向量不可為零向量")
    return (a[0] / n, a[1] / n, a[2] / n)


def _lerp(a: Vec3, b: Vec3, t: float) -> Vec3:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


# ---------------------------------------------------------------------------
# sampling the outlines
# ---------------------------------------------------------------------------


def _ordered_edges(wire: cadquery.Wire) -> list[tuple[cadquery.Edge, bool]]:
    """Edges of the wire in travel order with ``True`` when the wire runs against the edge's own direction."""
    explorer = BRepTools_WireExplorer(wire.wrapped)
    result: list[tuple[cadquery.Edge, bool]] = []
    while explorer.More():
        edge = explorer.Current()
        result.append((cadquery.Edge(edge), explorer.Orientation() == TopAbs_REVERSED))
        explorer.Next()
    return result


def _edge_points(edge: cadquery.Edge, backwards: bool, segments: int) -> list[Vec3]:
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    points: list[Vec3] = []
    for k in range(segments + 1):
        p = adaptor.Value(first + (last - first) * k / segments)
        points.append((p.X(), p.Y(), p.Z()))
    if backwards:
        points.reverse()
    return points


@dataclass
class _Outline:
    """A profile outline: edges in travel order, with their kind and sample points."""

    kinds: list[str]  # "LINE" or something else
    points: Points

    @property
    def starts(self) -> list[Vec3]:
        return [edge[0] for edge in self.points]


def _outline(wire: cadquery.Wire) -> _Outline:
    kinds: list[str] = []
    points: Points = []
    for edge, backwards in _ordered_edges(wire):
        kind = edge.geomType()
        kinds.append("LINE" if kind == "LINE" else "CURVE")
        points.append(_edge_points(edge, backwards, 1 if kind == "LINE" else _CURVE_SAMPLES))
    return _Outline(kinds, points)


def _resample_line(points: list[Vec3]) -> list[Vec3]:
    first, last = points[0], points[-1]
    return [_lerp(first, last, k / _CURVE_SAMPLES) for k in range(_CURVE_SAMPLES + 1)]


def _match(reference: _Outline, outline: _Outline) -> _Outline:
    """``outline`` re-ordered (start edge, direction) to follow ``reference`` as closely as possible."""
    n = len(reference.kinds)
    if len(outline.kinds) != n:
        raise KernelError(
            f"使用引導曲線或相切條件時，所有輪廓的邊數必須相同（{n} 條與 {len(outline.kinds)} 條）；"
            "請讓各輪廓用相同數量的線／弧"
        )
    candidates: list[_Outline] = []
    forward = outline
    backward = _Outline(
        list(reversed(outline.kinds)), [list(reversed(edge)) for edge in reversed(outline.points)]
    )
    for base in (forward, backward):
        for shift in range(n):
            kinds = base.kinds[shift:] + base.kinds[:shift]
            points = base.points[shift:] + base.points[:shift]
            if n == 1 and shift == 0:
                candidates.extend(_ring_shifts(_Outline(kinds, points)))
            else:
                candidates.append(_Outline(kinds, points))
    best = min(candidates, key=lambda c: sum(_len(_sub(a, b)) for a, b in zip(c.starts, reference.starts)))
    return best


def _ring_shifts(outline: _Outline) -> list[_Outline]:
    """A closed single-edge outline started at each of its sample points (so a circle can turn to match)."""
    ring = outline.points[0][:-1]
    shifts = []
    for k in range(len(ring)):
        rotated = ring[k:] + ring[:k]
        shifts.append(_Outline(list(outline.kinds), [rotated + [rotated[0]]]))
    return shifts


def _unify(outlines: list[_Outline]) -> list[_Outline]:
    """Make the sample structure identical: an edge is straight only when it is straight in every outline."""
    n = len(outlines[0].kinds)
    kinds = ["LINE" if all(o.kinds[i] == "LINE" for o in outlines) else "CURVE" for i in range(n)]
    result = []
    for outline in outlines:
        points = []
        for i, kind in enumerate(kinds):
            edge = outline.points[i]
            points.append(edge if kind == "CURVE" and outline.kinds[i] == "CURVE" else (
                [edge[0], edge[-1]] if kind == "LINE" else _resample_line(edge)
            ))
        result.append(_Outline(kinds, points))
    return result


# ---------------------------------------------------------------------------
# sections from samples
# ---------------------------------------------------------------------------


def _snap(points: Points) -> Points:
    """Make consecutive edges (and the last with the first) share their end points exactly."""
    snapped = [list(edge) for edge in points]
    for i in range(len(snapped)):
        nxt = snapped[(i + 1) % len(snapped)]
        if len(snapped) == 1:
            snapped[0][-1] = snapped[0][0]
        else:
            nxt[0] = snapped[i][-1]
    return snapped


def _wire_from(kinds: list[str], points: Points) -> cadquery.Wire:
    snapped = _snap(points)
    edges = []
    for kind, edge in zip(kinds, snapped):
        vectors = [cadquery.Vector(*p) for p in edge]
        if kind == "LINE":
            edges.append(cadquery.Edge.makeLine(vectors[0], vectors[-1]))
        elif len(kinds) == 1:
            edges.append(cadquery.Edge.makeSpline(vectors[:-1], periodic=True))
        else:
            edges.append(cadquery.Edge.makeSpline(vectors))
    try:
        return cadquery.Wire.assembleEdges(edges)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"疊層拉伸的斷面無法接成封閉的線：{exc}") from None


def _flat(points: Points) -> list[Vec3]:
    return [p for edge in points for p in edge]


def _unflat(flat: list[Vec3], like: Points) -> Points:
    result: Points = []
    index = 0
    for edge in like:
        result.append(flat[index:index + len(edge)])
        index += len(edge)
    return result


def _point_at(flat: list[Vec3], u: float) -> Vec3:
    u = max(0.0, min(float(len(flat) - 1), u))
    k = min(int(u), len(flat) - 2)
    return _lerp(flat[k], flat[k + 1], u - k)


def _closest_sample(flat: list[Vec3], target: Vec3) -> tuple[float, float]:
    """(fractional index of the closest point on the polyline, its distance)."""
    best = (0.0, math.inf)
    for k in range(len(flat) - 1):
        a, b = flat[k], flat[k + 1]
        ab = _sub(b, a)
        denom = _dot(ab, ab)
        t = 0.0 if denom < 1e-18 else max(0.0, min(1.0, _dot(_sub(target, a), ab) / denom))
        d = _len(_sub(target, _lerp(a, b, t)))
        if d < best[1]:
            best = (k + t, d)
    return best


# ---------------------------------------------------------------------------
# guides
# ---------------------------------------------------------------------------


@dataclass
class _GuideLink:
    curve: _Curve
    #: guide parameter fraction where it meets each profile
    fractions: list[float]
    #: position along the outline (index into the flat samples) where it meets each profile
    positions: list[float]


def _link_guide(guide: cadquery.Wire, flats: list[list[Vec3]], number: int) -> _GuideLink:
    curve = _Curve(guide)
    samples = [(k / _GUIDE_SAMPLES, curve.at(k / _GUIDE_SAMPLES, False)[0]) for k in range(_GUIDE_SAMPLES + 1)]
    fractions: list[float] = []
    positions: list[float] = []
    for index, flat in enumerate(flats):
        size = max(_len(_sub(a, b)) for a in flat[:: max(1, len(flat) // 8)] for b in flat[:: max(1, len(flat) // 8)])
        best: tuple[float, float, float] | None = None
        for fraction, point in samples:
            position, distance = _closest_sample(flat, point)
            if best is None or distance < best[0]:
                best = (distance, fraction, position)
        assert best is not None
        if best[0] > 0.02 * max(size, 1e-9) + 1e-3:
            raise KernelError(
                f"引導曲線{number}沒有碰到第 {index + 1} 個輪廓（最近距離 {best[0]:.3g} mm）："
                "引導曲線必須貫穿每個輪廓的輪廓線"
            )
        # refine the meeting parameter along the guide by a local search
        lo = max(0.0, best[1] - 1.0 / _GUIDE_SAMPLES)
        hi = min(1.0, best[1] + 1.0 / _GUIDE_SAMPLES)
        for _ in range(30):
            m1, m2 = lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0
            d1 = _closest_sample(flat, curve.at(m1, False)[0])[1]
            d2 = _closest_sample(flat, curve.at(m2, False)[0])[1]
            if d1 < d2:
                hi = m2
            else:
                lo = m1
        fraction = (lo + hi) / 2.0
        position, _ = _closest_sample(flat, curve.at(fraction, False)[0])
        fractions.append(fraction)
        positions.append(position)
    increasing = all(b > a for a, b in zip(fractions, fractions[1:]))
    decreasing = all(b < a for a, b in zip(fractions, fractions[1:]))
    if not (increasing or decreasing):
        raise KernelError(f"引導曲線{number}經過各輪廓的順序和輪廓順序不一致：請把引導曲線的畫法順序或輪廓順序調整成一致")
    return _GuideLink(curve, fractions, positions)


def _rotation_between(a: Vec3, b: Vec3):
    """Function rotating vectors by the smallest rotation that turns unit ``a`` onto unit ``b``."""
    axis = _cross(a, b)
    s = _len(axis)
    c = _dot(a, b)
    if s < 1e-12:
        if c > 0:
            return lambda v: v
        helper = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
        axis = _unit(_cross(a, helper))
        return lambda v: _add(_mul(v, -1.0), _mul(axis, 2.0 * _dot(v, axis)))
    k = _mul(axis, 1.0 / s)

    def rotate(v: Vec3) -> Vec3:
        return _add(_add(_mul(v, c), _mul(_cross(k, v), s)), _mul(k, _dot(k, v) * (1.0 - c)))

    return rotate


def _pull_onto_guides(
    flat: list[Vec3], links: list[_GuideLink], segment: int, t: float
) -> list[Vec3]:
    """Move the section (flat samples, between profile ``segment`` and the next at fraction ``t``) onto the guides."""
    targets: list[tuple[Vec3, Vec3]] = []
    for link in links:
        f = link.fractions[segment] + t * (link.fractions[segment + 1] - link.fractions[segment])
        u = link.positions[segment] + t * (link.positions[segment + 1] - link.positions[segment])
        targets.append((_point_at(flat, u), link.curve.at(f, False)[0]))
    if len(targets) == 1:
        shift = _sub(targets[0][1], targets[0][0])
        return [_add(p, shift) for p in flat]
    (pa, ga), (pb, gb) = targets[0], targets[1]
    v, w = _sub(pb, pa), _sub(gb, ga)
    if _len(v) < 1e-9 or _len(w) < 1e-9:
        raise KernelError("兩條引導曲線在某個斷面重合，輪廓會縮成一點")
    rotate = _rotation_between(_unit(v), _unit(w))
    factor = _len(w) / _len(v)
    return [_add(ga, _mul(rotate(_sub(p, pa)), factor)) for p in flat]


# ---------------------------------------------------------------------------
# end constraints
# ---------------------------------------------------------------------------


def _plane_normal_towards(flat: list[Vec3], toward: Vec3) -> Vec3:
    """Normal of the outline's plane (Newell's method), turned to point towards ``toward``."""
    nx = ny = nz = 0.0
    for a, b in zip(flat, flat[1:] + flat[:1]):
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    normal = _unit((nx, ny, nz))
    center = _mul(tuple(map(sum, zip(*flat))), 1.0 / len(flat))  # type: ignore[arg-type]
    return normal if _dot(normal, _sub(toward, center)) >= 0.0 else _mul(normal, -1.0)


def _face_directions(points: Points, faces: list[cadquery.Face]) -> list[list[Vec3]]:
    """For every sample the direction in which the nearest face continues beyond the outline."""
    result: list[list[Vec3]] = []
    for edge in points:
        row: list[Vec3] = []
        for index, p in enumerate(edge):
            before = edge[max(0, index - 1)]
            after = edge[min(len(edge) - 1, index + 1)]
            tangent = _unit(_sub(after, before)) if _len(_sub(after, before)) > 1e-12 else (1.0, 0.0, 0.0)
            found = []
            for face in faces:
                q, normal, _ = solid_ops.project_to_face(face, p)
                found.append((_len(_sub(q, p)), normal, face))
            nearest = min(d for d, _, _ in found)
            # faces tied for nearest (the point is on their shared edge): the one that is not parallel to the outline
            candidates = [(_cross(normal, tangent), face) for d, normal, face in found if d <= nearest + 1e-6]
            side, face = max(candidates, key=lambda item: _len(item[0]))
            if _len(side) < 1e-9:
                raise KernelError("輪廓線與相切的面垂直或平行，無法決定相切方向")
            side = _unit(side)
            center = face.Center()
            if _dot(side, _sub(p, (center.x, center.y, center.z))) < 0.0:
                side = _mul(side, -1.0)
            row.append(side)
        result.append(row)
    # a corner is shared by two edges: both ends take the average so the section stays closed
    n = len(result)
    for i in range(n):
        a_end, b_start = result[i][-1], result[(i + 1) % n][0]
        mean = _add(a_end, b_start)
        mean = _unit(mean) if _len(mean) > 1e-9 else a_end
        result[i][-1] = mean
        result[(i + 1) % n][0] = mean
    return result


def _end_directions(
    constraint: EndConstraint, points: Points, flat: list[Vec3], toward: Vec3, arriving: bool
) -> list[list[Vec3]] | None:
    """Per sample direction the loft travels in at this end (``None`` for no constraint).

    At the first profile that is the way the loft leaves it, at the last profile the way it arrives.
    """
    if constraint.kind == "none":
        return None
    sign = -1.0 if arriving else 1.0
    if constraint.kind == "normal":
        # ``toward`` is the next (first profile) or previous (last profile) profile's centre
        d = _mul(_plane_normal_towards(flat, toward), sign)
        return [[d] * len(edge) for edge in points]
    if constraint.kind == "direction":
        if constraint.direction is None:
            raise KernelError("相切條件為方向向量時必須提供方向")
        d = _unit(constraint.direction)
        return [[d] * len(edge) for edge in points]
    if constraint.kind == "face":
        if not constraint.faces:
            raise KernelError("相切條件為面時必須選取相鄰的面")
        # the faces continue away from their own region; at the last profile the loft travels towards them
        return [[_mul(d, sign) for d in row] for row in _face_directions(points, constraint.faces)]
    raise KernelError(f"不認得的相切條件 {constraint.kind!r}")


# ---------------------------------------------------------------------------
# the loft
# ---------------------------------------------------------------------------


def _oriented_wires(faces: list[cadquery.Face]) -> list[cadquery.Wire]:
    """Outer wires turned so that all outlines go round the same way seen along the loft."""
    centers = [f.Center() for f in faces]
    direction = centers[-1] - centers[0]
    if direction.Length < 1e-6:
        direction = faces[0].normalAt()
    wires = []
    for face in faces:
        wire = face.outerWire()
        if face.normalAt().dot(direction) < 0:
            wire = cadquery.Wire(wire.wrapped.Reversed())
        wires.append(wire)
    return wires


def _tangent_section(
    wire: cadquery.Wire, constraint: EndConstraint, toward: Vec3, shift: float, arriving: bool
) -> cadquery.Wire:
    """The outline of ``wire`` moved ``shift`` along the travel direction of ``constraint`` (backwards at the end)."""
    outline = _outline(wire)
    flat = _flat(outline.points)
    directions = _end_directions(constraint, outline.points, flat, toward, arriving)
    assert directions is not None
    sign = -1.0 if arriving else 1.0
    moved = [_add(p, _mul(d, sign * shift)) for p, d in zip(flat, _flat(directions))]
    return _wire_from(outline.kinds, _unflat(moved, outline.points))


def loft_sections(
    faces: list[cadquery.Face],
    *,
    guides: list[cadquery.Wire] | None = None,
    start: EndConstraint | None = None,
    end: EndConstraint | None = None,
) -> cadquery.Shape:
    """Smooth loft through the outer outlines of ``faces`` with guide curves and end constraints.

    With end constraints only, the profiles keep their own outlines and a copy of the first / last one,
    moved a little way along the constraint direction, is added next to it; the profiles may have
    different numbers of edges. Guide curves need the same number of edges in every profile.
    """
    guides = list(guides or [])
    start = start or EndConstraint()
    end = end or EndConstraint()
    if len(faces) < 2:
        raise KernelError("疊層拉伸至少需要兩個輪廓")
    if len(guides) > 2:
        raise KernelError("疊層拉伸最多支援兩條引導曲線")
    for number, face in enumerate(faces, start=1):
        if face.innerWires():
            raise KernelError(f"第 {number} 個輪廓含有孔，疊層拉伸目前只支援沒有孔的輪廓")
    hint = "輪廓的順序、引導曲線或相切條件可能讓結果扭曲或自我相交"
    count = len(faces)
    face_centers = [f.Center() for f in faces]
    centers = [(c.x, c.y, c.z) for c in face_centers]
    if not guides:
        wires = _oriented_wires(faces)
        first_gap = _len(_sub(centers[1], centers[0]))
        last_gap = _len(_sub(centers[-1], centers[-2]))
        result = list(wires)
        if end.kind != "none":
            shift = min(_MAX_TANGENT_FRACTION, 0.15 * end.length) * last_gap
            result.insert(count - 1, _tangent_section(wires[-1], end, centers[-2], shift, True))
        if start.kind != "none":
            shift = min(_MAX_TANGENT_FRACTION, 0.15 * start.length) * first_gap
            result.insert(1, _tangent_section(wires[0], start, centers[1], shift, False))
        try:
            solid = cadquery.Solid.makeLoft(result, False)
        except Exception as exc:  # noqa: BLE001
            raise KernelError(f"疊層拉伸失敗：{exc or type(exc).__name__}") from None
        return _check_solid(solid, "疊層拉伸", hint)

    outlines = [_outline(face.outerWire()) for face in faces]
    outlines = _unify([outlines[0]] + [_match(outlines[0], o) for o in outlines[1:]])
    kinds = outlines[0].kinds
    flats = [_flat(o.points) for o in outlines]
    links = [_link_guide(g, flats, i + 1) for i, g in enumerate(guides)]

    sections: list[list[Vec3]] = [flats[0]]
    for segment in range(count - 1):
        a, b = flats[segment], flats[segment + 1]
        distance = _len(_sub(centers[segment + 1], centers[segment]))
        ts = [(j + 1) / (_INTERIOR_SECTIONS + 1) for j in range(_INTERIOR_SECTIONS)]
        extras: list[tuple[float, list[Vec3]]] = []
        if segment == 0 and start.kind != "none":
            t_e = min(_MAX_TANGENT_FRACTION, 0.15 * start.length)
            directions = _end_directions(start, outlines[0].points, flats[0], centers[1], False)
            assert directions is not None
            extras.append((t_e, [_add(p, _mul(d, t_e * distance)) for p, d in zip(flats[0], _flat(directions))]))
            ts = [t for t in ts if t > 1.6 * t_e]
        if segment == count - 2 and end.kind != "none":
            t_e = min(_MAX_TANGENT_FRACTION, 0.15 * end.length)
            directions = _end_directions(end, outlines[-1].points, flats[-1], centers[-2], True)
            assert directions is not None
            extras.append((1.0 - t_e, [_sub(p, _mul(d, t_e * distance)) for p, d in zip(flats[-1], _flat(directions))]))
            ts = [t for t in ts if t < 1.0 - 1.6 * t_e]
        entries = [(t, [_lerp(p, q, t) for p, q in zip(a, b)]) for t in ts] + extras
        entries.sort(key=lambda item: item[0])
        for t, flat in entries:
            sections.append(_pull_onto_guides(flat, links, segment, t))
        sections.append(b)

    wires = [_wire_from(kinds, _unflat(flat, outlines[0].points)) for flat in sections]
    try:
        solid = cadquery.Solid.makeLoft(wires, False)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"疊層拉伸失敗：{exc or type(exc).__name__}") from None
    return _check_solid(solid, "疊層拉伸", hint)
