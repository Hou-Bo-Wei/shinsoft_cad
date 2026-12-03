"""Weldment geometry (熔接件): structural members along segments, corner treatment, trim/extend, end caps, gussets.

A *member* is a profile (see :mod:`shincad.kernel.weld_profiles`) swept along one segment. Members that meet at a
joint get a corner treatment: ``miter`` (both are cut by the bisector plane), ``butt1`` / ``butt2`` (the first / the
second member runs through to the outer edge of the corner, the other one is trimmed against it) and ``none``.
``gap`` leaves that much clearance between the cut faces. A member whose end touches the inside of another member
(a T joint) is always butted against it.

Pure geometry on ``cadquery`` shapes; failures raise :class:`KernelError` with a zh-TW message.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cadquery
from OCP.BRepOffset import BRepOffset_Skin
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
from OCP.GeomAbs import GeomAbs_Intersection

from shincad.kernel import weld_profiles as wp
from shincad.kernel.booleans import cut as bool_cut
from shincad.kernel.booleans import fuse as bool_fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.solid_ops import halfspace

__all__ = [
    "BuiltMember",
    "CORNERS",
    "MemberInput",
    "build_members",
    "end_cap",
    "gusset_plate",
    "member_metrics",
    "trim_member",
]

Vec3 = tuple[float, float, float]
CORNERS = ("miter", "butt1", "butt2", "none")
_TOL = 1e-4  # mm: points closer than this are the same joint
_MIN_LENGTH = 1e-3


# ---------------------------------------------------------------------------
# small vector helpers
# ---------------------------------------------------------------------------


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


def _norm(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a: Vec3) -> Vec3:
    n = _norm(a)
    if n < 1e-12:
        raise KernelError("方向向量不可為零")
    return (a[0] / n, a[1] / n, a[2] / n)


def _vec(v: cadquery.Vector) -> Vec3:
    return (v.x, v.y, v.z)


def _angle_deg(a: Vec3, b: Vec3) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(_unit(a), _unit(b))))))


# ---------------------------------------------------------------------------
# data classes
# ---------------------------------------------------------------------------


@dataclass
class MemberInput:
    """One member to build: the segment it follows and how its profile sits on it."""

    start: Vec3
    end: Vec3
    profile: wp.ProfileSpec
    rotation: float = 0.0
    mirror: bool = False
    pierce: str = "center"
    corner: str = "miter"
    gap: float = 0.0
    #: for an arc or a spline: the edge to sweep along (``start`` / ``end`` are its end points)
    edge: cadquery.Edge | None = None
    group: int = 0
    source: str = ""


@dataclass
class BuiltMember:
    solid: cadquery.Shape
    #: JSON-compatible record: see :func:`member_info`
    info: dict = field(default_factory=dict)


@dataclass
class _End:
    point: Vec3
    out: Vec3  # unit direction leaving the member through this end
    cut: str = "free"  # free | through | miter | butt | trim
    cut_angle: float = 0.0


# ---------------------------------------------------------------------------
# member construction
# ---------------------------------------------------------------------------


def _tangents(m: MemberInput) -> tuple[Vec3, Vec3]:
    """Unit travel directions at the start and at the end of the member."""
    if m.edge is None:
        d = _unit(_sub(m.end, m.start))
        return d, d
    return _unit(_vec(m.edge.tangentAt(0.0))), _unit(_vec(m.edge.tangentAt(1.0)))


def _face_extent(face: cadquery.Face, origin: Vec3, direction: Vec3) -> float:
    """Largest distance of the face outline from ``origin`` along ``direction`` (at least 0)."""
    best = 0.0
    for edge in face.outerWire().Edges():
        for i in range(17):
            p = _vec(edge.positionAt(i / 16.0))
            best = max(best, _dot(_sub(p, origin), direction))
    return best


def _prism(face: cadquery.Face, direction: Vec3, length: float) -> cadquery.Shape:
    return cadquery.Solid.extrudeLinear(face, cadquery.Vector(*_mul(direction, length)))


def _profile_face_at(m: MemberInput, origin: Vec3, direction: Vec3, x_hint: Vec3 | None) -> cadquery.Face:
    return wp.profile_face(
        m.profile, origin, direction, rotation=m.rotation, mirror=m.mirror, pierce=m.pierce, x_hint=x_hint
    )


def _offset(solid: cadquery.Shape, distance: float) -> cadquery.Shape:
    maker = BRepOffsetAPI_MakeOffsetShape()
    maker.PerformByJoin(solid.wrapped, distance, 1e-4, BRepOffset_Skin, False, False, GeomAbs_Intersection)
    if not maker.IsDone():
        raise KernelError("間隙偏移失敗")
    return cadquery.Shape.cast(maker.Shape())


def _keep_side(solid: cadquery.Shape, origin: Vec3, keep_dir: Vec3, what: str) -> cadquery.Shape:
    result = solid.intersect(halfspace(origin, keep_dir))
    if not result.Solids():
        raise KernelError(f"{what}切到最後沒有剩下實體（構件太短或間隙太大）")
    solids = result.Solids()
    return solids[0] if len(solids) == 1 else result


def _joints(members: list[MemberInput], ends: list[tuple[_End, _End]]) -> list[list[tuple[int, int]]]:
    """Groups of member ends (member index, 0 = start / 1 = end) that meet at the same point."""
    found: list[list[tuple[int, int]]] = []
    for i, pair in enumerate(ends):
        for k, end in enumerate(pair):
            for joint in found:
                j, kk = joint[0]
                if math.dist(ends[j][kk].point, end.point) <= _TOL:
                    joint.append((i, k))
                    break
            else:
                found.append([(i, k)])
    return [j for j in found if len({i for i, _ in j}) >= 2]


def _on_interior(point: Vec3, m: MemberInput) -> bool:
    """True when ``point`` lies on the straight member's centreline strictly between its ends."""
    if m.edge is not None:
        return False
    d = _sub(m.end, m.start)
    length = _norm(d)
    if length < _MIN_LENGTH:
        return False
    u = _mul(d, 1.0 / length)
    t = _dot(_sub(point, m.start), u)
    if not (_TOL < t < length - _TOL):
        return False
    foot = _add(m.start, _mul(u, t))
    return math.dist(foot, point) <= _TOL


def build_members(members: list[MemberInput]) -> list[BuiltMember]:
    """Build every member and apply the corner treatments between them."""
    if not members:
        raise KernelError("沒有任何要建立的構件")
    for index, m in enumerate(members):
        if math.dist(m.start, m.end) < _MIN_LENGTH:
            raise KernelError(f"第 {index + 1} 個線段太短，無法放置構件")
        if m.corner not in CORNERS:
            raise KernelError(f"不認得的角落處理 {m.corner!r}（可用：{'、'.join(CORNERS)}）")
        if m.gap < 0 or not math.isfinite(m.gap):
            raise KernelError("間隙不能是負數")
    tangents = [_tangents(m) for m in members]
    ends = [
        (_End(m.start, _mul(t[0], -1.0)), _End(m.end, t[1])) for m, t in zip(members, tangents)
    ]
    extension = [[0.0, 0.0] for _ in members]
    miters: list[list[tuple[Vec3, Vec3]]] = [[] for _ in members]  # (plane origin, keep direction)
    butts: list[tuple[int, int, int]] = []  # (member trimmed, its end, the member that runs through)
    faces: dict[tuple[int, int], cadquery.Face] = {}

    def face_at(i: int, k: int) -> cadquery.Face:
        key = (i, k)
        if key not in faces:
            m = members[i]
            origin = ends[i][k].point
            direction = tangents[i][k]
            faces[key] = _profile_face_at(m, origin, direction, None)
        return faces[key]

    for joint in _joints(members, ends):
        joint = sorted(joint)
        point = ends[joint[0][0]][joint[0][1]].point
        owner = members[joint[0][0]]
        treatment = owner.corner
        if treatment == "none":
            continue
        gap = max(m.gap for m in (members[i] for i, _ in joint))
        if len(joint) == 2 and treatment == "miter":
            (i, ki), (j, kj) = joint
            into_i, into_j = _mul(ends[i][ki].out, -1.0), _mul(ends[j][kj].out, -1.0)
            diff = _sub(into_i, into_j)
            if _norm(diff) < 1e-6:
                raise KernelError(f"構件 {i + 1} 與 {j + 1} 在轉角處折返重疊，無法斜接")
            n = _unit(diff)
            miters[i].append((_add(point, _mul(n, gap / 2.0)), n))
            miters[j].append((_sub(point, _mul(n, gap / 2.0)), _mul(n, -1.0)))
            # the raw prisms must reach past the joint as far as the slanted cut needs (the long point of the miter)
            for (a, ka), keep in (((i, ki), n), ((j, kj), _mul(n, -1.0))):
                reach = _face_extent(face_at(a, ka), point, keep)
                slope = _dot(_mul(ends[a][ka].out, -1.0), keep)
                if slope > 1e-6:
                    extension[a][ka] = max(extension[a][ka], (reach - gap / 2.0) / slope + 1.0)
            c = _dot(into_i, into_j)
            angle = math.degrees(math.acos(max(0.0, min(1.0, math.sqrt(max(0.0, (1.0 - c) / 2.0))))))
            for (a, ka) in joint:
                ends[a][ka].cut, ends[a][ka].cut_angle = "miter", angle
            continue
        # butt: first = the lowest numbered member runs through (butt1), butt2 lets the other one run through
        order = [i for i, _ in joint]
        through_index = order[-1] if (treatment == "butt2" and len(joint) == 2) else order[0]
        through_end = next((i, k) for i, k in joint if i == through_index)
        for i, k in joint:
            if i == through_index:
                continue
            butts.append((i, k, through_index))
            ang = 90.0 - min(_angle_deg(tangents[i][k], tangents[through_index][0]), 180.0 - _angle_deg(tangents[i][k], tangents[through_index][0]))
            ends[i][k].cut, ends[i][k].cut_angle = "butt", max(0.0, ang)
            # the through member must reach the outer edge of the other member's profile
            ti, ki = through_end
            reach = _face_extent(face_at(i, k), ends[ti][ki].point, ends[ti][ki].out)
            extension[ti][ki] = max(extension[ti][ki], reach)
            if ends[ti][ki].cut == "free":
                ends[ti][ki].cut = "through"  # a square end that runs past the joint to the outer edge
    # T joints: an end resting against the inside of another straight member
    already = {(i, k) for i, k, _ in butts} | {
        (i, k) for i, pair in enumerate(ends) for k, e in enumerate(pair) if e.cut != "free"
    }
    for i, pair in enumerate(ends):
        if members[i].corner == "none":
            continue
        for k, end in enumerate(pair):
            if (i, k) in already:
                continue
            for j, other in enumerate(members):
                if j != i and _on_interior(end.point, other):
                    butts.append((i, k, j))
                    ang = _angle_deg(tangents[i][k], _sub(other.end, other.start))
                    end.cut, end.cut_angle = "butt", max(0.0, 90.0 - min(ang, 180.0 - ang))
                    break

    solids: list[cadquery.Shape] = []
    for i, m in enumerate(members):
        solids.append(_raw_member(m, tangents[i], extension[i], None))
    for i, m in enumerate(members):
        for origin, keep in miters[i]:
            solids[i] = _keep_side(solids[i], origin, keep, f"構件 {i + 1} 的斜接")
    raw = list(solids)
    for i, k, through in butts:
        gap = members[i].gap
        cutter = raw[through]
        try:
            if gap > 0:
                cutter = _offset(cutter, gap)
            trimmed = bool_cut(solids[i], cutter, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(f"構件 {i + 1} 對接到構件 {through + 1} 失敗：{exc}") from None
        pieces = trimmed.Solids()
        if not pieces:
            raise KernelError(f"構件 {i + 1} 對接後沒有剩下實體")
        solids[i] = pieces[0] if len(pieces) == 1 else _largest(pieces)
    built = []
    for i, m in enumerate(members):
        built.append(BuiltMember(solids[i], member_info(m, tangents[i], ends[i], solids[i], extension[i])))
    return built


def _largest(pieces: list) -> cadquery.Shape:
    return max(pieces, key=lambda s: s.Volume())


def _raw_member(m: MemberInput, tangents: tuple[Vec3, Vec3], extension: list[float], x_hint: Vec3 | None) -> cadquery.Shape:
    if m.edge is None:
        d = tangents[0]
        origin = _sub(m.start, _mul(d, extension[0]))
        length = math.dist(m.start, m.end) + extension[0] + extension[1]
        return _prism(_profile_face_at(m, origin, d, x_hint), d, length)
    from shincad.kernel import sweep as sweep_ops

    face = _profile_face_at(m, m.start, tangents[0], x_hint)
    path = cadquery.Wire.assembleEdges([m.edge])
    try:
        return sweep_ops.sweep_faces([face], path, "right", "follow_path")
    except KernelError as exc:
        raise KernelError(f"沿曲線建立構件失敗：{exc}") from None


def member_info(
    m: MemberInput, tangents: tuple[Vec3, Vec3], ends: tuple[_End, _End], solid: cadquery.Shape, extension: list[float]
) -> dict:
    """JSON-compatible record of a built member (the cut list and the later weldment features read it)."""
    metrics = member_metrics(solid, m.start, m.end)
    center = solid.Center()
    return {
        "kind": "member",
        "profile": {"type": m.profile.type_id, "size": m.profile.size},
        "rotation": m.rotation,
        "mirror": m.mirror,
        "pierce": m.pierce,
        "description": wp.describe(m.profile),
        "start": list(m.start),
        "end": list(m.end),
        "curved": m.edge is not None,
        "group": m.group,
        "source": m.source,
        "length": metrics["length"],
        "angle1": ends[0].cut_angle if ends[0].cut in ("miter", "butt") else 0.0,
        "angle2": ends[1].cut_angle if ends[1].cut in ("miter", "butt") else 0.0,
        "end1": ends[0].cut,
        "end2": ends[1].cut,
        "ext1": extension[0] if ends[0].cut == "through" else 0.0,
        "ext2": extension[1] if ends[1].cut == "through" else 0.0,
        "center": [center.x, center.y, center.z],
        "volume": float(solid.Volume()),
    }


def member_metrics(solid: cadquery.Shape, start: Vec3, end: Vec3) -> dict:
    """Tip-to-tip length of the solid along the member axis (the cut list's 長度)."""
    axis = _unit(_sub(end, start))
    ts = [_dot(_sub(_vec(v.Center()), start), axis) for v in solid.Vertices()]
    return {"length": (max(ts) - min(ts)) if ts else 0.0}


# ---------------------------------------------------------------------------
# trim / extend
# ---------------------------------------------------------------------------


def _line_plane(point: Vec3, direction: Vec3, origin: Vec3, normal: Vec3) -> float | None:
    """Distance along ``direction`` from ``point`` to the plane, or ``None`` when parallel."""
    denom = _dot(direction, normal)
    if abs(denom) < 1e-9:
        return None
    return _dot(_sub(origin, point), normal) / denom


def trim_member(
    solid: cadquery.Shape,
    info: dict,
    *,
    end: str,
    plane: tuple[Vec3, Vec3] | None = None,
    body: cadquery.Shape | None = None,
) -> tuple[cadquery.Shape, dict]:
    """Trim or extend one end of a member against a plane (origin, normal) or a body.

    ``end`` is ``"start"``, ``"end"`` or ``"auto"`` (the end nearest to the bound). The member's end is cut flush with
    the plane / the surface of the body; when it falls short it is first extended along its axis. Returns the new
    solid and the updated record.
    """
    if info.get("curved"):
        raise KernelError("彎曲的構件不能修剪／延伸")
    p0, p1 = tuple(info["start"]), tuple(info["end"])
    axis = _unit(_sub(p1, p0))  # type: ignore[arg-type]
    spec = wp.get_profile(info["profile"]["type"], info["profile"]["size"])
    width, height = wp.profile_size(spec)
    margin = 2.0 * math.hypot(width, height) + 1.0

    def distance_to(point: Vec3) -> float:
        if plane is not None:
            return abs(_dot(_sub(point, plane[0]), _unit(plane[1])))
        assert body is not None
        return float(cadquery.Vertex.makeVertex(*point).distance(body))

    if end == "auto":
        end = "start" if distance_to(p0) <= distance_to(p1) else "end"  # type: ignore[arg-type]
    if end not in ("start", "end"):
        raise KernelError(f"不認得的端點 {end!r}（start、end 或 auto）")
    near = p0 if end == "start" else p1  # type: ignore[assignment]
    out = _mul(axis, -1.0 if end == "start" else 1.0)
    far = p1 if end == "start" else p0
    face = wp.profile_face(
        spec, near, axis, rotation=float(info.get("rotation", 0.0)), mirror=bool(info.get("mirror", False)),
        pierce=str(info.get("pierce", "center")),
    )
    if plane is not None:
        origin, normal = plane[0], _unit(plane[1])
        t = _line_plane(near, out, origin, normal)  # type: ignore[arg-type]
        if t is None:
            raise KernelError("構件的軸線與修剪平面平行，無法修剪／延伸")
        new_end = _add(near, _mul(out, t))  # type: ignore[arg-type]
        reach = max(t, 0.0) + margin
        extended = _fuse_extension(solid, face, out, reach)
        side = _dot(_sub(far, new_end), normal)  # type: ignore[arg-type]
        keep = normal if side >= 0 else _mul(normal, -1.0)
        result = _keep_side(extended, new_end, keep, "修剪")
        angle = _angle_deg(out, normal)
        angle = min(angle, 180.0 - angle)
    else:
        assert body is not None
        entry = _entry_distance(near, out, body, margin * 20)  # type: ignore[arg-type]
        if entry is None:
            raise KernelError("構件的軸線沒有碰到要修剪到的實體")
        new_end = _add(near, _mul(out, entry))  # type: ignore[arg-type]
        reach = max(entry, 0.0) + margin
        extended = _fuse_extension(solid, face, out, reach)
        try:
            cutres = bool_cut(extended, body, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(f"修剪到實體失敗：{exc}") from None
        pieces = cutres.Solids()
        if not pieces:
            raise KernelError("修剪後沒有剩下實體")
        result = pieces[0] if len(pieces) == 1 else _largest(pieces)
        angle = 0.0
    new = dict(info)
    if end == "start":
        new["start"], new["end1"], new["angle1"], new["ext1"] = list(new_end), "trim", angle, 0.0
    else:
        new["end"], new["end2"], new["angle2"], new["ext2"] = list(new_end), "trim", angle, 0.0
    metrics = member_metrics(result, tuple(new["start"]), tuple(new["end"]))  # type: ignore[arg-type]
    new["length"] = metrics["length"]
    center = result.Center()
    new["center"], new["volume"] = [center.x, center.y, center.z], float(result.Volume())
    return result, new


def _fuse_extension(solid: cadquery.Shape, face: cadquery.Face, out: Vec3, reach: float) -> cadquery.Shape:
    """``solid`` plus a prism of its profile starting at the end and running ``reach`` further out."""
    lead = _mul(out, -1e-3)  # overlap a little so the fuse is one solid
    start_face = face.moved(cadquery.Location(cadquery.Vector(*lead)))
    prism = _prism(start_face, out, reach + 1e-3)
    try:
        fused = bool_fuse(solid, prism, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"延伸構件失敗：{exc}") from None
    return fused


def _entry_distance(point: Vec3, direction: Vec3, body: cadquery.Shape, reach: float) -> float | None:
    """Distance along the ray from ``point`` where it first enters ``body`` (negative inside), ``None`` if it misses."""
    ray = cadquery.Edge.makeLine(
        cadquery.Vector(*_sub(point, _mul(direction, reach))), cadquery.Vector(*_add(point, _mul(direction, reach)))
    )
    try:
        common = ray.intersect(body)
    except Exception:  # noqa: BLE001
        return None
    ts = []
    for v in common.Vertices():
        ts.append(_dot(_sub(_vec(v.Center()), point), direction))
    if not ts:
        return None
    inside_now = any(t < 0 for t in ts) and any(t > 0 for t in ts)
    if inside_now:
        return 0.0
    ahead = [t for t in ts if t >= 0]
    return min(ahead) if ahead else None


# ---------------------------------------------------------------------------
# end caps and gussets
# ---------------------------------------------------------------------------


def end_cap(info: dict, which: str, thickness: float, *, inward: bool = False, inset: float = 0.0) -> cadquery.Shape:
    """A plate closing the end ``which`` (``start`` or ``end``) of a member: the outer outline, ``thickness`` thick.

    ``inward`` puts the plate inside the end (it fills ``thickness`` of the tube); ``inset`` pulls it back from the
    end face by that distance.
    """
    if thickness <= 0:
        raise KernelError("頂蓋厚度必須大於 0")
    spec = wp.get_profile(info["profile"]["type"], info["profile"]["size"])
    p0, p1 = tuple(info["start"]), tuple(info["end"])
    axis = _unit(_sub(p1, p0))  # type: ignore[arg-type]
    point = p0 if which == "start" else p1
    out = _mul(axis, -1.0 if which == "start" else 1.0)
    point = _add(point, _mul(out, float(info.get("ext1" if which == "start" else "ext2", 0.0))))  # type: ignore[arg-type]
    face = _outer_face(spec, point, axis, info)
    shift = _mul(out, -(inset + (thickness if inward else 0.0)))
    face = face.moved(cadquery.Location(cadquery.Vector(*shift)))
    return _prism(face, out, thickness)


def _outer_face(spec: wp.ProfileSpec, origin: Vec3, direction: Vec3, info: dict) -> cadquery.Face:
    """The profile's outer loop as a filled face (the holes of a tube are left out)."""
    face = wp.profile_face(
        spec, origin, direction, rotation=float(info.get("rotation", 0.0)), mirror=bool(info.get("mirror", False)),
        pierce=str(info.get("pierce", "center")),
    )
    return cadquery.Face.makeFromWires(face.outerWire())


def gusset_plate(
    edge: tuple[Vec3, Vec3],
    normal1: Vec3,
    normal2: Vec3,
    *,
    leg1: float,
    leg2: float,
    thickness: float,
    position: float = 0.5,
    shape: str = "triangle",
    clip: float = 0.0,
) -> cadquery.Shape:
    """A gusset plate in the corner where two faces meet along ``edge``.

    ``normal1`` / ``normal2`` are the outward normals of the two faces. The plate lies in the plane perpendicular to
    the edge at ``position`` (0..1 along it); ``leg1`` runs along face 1 and ``leg2`` along face 2. ``shape`` is
    ``triangle`` or ``clipped`` (the corner at the edge cut off by ``clip``). The plate is ``thickness`` thick, centred on that
    plane.
    """
    if min(leg1, leg2, thickness) <= 0:
        raise KernelError("角板的邊長與厚度必須大於 0")
    a, b = edge
    direction = _unit(_sub(b, a))
    n1, n2 = _unit(normal1), _unit(normal2)
    if abs(_dot(n1, n2)) > 0.999:
        raise KernelError("兩個面互相平行，角板沒有可放的角落")
    base = _add(a, _mul(_sub(b, a), max(0.0, min(1.0, position))))
    # leg directions: in each face, perpendicular to the edge, pointing away from the other face's material
    def leg_dir(face_normal: Vec3, other_normal: Vec3) -> Vec3:
        d = _cross(direction, face_normal)
        d = _unit(d)
        return d if _dot(d, other_normal) >= 0 else _mul(d, -1.0)

    d1 = leg_dir(n1, n2)  # along face 1 (away from the edge)... must point into the open side of face 2
    d2 = leg_dir(n2, n1)
    pts = [base, _add(base, _mul(d1, leg1)), _add(base, _mul(d2, leg2))]
    if shape == "clipped" and clip > 0:  # the corner at the edge is cut off so the weld seam stays clear
        c = min(clip, 0.9 * min(leg1, leg2))
        pts = [_add(base, _mul(d1, c)), pts[1], pts[2], _add(base, _mul(d2, c))]
    wire = cadquery.Wire.makePolygon([cadquery.Vector(*p) for p in pts], close=True)
    face = cadquery.Face.makeFromWires(wire)
    moved = face.moved(cadquery.Location(cadquery.Vector(*_mul(direction, -thickness / 2.0))))
    return _prism(moved, direction, thickness)
