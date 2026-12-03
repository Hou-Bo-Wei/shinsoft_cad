"""Sheet-metal geometry (鈑金): bent profiles, edge flanges, sketched bends and the flat pattern.

A sheet-metal body is an ordinary solid made of planar faces joined by cylindrical bends. The builders
here make such solids; :func:`flat_pattern` takes any of them apart again from its B-rep: the
tangent-continuous chain of faces on one side of the sheet is unrolled bend by bend, every bend being
replaced by a strip of the bend allowance ``BA = pi * (R + K * T) * angle / 180``.

Conventions: ``R`` is always the inner bend radius, ``T`` the sheet thickness and ``K`` the K-factor.
The virtual sharp of a bend is where the extended faces on one side meet; with the bend angle
``a`` the tangent points lie ``r * tan(a / 2)`` away from it (``r`` = radius of that side).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Trsf

from shincad.kernel.booleans import common, cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import get_face, list_edges, list_faces

__all__ = [
    "FLANGE_POSITIONS",
    "LENGTH_FROM",
    "SKETCH_BEND_POSITIONS",
    "FlatBend",
    "FlatMark",
    "FlatPattern",
    "bend_allowance",
    "bent_profile",
    "bent_section_face",
    "edge_flange",
    "flat_pattern",
    "sketched_bend",
    "tangent_length",
]

#: Where the flange sits relative to the picked edge: 材料在內, 材料在外, 彎折在外.
FLANGE_POSITIONS = ("material_inside", "material_outside", "bend_outside")
#: Where the flange length is measured from: 外部虛擬交點, 內部虛擬交點, 彎折相切處.
LENGTH_FROM = ("outer_virtual", "inner_virtual", "tangent")
#: Positions of a sketched bend: the three above plus the bend centre line.
SKETCH_BEND_POSITIONS = ("bend_centerline", *FLANGE_POSITIONS)

_EPS = 1e-9
_LEN_TOL = 1e-6
_MAX_ANGLE = 179.0
_FLAT_TOL = 1e-4


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def bend_allowance(radius: float, thickness: float, k_factor: float, angle_deg: float) -> float:
    """Length of the neutral line of a bend: ``pi * (R + K*T) * angle / 180``."""
    return math.pi * (radius + k_factor * thickness) * angle_deg / 180.0


def tangent_length(radius: float, angle_deg: float) -> float:
    """Distance between the tangent point of an arc of ``radius`` and the virtual sharp."""
    return radius * math.tan(math.radians(angle_deg) / 2.0)


def _vec(value) -> np.ndarray:  # type: ignore[no-untyped-def]
    if isinstance(value, cq.Vector):
        return np.array([value.x, value.y, value.z], dtype=float)
    return np.array([float(value[0]), float(value[1]), float(value[2])], dtype=float)


def _cq(value: np.ndarray) -> cq.Vector:
    return cq.Vector(float(value[0]), float(value[1]), float(value[2]))


def _unit(value: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(value))
    if length < _EPS:
        raise KernelError("方向向量長度為零")
    return value / length


def _check_sheet(thickness: float, bend_radius: float) -> None:
    if not (math.isfinite(thickness) and thickness > 0):
        raise KernelError(f"板厚必須是有限的正數，目前為 {thickness!r}")
    if not (math.isfinite(bend_radius) and bend_radius >= 0):
        raise KernelError(f"彎折半徑必須是有限且不小於 0 的數，目前為 {bend_radius!r}")


def _check_angle(angle: float) -> None:
    if not (math.isfinite(angle) and 0.0 < angle <= _MAX_ANGLE):
        raise KernelError(f"彎折角度必須大於 0 且不超過 {_MAX_ANGLE:g}°，目前為 {angle!r}")


def _extrude(face: cq.Face, vector: np.ndarray) -> cq.Solid:
    try:
        solid = cq.Solid.extrudeLinear(face.outerWire(), face.innerWires(), _cq(vector))
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"鈑金拉伸失敗：{exc}") from exc
    if not solid.isValid():
        raise KernelError("鈑金拉伸結果無效")
    return solid


def _polygon_face(points: list[np.ndarray]) -> cq.Face:
    vectors = [_cq(p) for p in points]
    wire = cq.Wire.makePolygon([*vectors, vectors[0]])
    return cq.Face.makeFromWires(wire)


def _box(
    origin: np.ndarray, bx: np.ndarray, by: np.ndarray, bz: np.ndarray,
    x0: float, x1: float, y0: float, y1: float, z0: float, z1: float,
) -> cq.Solid:
    """Box ``[x0,x1] x [y0,y1] x [z0,z1]`` in the frame ``origin + x*bx + y*by + z*bz``."""
    corners = [origin + bx * x + by * y + bz * z0 for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return _extrude(_polygon_face(corners), bz * (z1 - z0))


def _transform(shape: cq.Shape, matrix: np.ndarray) -> cq.Shape:
    trsf = gp_Trsf()
    trsf.SetValues(*[float(v) for v in matrix[:3].flatten()])
    return cq.Shape.cast(BRepBuilderAPI_Transform(shape.wrapped, trsf, True).Shape())


def _rotation_matrix(point: np.ndarray, axis: np.ndarray, angle: float) -> np.ndarray:
    """4x4 rotation by ``angle`` (radians, right-handed) about the line through ``point`` along ``axis``."""
    a = _unit(axis)
    k = np.array([[0.0, -a[2], a[1]], [a[2], 0.0, -a[0]], [-a[1], a[0], 0.0]])
    rot = np.eye(3) + math.sin(angle) * k + (1.0 - math.cos(angle)) * (k @ k)
    matrix = np.eye(4)
    matrix[:3, :3] = rot
    matrix[:3, 3] = point - rot @ point
    return matrix


def _translation_matrix(offset: np.ndarray) -> np.ndarray:
    matrix = np.eye(4)
    matrix[:3, 3] = offset
    return matrix


def _arc(p: np.ndarray, mid: np.ndarray, q: np.ndarray) -> cq.Edge:
    return cq.Edge.makeThreePointArc(_cq(p), _cq(mid), _cq(q))


def _line(p: np.ndarray, q: np.ndarray) -> cq.Edge:
    return cq.Edge.makeLine(_cq(p), _cq(q))


def _solid_result(shape: cq.Shape, what: str) -> cq.Shape:
    if shape is None or not shape.Solids():
        raise KernelError(f"{what}沒有產生實體")
    return shape


# ---------------------------------------------------------------------------
# bent profile (open sketch profile -> bent sheet)
# ---------------------------------------------------------------------------


@dataclass
class _Corner:
    index: int
    sign: float  # +1 left turn, -1 right turn (seen along the plane normal)
    angle: float  # turning angle, radians
    r_a: float  # radius on the sketch side
    r_b: float  # radius on the far side
    tangent: float  # tangent length on the sketch side


def _clean_chain(points: list[np.ndarray]) -> list[np.ndarray]:
    chain: list[np.ndarray] = []
    for p in points:
        if not chain or np.linalg.norm(p - chain[-1]) > _LEN_TOL:
            chain.append(p)
    if len(chain) < 2:
        raise KernelError("開放輪廓至少需要兩個不同的點")
    return chain


def bent_profile(
    points: list[tuple[float, float, float]],
    normal: tuple[float, float, float],
    *,
    thickness: float,
    bend_radius: float,
    width: float,
    side: int = 1,
    symmetric: bool = False,
    reverse: bool = False,
) -> cq.Shape:
    """A sheet bent along the polyline ``points`` (all in one plane with unit ``normal``).

    The polyline is the face of the sheet on the sketch side; the material grows by ``thickness`` to
    its left (``side=1``) or right (``side=-1``) looking along the plane normal. Every interior vertex
    becomes a bend whose *inner* radius is ``bend_radius``. The profile is extruded ``width`` along
    the normal (both ways when ``symmetric``, backwards when ``reverse``).
    """
    _check_sheet(thickness, bend_radius)
    if not (math.isfinite(width) and width > 0):
        raise KernelError(f"鈑金寬度（拉伸深度）必須是有限的正數，目前為 {width!r}")
    nrm = _unit(_vec(normal))
    face = bent_section_face(points, normal, thickness=thickness, bend_radius=bend_radius, side=side)
    direction = -nrm if reverse else nrm
    solid = _extrude(face, direction * width)
    if symmetric:
        solid = solid.translate(_cq(-direction * width / 2.0))
    return solid


def bent_section_face(
    points: list[tuple[float, float, float]],
    normal: tuple[float, float, float],
    *,
    thickness: float,
    bend_radius: float,
    side: int = 1,
) -> cq.Face:
    """The planar cross-section of a sheet bent along the polyline ``points`` (see :func:`bent_profile`)."""
    _check_sheet(thickness, bend_radius)
    nrm = _unit(_vec(normal))
    chain = _clean_chain([_vec(p) for p in points])
    # drop collinear interior vertices (nothing to bend there)
    kept = [chain[0]]
    for i in range(1, len(chain) - 1):
        d_in = _unit(chain[i] - kept[-1])
        d_out = _unit(chain[i + 1] - chain[i])
        if float(np.linalg.norm(np.cross(d_in, d_out))) > 1e-9 or float(d_in @ d_out) < 0:
            kept.append(chain[i])
    kept.append(chain[-1])
    chain = kept
    dirs = [_unit(chain[i + 1] - chain[i]) for i in range(len(chain) - 1)]
    lengths = [float(np.linalg.norm(chain[i + 1] - chain[i])) for i in range(len(chain) - 1)]
    left = [np.cross(nrm, d) for d in dirs]
    s = 1.0 if side >= 0 else -1.0

    corners: list[_Corner] = []
    for i in range(1, len(chain) - 1):
        cross = float(nrm @ np.cross(dirs[i - 1], dirs[i]))
        cosine = max(-1.0, min(1.0, float(dirs[i - 1] @ dirs[i])))
        angle = math.acos(cosine)
        if angle > math.pi - 1e-3:
            raise KernelError(f"第 {i} 個頂點折回成幾乎 180°，無法建立彎折")
        sign = 1.0 if cross > 0 else -1.0
        far_is_inner = sign == s
        r_a = bend_radius + thickness if far_is_inner else bend_radius
        r_b = bend_radius if far_is_inner else bend_radius + thickness
        corners.append(_Corner(i, sign, angle, r_a, r_b, r_a * math.tan(angle / 2.0)))
    tan_at = {c.index: c.tangent for c in corners}
    for k, length in enumerate(lengths):
        need = tan_at.get(k, 0.0) + tan_at.get(k + 1, 0.0)
        if length < need - _LEN_TOL:
            raise KernelError(
                f"輪廓第 {k + 1} 段線長 {length:.4g} mm 放不下兩端的彎折（至少需要 {need:.4g} mm，"
                "請加長線段或減小彎折半徑／板厚）"
            )

    a_parts: list[tuple] = []  # sketch-side path: ("line", p, q) / ("arc", p, mid, q)
    b_parts: list[tuple] = []
    for k, d in enumerate(dirs):
        start = chain[k] + d * tan_at.get(k, 0.0)
        end = chain[k + 1] - d * tan_at.get(k + 1, 0.0)
        if np.linalg.norm(end - start) > _LEN_TOL:
            a_parts.append(("line", start, end))
            off = left[k] * (s * thickness)
            b_parts.append(("line", start + off, end + off))
        corner = next((c for c in corners if c.index == k + 1), None)
        if corner is None:
            continue
        nxt = dirs[k + 1]
        arc_start = end
        arc_end = chain[k + 1] + nxt * corner.tangent
        centre = arc_start + left[k] * (corner.sign * corner.r_a)
        radial = _unit(chain[k + 1] - centre)
        a_parts.append(("arc", arc_start, centre + radial * corner.r_a, arc_end))
        off0 = left[k] * (s * thickness)
        off1 = left[k + 1] * (s * thickness)
        b_parts.append(("arc", arc_start + off0, centre + radial * corner.r_b, arc_end + off1))

    edges: list[cq.Edge] = []
    for part in a_parts:
        edges.append(_line(part[1], part[2]) if part[0] == "line" else _arc(part[1], part[2], part[3]))
    a_end = a_parts[-1][-1]
    b_end = b_parts[-1][-1]
    edges.append(_line(a_end, b_end))
    for part in reversed(b_parts):
        edges.append(_line(part[2], part[1]) if part[0] == "line" else _arc(part[3], part[2], part[1]))
    b_start = b_parts[0][1]
    a_start = a_parts[0][1]
    edges.append(_line(b_start, a_start))
    try:
        wire = cq.Wire.assembleEdges(edges)
        face = cq.Face.makeFromWires(wire)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"無法由輪廓建立鈑金截面：{exc}") from exc
    return face


# ---------------------------------------------------------------------------
# edge flange
# ---------------------------------------------------------------------------


def _end_and_surface(shape: cq.Shape, faces: list[cq.Face], mid: np.ndarray, thickness: float):  # type: ignore[no-untyped-def]
    """Which of the two faces at an edge is the sheet's end face and which its flat surface.

    Probes the material around the edge midpoint ``mid``: seen from the surface face, the sheet is
    exactly ``thickness`` thick going inward and continues away from the end face.
    """
    found = []
    for surface, end in ((faces[0], faces[1]), (faces[1], faces[0])):
        n_s, n_e = surface.normalAt(), end.normalAt()
        ns, ne = _vec((n_s.x, n_s.y, n_s.z)), _vec((n_e.x, n_e.y, n_e.z))
        inside = mid - ne * (thickness * 0.25) - ns * (thickness * 0.9)
        beyond = mid - ne * (thickness * 0.25) - ns * (thickness * 1.1)
        if shape.isInside(_cq(inside)) and not shape.isInside(_cq(beyond)):
            found.append((end, surface))
    return found[0] if len(found) == 1 else None


def _section(
    x_t: float, thickness: float, bend_radius: float, angle_deg: float, straight: float
) -> list[tuple]:
    """2D profile of a bend plus the flange, in (x along the sheet, z toward the bend side) coordinates.

    The sheet face on the bend side (the inner one) lies at ``z = thickness``, the other at ``z = 0``;
    the bend starts at ``x = x_t``. Returns the closed path as ``("line", p, q)`` / ``("arc", p, m, q)``.
    """
    theta = math.radians(angle_deg)
    cx, cz = x_t, thickness + bend_radius
    r_out = bend_radius + thickness

    def point(radius: float, a: float) -> tuple[float, float]:
        return (cx + radius * math.sin(a), cz - radius * math.cos(a))

    f = (math.cos(theta), math.sin(theta))
    s_o, s_i = (x_t, 0.0), (x_t, thickness)
    e_o, e_i = point(r_out, theta), point(bend_radius, theta)
    tip_o = (e_o[0] + straight * f[0], e_o[1] + straight * f[1])
    tip_i = (e_i[0] + straight * f[0], e_i[1] + straight * f[1])
    path = [
        ("arc", s_o, point(r_out, theta / 2.0), e_o),
        ("line", e_o, tip_o),
        ("line", tip_o, tip_i),
        ("line", tip_i, e_i),
        ("arc", e_i, point(bend_radius, theta / 2.0), s_i),
        ("line", s_i, s_o),
    ]
    return path


def _section_face(path, origin: np.ndarray, d: np.ndarray, u: np.ndarray) -> cq.Face:  # type: ignore[no-untyped-def]
    def lift(p: tuple[float, float]) -> np.ndarray:
        return origin + d * p[0] + u * p[1]

    edges = []
    for part in path:
        if part[0] == "line":
            if np.linalg.norm(lift(part[1]) - lift(part[2])) > _LEN_TOL:
                edges.append(_line(lift(part[1]), lift(part[2])))
        else:
            edges.append(_arc(lift(part[1]), lift(part[2]), lift(part[3])))
    try:
        return cq.Face.makeFromWires(cq.Wire.assembleEdges(edges))
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"無法建立彎折截面：{exc}") from exc


def _start_offset(position: str, thickness: float, bend_radius: float, angle_deg: float) -> float:
    """``x`` of the tangent start of the bend relative to the reference line (<= 0)."""
    if position == "material_inside":
        return -tangent_length(bend_radius + thickness, angle_deg)
    if position == "material_outside":
        return -tangent_length(bend_radius, angle_deg)
    if position == "bend_outside":
        return 0.0
    raise KernelError(f"未知的凸緣位置 {position!r}（可用：{'、'.join(FLANGE_POSITIONS)}）")


def edge_flange(
    shape: cq.Shape,
    edge_index: int,
    *,
    thickness: float,
    bend_radius: float,
    angle: float = 90.0,
    length: float,
    length_from: str = "outer_virtual",
    position: str = "material_inside",
    flip: bool = False,
    relief: float = 0.0,
) -> cq.Shape:
    """Add a bent flange along the straight edge ``edge_index`` of the sheet ``shape``.

    The edge must be a long edge of the sheet's end face (the narrow face ``thickness`` wide). The
    flange bends toward the side of the surface the edge lies on (``flip`` reverses it). ``relief``
    widens the strip trimmed off the sheet by that much at both flange ends (a rectangular relief).
    """
    _check_sheet(thickness, bend_radius)
    _check_angle(angle)
    if not (math.isfinite(length) and length > 0):
        raise KernelError(f"凸緣長度必須是有限的正數，目前為 {length!r}")
    if length_from not in LENGTH_FROM:
        raise KernelError(f"未知的凸緣長度基準 {length_from!r}（可用：{'、'.join(LENGTH_FROM)}）")
    infos = list_edges(shape)
    if not 0 <= edge_index < len(infos):
        raise KernelError(f"邊編號 {edge_index} 超出範圍")
    info = infos[edge_index]
    if info.curve_type != "line":
        raise KernelError("邊線凸緣需要選取直線邊")
    if len(info.face_indices) != 2:
        raise KernelError("所選的邊必須剛好連接兩個面")
    p0, p1 = _vec(info.start), _vec(info.end)
    edge_len = float(np.linalg.norm(p1 - p0))
    e = _unit(p1 - p0)
    faces = [get_face(shape, i) for i in info.face_indices]
    if any(f.geomType() != "PLANE" for f in faces):
        raise KernelError("所選的邊必須位於鈑金端面與平面之間（不能是彎折處）")
    mid = _vec(info.center)
    pair = _end_and_surface(shape, faces, mid, thickness)
    if pair is None:
        raise KernelError(
            f"所選的邊不在鈑金端面上（端面應寬 {thickness:g} mm）：請選取鈑金端面的長邊"
        )
    end_face, surface = pair
    n_end = end_face.normalAt()
    n_surf = surface.normalAt()
    d = _unit(_vec((n_end.x, n_end.y, n_end.z)))
    n_s = _unit(_vec((n_surf.x, n_surf.y, n_surf.z)))
    if abs(float(d @ e)) > 1e-6 or abs(float(n_s @ e)) > 1e-6:
        raise KernelError("所選的邊與鈑金端面不垂直，無法建立凸緣")
    if abs(float(d @ n_s)) > 1e-3:
        raise KernelError("所選的邊兩側的面不互相垂直，不是鈑金的端面")
    u = -n_s if flip else n_s
    # the sheet's outer surface (the one away from the bend side) at the end of the sheet
    origin = p0 if float(u @ n_s) < 0 else p0 - u * thickness

    x_t = _start_offset(position, thickness, bend_radius, angle)
    if length_from == "outer_virtual":
        straight = length - tangent_length(bend_radius + thickness, angle)
    elif length_from == "inner_virtual":
        straight = length - tangent_length(bend_radius, angle)
    else:
        straight = length
    if straight <= _LEN_TOL:
        raise KernelError(
            f"凸緣長度 {length:g} mm 太短：扣掉彎折後直段不足（至少要大於 {length - straight:g} mm）"
        )

    result = shape
    if x_t < -_LEN_TOL:
        margin = thickness * 0.05
        strip = _box(origin, d, u, e, x_t, margin, 0.0, thickness, 0.0, edge_len)
        try:
            trimmed = cut(shape, strip, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(
                f"鈑金平面太短，放不下彎折（需要從端面往內縮 {-x_t:.4g} mm）：{exc}"
            ) from exc
        removed = _volume(shape) - _volume(trimmed)
        expected = (edge_len + 0.0) * thickness * (-x_t)
        if removed < expected * (1.0 - 1e-3):
            raise KernelError(
                f"鈑金平面太短，放不下彎折（需要從端面往內縮 {-x_t:.4g} mm）"
            )
        result = trimmed
        if relief > _LEN_TOL:
            result = _relieve(result, origin, d, u, e, edge_len, x_t, margin, thickness, relief)
    path = _section(x_t, thickness, bend_radius, angle, straight)
    section = _section_face(path, origin, d, u)
    flange = _extrude(section, e * edge_len)
    try:
        return fuse(result, flange, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"凸緣與鈑金合併失敗：{exc}") from exc


def _relieve(  # noqa: PLR0913
    shape: cq.Shape, origin: np.ndarray, d: np.ndarray, u: np.ndarray, e: np.ndarray,
    edge_len: float, x_t: float, margin: float, thickness: float, relief: float,
) -> cq.Shape:
    """Cut a rectangular relief notch of width ``relief`` next to each end of the trimmed strip.

    A notch is only cut where it lies entirely in flat sheet material; where it would run into a bend or
    another flange (a corner) the corner stays as it is.
    """
    for start, stop in ((-relief, 0.0), (edge_len, edge_len + relief)):
        notch = _box(origin + e * start, d, u, e, x_t, margin, 0.0, thickness, 0.0, stop - start)
        try:
            inside = common(shape, notch)
        except KernelError:
            continue
        if _volume(inside) < _volume(notch) * (1.0 - 1e-6):
            continue
        try:
            shape = cut(shape, notch, keep_small_solids=True)
        except KernelError:
            continue
    return shape


def _volume(shape: cq.Shape) -> float:
    return float(sum(s.Volume() for s in shape.Solids()))


# ---------------------------------------------------------------------------
# sketched bend
# ---------------------------------------------------------------------------


def sketched_bend(
    shape: cq.Shape,
    line_start: tuple[float, float, float],
    line_end: tuple[float, float, float],
    plane_normal: tuple[float, float, float],
    *,
    thickness: float,
    bend_radius: float,
    k_factor: float,
    angle: float,
    fixed_side: str = "left",
    position: str = "bend_centerline",
    flip: bool = False,
) -> cq.Shape:
    """Bend the flat part of ``shape`` along a sketch line lying on one of its faces.

    ``fixed_side`` (``left``/``right`` of the line seen along ``plane_normal``) stays where it is; the
    rest of the sheet beyond the bend zone swings up by ``angle`` (toward the side the sketch plane
    faces, or the other way with ``flip``). The bend zone is ``BA`` wide in the flat state and is
    replaced by a cylindrical sector, so the unfolded length of the part does not change.
    """
    _check_sheet(thickness, bend_radius)
    _check_angle(angle)
    if position not in SKETCH_BEND_POSITIONS:
        raise KernelError(f"未知的彎折位置 {position!r}（可用：{'、'.join(SKETCH_BEND_POSITIONS)}）")
    if fixed_side not in ("left", "right"):
        raise KernelError(f"fixed_side 必須是 left 或 right，目前為 {fixed_side!r}")
    p0, p1 = _vec(line_start), _vec(line_end)
    if float(np.linalg.norm(p1 - p0)) < _LEN_TOL:
        raise KernelError("折彎線長度為零")
    along = _unit(p1 - p0)
    nrm = _unit(_vec(plane_normal))
    in_plane_left = _unit(np.cross(nrm, along))
    d = -in_plane_left if fixed_side == "left" else in_plane_left  # toward the moving side
    mid = (p0 + p1) / 2.0
    probe_out = shape.isInside(_cq(mid + nrm * thickness * 0.5))
    probe_in = shape.isInside(_cq(mid - nrm * thickness * 0.5))
    if probe_in == probe_out:
        raise KernelError("草圖線不在鈑金的平面上（找不到貼著草圖平面的鈑金材料）")
    material = -nrm if probe_in else nrm  # from the sketch plane into the material
    u = material if flip else -material  # bend direction
    # z (along u, from the sketch plane) of the face on the bend side: the sketch plane itself when the
    # material lies behind it, the far face when the material lies on the bend side
    z_in = thickness if float(u @ material) > 0 else 0.0
    ba = bend_allowance(bend_radius, thickness, k_factor, angle)
    if position == "bend_centerline":
        x1 = -ba / 2.0
    elif position == "material_inside":
        x1 = -tangent_length(bend_radius + thickness, angle)
    elif position == "material_outside":
        x1 = -tangent_length(bend_radius, angle)
    else:
        x1 = 0.0
    x2 = x1 + ba
    # frame: origin on the line, x = d, y = u, z = along the line
    big = float(max(shape.BoundingBox().DiagonalLength, 1.0)) * 2.0 + 10.0
    frame_origin = mid
    # material spans z (along u) from z_lo to z_hi
    z_lo, z_hi = (-thickness, 0.0) if float(u @ material) < 0 else (0.0, thickness)

    def slab(xa: float, xb: float) -> cq.Solid:
        return _box(frame_origin - along * big, d, u, along, xa, xb, z_lo - big, z_hi + big, 0.0, 2.0 * big)

    fixed = common(shape, slab(-big, x1))
    moving = common(shape, slab(x2, big))
    zone = common(shape, slab(x1, x2))
    if not fixed.Solids() or not moving.Solids() or not zone.Solids():
        raise KernelError("折彎線沒有把鈑金分成固定與移動的兩部分，請確認草圖線穿過鈑金")
    along_vals = [float(along @ (_vec((v.X, v.Y, v.Z)) - frame_origin)) for v in zone.Vertices()]
    y_lo, y_hi = min(along_vals), max(along_vals)
    # sector: inner face on the bend side at z_in, centre at (x1, z_in + R)
    path = _sector_path(x1, z_in, thickness, bend_radius, angle)
    sector_face = _section_face(path, frame_origin + along * y_lo, d, u)
    sector = _extrude(sector_face, along * (y_hi - y_lo))
    try:
        body = fuse(fixed, sector, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"折彎區與固定側合併失敗：{exc}") from exc
    axis_point = frame_origin + d * x1 + u * (z_in + bend_radius)
    axis = np.cross(d, u)
    swung = _transform(moving, _translation_matrix(-d * ba))
    swung = _transform(swung, _rotation_matrix(axis_point, axis, math.radians(angle)))
    try:
        return fuse(body, swung, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"折彎後的移動側與折彎區合併失敗：{exc}") from exc


def _sector_path(x1: float, z_in: float, thickness: float, bend_radius: float, angle_deg: float) -> list[tuple]:
    """Closed 2D path of the bend sector: tangent start at ``x1``, inner face at ``z_in``."""
    theta = math.radians(angle_deg)
    cx, cz = x1, z_in + bend_radius
    r_out = bend_radius + thickness

    def point(radius: float, a: float) -> tuple[float, float]:
        return (cx + radius * math.sin(a), cz - radius * math.cos(a))

    s_o, s_i = point(r_out, 0.0), point(bend_radius, 0.0)
    e_o, e_i = point(r_out, theta), point(bend_radius, theta)
    return [
        ("arc", s_o, point(r_out, theta / 2.0), e_o),
        ("line", e_o, e_i),
        ("arc", e_i, point(bend_radius, theta / 2.0), s_i),
        ("line", s_i, s_o),
    ]


# ---------------------------------------------------------------------------
# flat pattern
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FlatBend:
    """One bend of the flat pattern."""

    angle: float  # degrees
    inner_radius: float
    direction: str  # "up" (toward the viewer of the flat pattern) or "down"
    allowance: float  # bend allowance = width of the strip
    start: tuple[float, float]  # end points of the bend line (centre of the strip)
    end: tuple[float, float]

    @property
    def note(self) -> str:
        """Bend note such as 「上 90° R1」."""
        return f"{'上' if self.direction == 'up' else '下'} {self.angle:.4g}° R{self.inner_radius:.4g}"


@dataclass(frozen=True)
class FlatMark:
    """A forming tool in the flat pattern: not flattened, only its footprint outline and centre are shown."""

    tool: str
    center: tuple[float, float]
    outline: list[tuple[float, float]]
    label: str = ""


@dataclass
class FlatPattern:
    """Result of :func:`flat_pattern`."""

    outline: list[cq.Face]  # merged flat faces in the plane z = 0 (holes are inner wires)
    bends: list[FlatBend]
    thickness: float
    k_factor: float
    solid: cq.Shape  # the pattern as thin solids (flat pieces and bend strips kept apart), for display
    pieces: list[cq.Face] = field(default_factory=list)  # un-merged flat faces and strips
    #: face index (in the unfolded shape) -> 4x4 matrix carrying that planar face into the flat plane
    face_matrices: dict[int, np.ndarray] = field(default_factory=dict)
    #: forming tools (Wave AJ) shown as outline + centre mark; see ``FlatMark``
    marks: list["FlatMark"] = field(default_factory=list)

    @property
    def bounding_box(self) -> tuple[float, float]:
        """``(length, width)`` of the pattern's bounding rectangle (x and y extents)."""
        boxes = [f.BoundingBox() for f in self.outline]
        x0 = min(b.xmin for b in boxes)
        x1 = max(b.xmax for b in boxes)
        y0 = min(b.ymin for b in boxes)
        y1 = max(b.ymax for b in boxes)
        return (x1 - x0, y1 - y0)

    @property
    def area(self) -> float:
        return float(sum(f.Area() for f in self.outline))


class _Surface:
    """A surface face of the sheet with what the unfolding needs."""

    def __init__(self, index: int, kind: str) -> None:
        self.index = index
        self.kind = kind


def _face_normal_at(face: cq.Face, point: np.ndarray) -> np.ndarray:
    n = face.normalAt(_cq(point))
    return _unit(_vec((n.x, n.y, n.z)))


def _cylinder_of(face: cq.Face) -> tuple[np.ndarray, np.ndarray, float]:
    cylinder = BRepAdaptor_Surface(face.wrapped).Cylinder()
    axis = cylinder.Axis()
    loc, direction = axis.Location(), axis.Direction()
    return (
        np.array([loc.X(), loc.Y(), loc.Z()]),
        np.array([direction.X(), direction.Y(), direction.Z()]),
        float(cylinder.Radius()),
    )


def flat_pattern(shape: cq.Shape, thickness: float, k_factor: float) -> FlatPattern:
    """Unfold the sheet-metal solid ``shape`` using the K-factor bend allowance.

    The faces of one side of the sheet are traversed from the largest planar face through the
    tangent-continuous bends; planar faces are carried into the plane ``z = 0`` (the starting face
    keeps facing +z) and every bend becomes a strip of ``pi * (R + K*T) * angle / 180``.
    """
    if not (math.isfinite(thickness) and thickness > 0):
        raise KernelError(f"板厚必須是有限的正數，目前為 {thickness!r}")
    if not (math.isfinite(k_factor) and 0.0 <= k_factor <= 1.0):
        raise KernelError(f"K 係數必須介於 0 與 1，目前為 {k_factor!r}")
    if shape is None or not shape.Solids():
        raise KernelError("沒有實體可以展開")
    faces = shape.Faces()
    infos = list_faces(shape)
    edge_infos = list_edges(shape)
    edges = shape.Edges()
    kinds = [i.surface_type for i in infos]
    adjacency: dict[int, list[tuple[int, int]]] = {}  # face -> [(other face, edge index)] across tangent edges
    for edge in edge_infos:
        if len(edge.face_indices) != 2:
            continue
        a, b = edge.face_indices
        if kinds[a] not in ("plane", "cylinder") or kinds[b] not in ("plane", "cylinder"):
            continue
        mid = _vec(edges[edge.index].positionAt(0.5))
        if float(_face_normal_at(faces[a], mid) @ _face_normal_at(faces[b], mid)) > math.cos(math.radians(2.0)):
            adjacency.setdefault(a, []).append((b, edge.index))
            adjacency.setdefault(b, []).append((a, edge.index))

    # tangent-continuous components of planes/cylinders; the sheet side is the component of the biggest plane
    component: dict[int, int] = {}
    areas: dict[int, float] = {}
    for start in range(len(faces)):
        if start in component or kinds[start] not in ("plane", "cylinder"):
            continue
        label = len(areas)
        stack = [start]
        component[start] = label
        total = 0.0
        while stack:
            current = stack.pop()
            total += infos[current].area
            for other, _edge in adjacency.get(current, []):
                if other not in component:
                    component[other] = label
                    stack.append(other)
        areas[label] = total
    planes = [i for i in range(len(faces)) if kinds[i] == "plane"]
    if not planes:
        raise KernelError("零件沒有平面，無法展開成平板")
    top = max(infos[i].area for i in planes)
    candidates = [i for i in planes if infos[i].area >= top * 0.999]

    def preference(i: int) -> float:
        n = infos[i].normal or (0.0, 0.0, 0.0)
        return n[0] * 1e-3 + n[1] * 2e-3 + n[2]

    root = max(candidates, key=preference)
    side = component[root]
    members = {i for i, c in component.items() if c == side}
    if not any(kinds[i] == "plane" for i in members):
        raise KernelError("找不到可展開的鈑金平面")

    root_face = faces[root]
    root_centre = _vec(root_face.Center())
    root_normal = _unit(_vec(infos[root].normal))  # type: ignore[arg-type]
    ref = np.array([1.0, 0.0, 0.0])
    x_axis = ref - root_normal * float(ref @ root_normal)
    if np.linalg.norm(x_axis) < 1e-3:
        ref = np.array([0.0, 1.0, 0.0])
        x_axis = ref - root_normal * float(ref @ root_normal)
    x_axis = _unit(x_axis)
    y_axis = np.cross(root_normal, x_axis)
    root_matrix = np.eye(4)
    root_matrix[:3, :3] = np.array([x_axis, y_axis, root_normal])
    root_matrix[:3, 3] = -root_matrix[:3, :3] @ root_centre

    matrices: dict[int, np.ndarray] = {root: root_matrix}
    flat_faces: list[cq.Face] = []
    strips: list[cq.Face] = []
    bends: list[FlatBend] = []
    visited = {root}
    queue = [root]
    while queue:
        current = queue.pop(0)
        matrix = matrices[current]
        flat_faces.append(_transform(faces[current], matrix))  # type: ignore[arg-type]
        for neighbour, edge_index in adjacency.get(current, []):
            if neighbour not in members or kinds[neighbour] != "cylinder":
                continue
            if neighbour in visited:
                continue
            visited.add(neighbour)
            child = _unfold_bend(
                shape, faces, infos, edge_infos, adjacency, members, neighbour, current, matrix, thickness, k_factor
            )
            if child is None:
                continue
            plane_index, child_matrix, strip, bend = child
            if plane_index >= 0:
                if plane_index in visited:
                    raise KernelError("鈑金有封閉的迴路（彎折接回已展開的面），無法展開")
                visited.add(plane_index)
                matrices[plane_index] = child_matrix
                queue.append(plane_index)
            strips.append(strip)
            bends.append(bend)
    pieces = [*flat_faces, *strips]
    outline = _merge_faces(pieces)
    solids: list[cq.Shape] = []
    for piece in pieces:
        solids.append(_extrude(piece, np.array([0.0, 0.0, -thickness])))
    compound = cq.Compound.makeCompound(solids)
    return FlatPattern(outline, bends, thickness, k_factor, compound, pieces, face_matrices=dict(matrices))


def _unfold_bend(  # noqa: PLR0913
    shape, faces, infos, edge_infos, adjacency, members, cylinder_index, parent_index, parent_matrix, thickness, k_factor,
):  # type: ignore[no-untyped-def]
    """Carry the plane across the bend ``cylinder_index`` into the flat plane.

    Returns ``(plane index, its matrix, bend strip face, FlatBend)`` or None when the cylinder is a
    dead end (a bend leading nowhere).
    """
    cyl_face = faces[cylinder_index]
    axis_point, axis_dir, radius = _cylinder_of(cyl_face)
    axis_dir = _unit(axis_dir)
    lines = []
    for other, edge_index in adjacency.get(cylinder_index, []):
        info = edge_infos[edge_index]
        if info.curve_type != "line" or info.direction is None:
            continue
        if float(np.linalg.norm(np.cross(_vec(info.direction), axis_dir))) > 1e-4:
            continue
        lines.append((other, edge_index))
    parent_line = next(((o, e) for o, e in lines if o == parent_index), None)
    child_line = next(((o, e) for o, e in lines if o != parent_index), None)
    if parent_line is None:
        return None
    if len(lines) not in (1, 2):
        raise KernelError("彎折面不是兩條相切直線界定的圓柱面，無法展開")
    dead_end = child_line is None  # a rolled hem: the bend ends in the sheet's end face
    if child_line is not None:
        child_index, child_edge = child_line[0], child_line[1]
        if child_index not in members or infos[child_index].surface_type != "plane":
            raise KernelError("彎折連到的不是平面，無法展開")
    else:
        child_index, child_edge = -1, parent_line[1]

    edge_a = edge_infos[parent_line[1]]
    edge_b = edge_infos[child_edge]
    pa = (_vec(edge_a.start) + _vec(edge_a.end)) / 2.0
    pb = (_vec(edge_b.start) + _vec(edge_b.end)) / 2.0
    surface = BRepAdaptor_Surface(cyl_face.wrapped)
    sweep = abs(float(surface.LastUParameter()) - float(surface.FirstUParameter()))

    def radial_dir(point: np.ndarray) -> np.ndarray:
        rel = point - axis_point
        rel = rel - axis_dir * float(rel @ axis_dir)
        return _unit(rel)

    if dead_end:
        theta = sweep
    else:
        r1, r2 = radial_dir(pa), radial_dir(pb)
        theta = math.acos(max(-1.0, min(1.0, float(r1 @ r2))))
        if 0.0 < sweep < 2.0 * math.pi and (
            theta > math.pi - 0.05 or abs(sweep - (2.0 * math.pi - theta)) < 1e-3
        ):
            theta = sweep  # bends of 180 degrees and more cannot be read from the two tangent lines
    if theta < 1e-6 or theta > 2.0 * math.pi - 1e-3:
        raise KernelError("彎折角度太小，無法展開")
    # inner or outer surface of the bend: does the outward normal point toward the axis?
    mid_point = surface.Value(
        (surface.FirstUParameter() + surface.LastUParameter()) / 2.0,
        (surface.FirstVParameter() + surface.LastVParameter()) / 2.0,
    )
    arc_mid = np.array([mid_point.X(), mid_point.Y(), mid_point.Z()])
    outward = _face_normal_at(cyl_face, arc_mid)
    inner = float(outward @ (axis_point - arc_mid)) > 0
    inner_radius = radius if inner else radius - thickness
    if inner_radius < -_FLAT_TOL:
        raise KernelError("彎折半徑比板厚小，這不是可展開的鈑金彎折")
    inner_radius = max(inner_radius, 0.0)
    allowance = bend_allowance(inner_radius, thickness, k_factor, math.degrees(theta))

    # flat-space images
    rot3 = parent_matrix[:3, :3]
    axis_flat_point = parent_matrix[:3, :3] @ axis_point + parent_matrix[:3, 3]
    axis_flat_dir = _unit(rot3 @ axis_dir)
    tangent_mid_flat = parent_matrix[:3, :3] @ pa + parent_matrix[:3, 3]
    if dead_end:
        parent_centre = parent_matrix[:3, :3] @ _vec(faces[parent_index].Center()) + parent_matrix[:3, 3]
        away = tangent_mid_flat - parent_centre
        away = away - axis_flat_dir * float(away @ axis_flat_dir)
        away[2] = 0.0
        shift = _unit(away)
        child_matrix = None
    else:
        child_face = faces[child_index]
        child_centre = _vec(child_face.Center())
        chosen = None
        for sign in (1.0, -1.0):
            unbend = _rotation_matrix(axis_flat_point, axis_flat_dir, sign * theta)
            m_try = unbend @ parent_matrix
            n_child = infos[child_index].normal
            n_flat = m_try[:3, :3] @ _unit(_vec(n_child))  # type: ignore[arg-type]
            meet = m_try[:3, :3] @ pb + m_try[:3, 3]
            off_line = meet - tangent_mid_flat
            off_line = off_line - axis_flat_dir * float(off_line @ axis_flat_dir)
            if n_flat[2] > 0.99 and float(np.linalg.norm(off_line)) < max(1e-5, thickness * 1e-3):
                chosen = (sign, m_try)
                break
        if chosen is None:
            raise KernelError("無法把彎折另一側的平面轉到與起始面共面，鈑金可能不是等厚的彎折結構")
        _sign, rotated = chosen
        centre_flat = rotated[:3, :3] @ child_centre + rotated[:3, 3]
        away = centre_flat - tangent_mid_flat
        away = away - axis_flat_dir * float(away @ axis_flat_dir)
        away[2] = 0.0
        shift = _unit(away)
        child_matrix = _translation_matrix(shift * allowance) @ rotated
    # bend strip between the two tangent lines
    a0 = parent_matrix[:3, :3] @ _vec(edge_a.start) + parent_matrix[:3, 3]
    a1 = parent_matrix[:3, :3] @ _vec(edge_a.end) + parent_matrix[:3, 3]
    for p in (a0, a1):
        p[2] = 0.0
    # the strip spans the whole cylinder along the axis (a neighbouring flange can shorten the plane's edge)
    t_ref = float(axis_dir @ (_vec(edge_a.start) - axis_point))
    spans = [float(axis_dir @ (_vec((v.X, v.Y, v.Z)) - axis_point)) for v in cyl_face.Vertices()]
    b0 = a0 + axis_flat_dir * (min(spans) - t_ref)
    b1 = a0 + axis_flat_dir * (max(spans) - t_ref)
    corners = [b0, b1, b1 + shift * allowance, b0 + shift * allowance]
    if allowance < _LEN_TOL:
        raise KernelError("彎折展開長度為零，無法展開")
    strip = _polygon_face(corners)
    if strip.normalAt().z < 0:  # all flat pieces face +z so that they unify into one outline
        strip = _polygon_face(corners[::-1])
    start = b0 + shift * allowance / 2.0
    end = b1 + shift * allowance / 2.0
    direction = "up" if inner else "down"
    bend = FlatBend(
        math.degrees(theta), inner_radius, direction, allowance,
        (float(start[0]), float(start[1])), (float(end[0]), float(end[1])),
    )
    return child_index, child_matrix, strip, bend


def _merge_faces(pieces: list[cq.Face]) -> list[cq.Face]:
    """Fuse the coplanar flat pieces into one outline face (several when they are disconnected)."""
    if len(pieces) == 1:
        return list(pieces)
    try:
        merged = pieces[0].fuse(*pieces[1:]).clean()
        faces = merged.Faces()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"無法合併展開後的平面：{exc}") from exc
    if not faces:
        raise KernelError("展開後沒有平面")
    return list(faces)
