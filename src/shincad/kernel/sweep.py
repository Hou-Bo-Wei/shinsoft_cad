"""Sweep (掃出) and loft (疊層拉伸) solids from profile faces.

Pure geometry on ``cadquery`` shapes; no document logic. Failures raise
``KernelError`` with a zh-TW message; a result that intersects itself is
rejected instead of being returned as a wrong solid.
"""

from __future__ import annotations

import math

import cadquery
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRepAdaptor import BRepAdaptor_CompCurve
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform, BRepBuilderAPI_Transform, BRepBuilderAPI_TransitionMode
from OCP.gp import gp_Ax2, gp_Dir, gp_GTrsf, gp_Mat, gp_Pnt, gp_Trsf, gp_Vec, gp_XYZ

from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume

__all__ = ["loft_faces", "orient_path", "path_turning", "sweep_faces", "sweep_sections", "TRANSITIONS", "ORIENTATIONS"]

Vec3 = tuple[float, float, float]

TRANSITIONS = ("right", "round")
ORIENTATIONS = ("follow_path", "keep_normal")

_ON_PLANE_TOL = 1e-3  # mm, how far the path end may be from the profile plane
_MIN_ANGLE_SIN = 0.05  # the path must leave the profile plane at more than about 3 degrees
_TRANSITION_MODES = {
    "right": BRepBuilderAPI_TransitionMode.BRepBuilderAPI_RightCorner,
    "round": BRepBuilderAPI_TransitionMode.BRepBuilderAPI_RoundCorner,
}


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _vec(v: cadquery.Vector) -> Vec3:
    return (v.x, v.y, v.z)


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(_dot(v, v))
    return (v[0] / n, v[1] / n, v[2] / n)


def _plane_gap(point: cadquery.Vector, origin: Vec3, normal: Vec3) -> float:
    return abs(_dot((point.x - origin[0], point.y - origin[1], point.z - origin[2]), normal))


def orient_path(path: cadquery.Wire, origin: Vec3, normal: Vec3) -> cadquery.Wire:
    """``path`` starting where it meets the plane (``origin``, ``normal``) of the profile.

    The path is turned around when its far end is the one on the plane. Raises
    ``KernelError`` when neither end is on the plane, or the path runs along it.
    """
    normal = _unit(normal)
    start_gap = _plane_gap(path.startPoint(), origin, normal)
    end_gap = _plane_gap(path.endPoint(), origin, normal)
    if start_gap <= _ON_PLANE_TOL:
        oriented = path
    elif end_gap <= _ON_PLANE_TOL:
        oriented = cadquery.Wire(path.wrapped.Reversed())
    else:
        raise KernelError(
            f"路徑沒有碰到輪廓所在的平面（路徑起點離平面 {start_gap:.3g} mm、終點 {end_gap:.3g} mm）："
            "路徑的一個端點必須落在輪廓的平面上"
        )
    tangent = _Curve(oriented).at(0.0)[1]  # Wire.tangentAt ignores a reversed wire
    if abs(_dot(_unit(tangent), normal)) < _MIN_ANGLE_SIN:
        raise KernelError("路徑在輪廓平面上延伸（與輪廓平面幾乎平行），無法沿路徑掃出")
    return oriented


def _pipe(
    wire: cadquery.Wire, path: cadquery.Wire, transition: str, orientation: str, frame: tuple[Vec3, Vec3]
) -> cadquery.Shape:
    builder = BRepOffsetAPI_MakePipeShell(path.wrapped)
    if orientation == "keep_normal":
        origin, normal = frame
        builder.SetMode(gp_Ax2(gp_Pnt(*origin), gp_Dir(*normal)))
    elif orientation == "frenet":  # route bodies: corrected-Frenet fails on some planar curves
        builder.SetMode(True)
    else:
        builder.SetMode(False)
    builder.SetTransitionMode(_TRANSITION_MODES[transition])
    try:
        builder.Add(wire.wrapped, False, False)
        builder.Build()
        done = builder.IsDone() and builder.MakeSolid()
        shape = cadquery.Shape.cast(builder.Shape()) if done else None
    except Exception:  # noqa: BLE001  (OCC raises assorted exceptions with empty messages)
        shape = None
    if shape is None:
        raise KernelError("幾何核心無法沿這條路徑掃出輪廓（路徑可能太尖、自己折返、太短，或輪廓太大）")
    return shape


def has_self_intersection(shape: cadquery.Shape) -> bool:
    """True when the kernel finds the solid crossing itself."""
    analyzer = BOPAlgo_ArgumentAnalyzer()
    analyzer.SetShape1(shape.wrapped)
    analyzer.SelfInterMode = True
    analyzer.Perform()
    return bool(analyzer.HasFaulty())


def _check_solid(shape: cadquery.Shape, what: str, hint: str) -> cadquery.Shape:
    solids = shape.Solids()
    if not solids or not shape.isValid():
        raise KernelError(f"{what}的結果無效（{hint}）")
    if has_self_intersection(shape):
        raise KernelError(f"{what}的結果自我相交（{hint}）")
    volume = measure_volume(shape).value
    if not volume > 1e-9:
        raise KernelError(f"{what}的結果沒有體積（{hint}）")
    return solids[0] if len(solids) == 1 else shape


def sweep_faces(
    faces: list[cadquery.Face],
    path: cadquery.Wire,
    transition: str = "right",
    orientation: str = "follow_path",
) -> cadquery.Shape:
    """Sweep each face (with its holes) along ``path`` and join the pieces.

    ``path`` must start on the plane of the faces (see :func:`orient_path`).
    ``transition`` picks sharp (``right``) or rounded corners where the path bends
    at an angle; ``orientation`` ``follow_path`` turns the profile with the path,
    ``keep_normal`` keeps it parallel to its start position.
    """
    if not faces:
        raise KernelError("沒有可掃出的輪廓")
    if transition not in _TRANSITION_MODES:
        raise KernelError(f"不認得的轉角方式 {transition!r}")
    hint = "路徑轉彎半徑可能小於輪廓、輪廓與路徑相交，或輪廓太大"
    pieces: list[cadquery.Shape] = []
    for face in faces:
        normal = _vec(face.normalAt())
        origin = _vec(face.Center())
        try:
            solid = _pipe(face.outerWire(), path, transition, orientation, (origin, normal))
            solid = _check_solid(solid, "掃出", hint)
            for inner in face.innerWires():
                hole = _check_solid(_pipe(inner, path, transition, orientation, (origin, normal)), "掃出（孔）", hint)
                solid = _check_solid(solid.cut(hole), "掃出", hint)
        except KernelError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise KernelError(f"掃出失敗：{exc or type(exc).__name__}") from None
        pieces.append(solid)
    if len(pieces) == 1:
        return pieces[0]
    try:
        fused = pieces[0].fuse(*pieces[1:]).clean()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"掃出的多個輪廓無法合併：{exc}") from None
    return _check_solid(fused, "掃出", hint)


def loft_faces(faces: list[cadquery.Face], ruled: bool = False) -> cadquery.Shape:
    """Loft through the outline of each face, in the order given (one face per section, no holes)."""
    if len(faces) < 2:
        raise KernelError("疊層拉伸至少需要兩個輪廓")
    for number, face in enumerate(faces, start=1):
        if face.innerWires():
            raise KernelError(f"第 {number} 個輪廓含有孔，疊層拉伸目前只支援沒有孔的輪廓")
    centers = [face.Center() for face in faces]
    direction = centers[-1] - centers[0]
    if direction.Length < 1e-6:
        # sections that share a centre line up: use the first plane's normal
        direction = faces[0].normalAt()
    wires = []
    for face in faces:
        wire = face.outerWire()
        if _dot(_vec(face.normalAt()), _vec(direction)) < 0:
            wire = cadquery.Wire(wire.wrapped.Reversed())
        wires.append(wire)
    try:
        solid = cadquery.Solid.makeLoft(wires, ruled)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"疊層拉伸失敗：{exc}") from None
    return _check_solid(solid, "疊層拉伸", "輪廓的順序、位置或大小可能讓結果扭曲或自我相交")


# ---------------------------------------------------------------------------
# sweeps with guide curves and twist (sections placed along the path, then lofted)
# ---------------------------------------------------------------------------

_MAX_SECTIONS = 90
_MIN_SECTIONS = 12
_CORNER_ANGLE = math.radians(12.0)
_GUIDE_SAMPLES = 400


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: Vec3, k: float) -> Vec3:
    return (a[0] * k, a[1] * k, a[2] * k)


def _norm(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _perpendicular(t: Vec3) -> Vec3:
    helper = (0.0, 0.0, 1.0) if abs(t[2]) < 0.9 else (1.0, 0.0, 0.0)
    return _unit(_cross(helper, t))


class _Curve:
    """A wire as a curve: points and tangents by fraction of its length (or of its parameter range)."""

    def __init__(self, wire: cadquery.Wire) -> None:
        self.adaptor = BRepAdaptor_CompCurve(wire.wrapped)
        self.first = self.adaptor.FirstParameter()
        self.last = self.adaptor.LastParameter()
        self.length = GCPnts_AbscissaPoint.Length_s(self.adaptor)

    def _param(self, fraction: float, by_length: bool) -> float:
        if not by_length:
            return self.first + (self.last - self.first) * fraction
        if fraction <= 0.0:
            return self.first
        if fraction >= 1.0:
            return self.last
        return GCPnts_AbscissaPoint(self.adaptor, self.length * fraction, self.first).Parameter()

    def at(self, fraction: float, by_length: bool = True) -> tuple[Vec3, Vec3]:
        point, tangent = gp_Pnt(), gp_Vec()
        self.adaptor.D1(self._param(fraction, by_length), point, tangent)
        return (point.X(), point.Y(), point.Z()), _unit((tangent.X(), tangent.Y(), tangent.Z()))


def path_turning(path: cadquery.Wire | _Curve, samples: int = 400) -> tuple[float, float]:
    """(total turning angle of the tangent in radians, largest jump between neighbouring samples)."""
    curve = path if isinstance(path, _Curve) else _Curve(path)
    previous = curve.at(0.0)[1]
    total = largest = 0.0
    for k in range(1, samples + 1):
        current = curve.at(k / samples)[1]
        angle = math.acos(max(-1.0, min(1.0, _dot(previous, current))))
        total += angle
        largest = max(largest, angle)
        previous = current
    return total, largest


def _section_count(path: _Curve, twist_deg: float) -> int:
    turning, _ = path_turning(path)
    wanted = 16 + math.degrees(turning) / 8.0 + abs(twist_deg) / 12.0
    return int(max(_MIN_SECTIONS, min(_MAX_SECTIONS, math.ceil(wanted))))


def _transport_frames(path: _Curve, count: int, keep_normal: bool):
    """Positions, tangents and (normal, binormal) frames at ``count + 1`` points of equal path length.

    ``keep_normal`` keeps the frame of the start (the profile only slides); otherwise the frame is carried
    along with the least possible turning about the tangent (double-reflection method).
    """
    samples = [path.at(k / count) for k in range(count + 1)]
    positions = [p for p, _ in samples]
    tangents = [t for _, t in samples]
    n0 = _perpendicular(tangents[0])
    frames = [(n0, _cross(tangents[0], n0))]
    for k in range(count):
        if keep_normal:
            frames.append(frames[0])
            continue
        r = frames[-1][0]
        v1 = _sub(positions[k + 1], positions[k])
        c1 = _dot(v1, v1)
        if c1 < 1e-18:
            frames.append(frames[-1])
            continue
        r_l = _sub(r, _scale(v1, 2.0 / c1 * _dot(v1, r)))
        t_l = _sub(tangents[k], _scale(v1, 2.0 / c1 * _dot(v1, tangents[k])))
        v2 = _sub(tangents[k + 1], t_l)
        c2 = _dot(v2, v2)
        r_next = r_l if c2 < 1e-18 else _sub(r_l, _scale(v2, 2.0 / c2 * _dot(v2, r_l)))
        r_next = _unit(r_next)
        frames.append((r_next, _cross(tangents[k + 1], r_next)))
    return positions, tangents, frames


def _guide_point(guide: _Curve, origin: Vec3, normal: Vec3, previous: float | None) -> Vec3:
    """Where the guide pierces the plane through ``origin`` with ``normal`` (the crossing nearest to ``previous``)."""
    values = []
    for k in range(_GUIDE_SAMPLES + 1):
        p = guide.at(k / _GUIDE_SAMPLES, False)[0]
        values.append((k / _GUIDE_SAMPLES, _dot(_sub(p, origin), normal)))
    roots: list[float] = []
    for (ta, fa), (tb, fb) in zip(values, values[1:]):
        if fa == 0.0:
            roots.append(ta)
        elif fa * fb < 0.0:
            lo, hi, flo = ta, tb, fa
            for _ in range(40):
                mid = (lo + hi) / 2.0
                fm = _dot(_sub(guide.at(mid, False)[0], origin), normal)
                if fm * flo <= 0.0:
                    hi = mid
                else:
                    lo, flo = mid, fm
            roots.append((lo + hi) / 2.0)
    if values[-1][1] == 0.0:
        roots.append(1.0)
    if not roots:
        raise KernelError("引導曲線沒有穿過掃出的某個斷面（引導曲線要和路徑一樣長，並貼著輪廓）")
    points = [guide.at(t, False)[0] for t in roots]
    if previous is None:
        return min(points, key=lambda p: _norm(_sub(p, origin)))
    return min(points, key=lambda p: abs(_norm(_sub(p, origin)) - previous))


def _apply_matrix(m, v: Vec3) -> Vec3:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _matmul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def _from_columns(c0: Vec3, c1: Vec3, c2: Vec3):
    return tuple(tuple(c[i] for c in (c0, c1, c2)) for i in range(3))


def _transpose(m):
    return tuple(tuple(m[j][i] for j in range(3)) for i in range(3))


def _move_wire(wire: cadquery.Wire, linear, shift: Vec3, similar: bool) -> cadquery.Wire:
    """``wire`` with the 3x3 ``linear`` map and the ``shift`` applied (exact curve types for similarities)."""
    if similar:
        trsf = gp_Trsf()
        trsf.SetValues(
            linear[0][0], linear[0][1], linear[0][2], shift[0],
            linear[1][0], linear[1][1], linear[1][2], shift[1],
            linear[2][0], linear[2][1], linear[2][2], shift[2],
        )
        return cadquery.Wire(BRepBuilderAPI_Transform(wire.wrapped, trsf, True).Shape())
    gtrsf = gp_GTrsf()
    gtrsf.SetVectorialPart(
        gp_Mat(
            linear[0][0], linear[0][1], linear[0][2],
            linear[1][0], linear[1][1], linear[1][2],
            linear[2][0], linear[2][1], linear[2][2],
        )
    )
    gtrsf.SetTranslationPart(gp_XYZ(*shift))
    return cadquery.Wire(BRepBuilderAPI_GTransform(wire.wrapped, gtrsf, True).Shape())


def _plane_rotation(angle: float):
    c, s = math.cos(angle), math.sin(angle)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def _loft_wires(wires: list[cadquery.Wire], what: str, hint: str) -> cadquery.Shape:
    try:
        solid = cadquery.Solid.makeLoft(wires, False)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"{what}失敗：{exc or type(exc).__name__}") from None
    return _check_solid(solid, what, hint)


def _guided_pipe(
    wire: cadquery.Wire,
    path: _Curve,
    guides: list[_Curve],
    twist_deg: float,
    keep_normal: bool,
    hint: str,
) -> cadquery.Shape:
    """One closed ``wire`` carried along ``path``: scaled and turned to meet the guides, twisted by ``twist_deg``.

    The section at each of the sampled path points is the start profile moved with the local frame of the
    path; with one guide it is also scaled and turned so that the offset of the guide from the path keeps its
    relation to the profile, with two guides it is stretched by the linear map that carries both offsets.
    """
    count = _section_count(path, twist_deg)
    positions, tangents, frames = _transport_frames(path, count, keep_normal)
    plane_normals = [tangents[0]] * (count + 1) if keep_normal else tangents
    f0_inverse = _transpose(_from_columns(frames[0][0], frames[0][1], tangents[0]))
    offsets: list[list[tuple[float, float]]] = []
    for guide in guides:
        row: list[tuple[float, float]] = []
        previous: float | None = None
        for k in range(count + 1):
            point = _guide_point(guide, positions[k], plane_normals[k], previous)
            delta = _sub(point, positions[k])
            previous = _norm(delta)
            row.append((_dot(delta, frames[k][0]), _dot(delta, frames[k][1])))
        if math.hypot(*row[0]) < 1e-6:
            raise KernelError("引導曲線與路徑在起點重合，輪廓沒有可以跟著縮放的位置")
        offsets.append(row)
    wires: list[cadquery.Wire] = []
    for k in range(count + 1):
        twist = math.radians(twist_deg) * k / count
        frame_k = _from_columns(frames[k][0], frames[k][1], tangents[k])
        if len(guides) == 2:
            a0, b0 = offsets[0][0], offsets[1][0]
            ak, bk = offsets[0][k], offsets[1][k]
            det0 = a0[0] * b0[1] - a0[1] * b0[0]
            if abs(det0) < 1e-9:
                raise KernelError("兩條引導曲線在輪廓起點與路徑共線，無法決定輪廓的縮放方向")
            # A carries the start offsets (a0, b0) to this section's offsets (ak, bk): A = [ak bk] [a0 b0]^-1
            inv = ((b0[1] / det0, -b0[0] / det0), (-a0[1] / det0, a0[0] / det0))
            a_map = (
                (ak[0] * inv[0][0] + bk[0] * inv[1][0], ak[0] * inv[0][1] + bk[0] * inv[1][1]),
                (ak[1] * inv[0][0] + bk[1] * inv[1][0], ak[1] * inv[0][1] + bk[1] * inv[1][1]),
            )
            if a_map[0][0] * a_map[1][1] - a_map[0][1] * a_map[1][0] <= 1e-9:
                raise KernelError("兩條引導曲線讓輪廓在某個斷面翻面或縮成一條線")
            in_plane = ((a_map[0][0], a_map[0][1], 0.0), (a_map[1][0], a_map[1][1], 0.0), (0.0, 0.0, 1.0))
            linear = _matmul(frame_k, _matmul(_plane_rotation(twist), _matmul(in_plane, f0_inverse)))
            similar = False
        else:
            factor, angle = 1.0, twist
            if len(guides) == 1:
                z0, zk = complex(*offsets[0][0]), complex(*offsets[0][k])
                if abs(zk) < 1e-9:
                    raise KernelError("引導曲線在某個斷面碰到路徑，輪廓會縮成一點")
                ratio = zk / z0
                factor, angle = abs(ratio), twist + math.atan2(ratio.imag, ratio.real)
            rotated = _matmul(frame_k, _matmul(_plane_rotation(angle), f0_inverse))
            linear = tuple(tuple(v * factor for v in row) for row in rotated)
            similar = True
        shift = _sub(positions[k], _apply_matrix(linear, positions[0]))
        wires.append(_move_wire(wire, linear, shift, similar))
    return _loft_wires(wires, "掃出", hint)


def sweep_sections(
    faces: list[cadquery.Face],
    path: cadquery.Wire,
    *,
    guides: list[cadquery.Wire] | None = None,
    twist: float = 0.0,
    keep_normal: bool = False,
) -> cadquery.Shape:
    """Sweep ``faces`` along ``path`` with guide curves and / or a total ``twist`` (degrees) about the path.

    Instead of the kernel's pipe, the profile is placed at many points of the path and the sections are
    lofted, which is what lets a guide scale it and a twist turn it. The path must be smooth (tangent
    continuous); a path with a sharp corner raises ``KernelError``.
    """
    guides = list(guides or [])
    if not faces:
        raise KernelError("沒有可掃出的輪廓")
    if len(guides) > 2:
        raise KernelError("掃出最多支援兩條引導曲線")
    path_curve = _Curve(path)
    guide_curves = [_Curve(g) for g in guides]
    _, largest = path_turning(path_curve)
    if largest > _CORNER_ANGLE:
        raise KernelError("路徑有尖角（不相切的轉角）：使用引導曲線或扭轉時路徑必須平滑，請在轉角處加圓角或改用無引導曲線的掃出")
    hint = "引導曲線太靠近路徑、輪廓太大，或路徑轉彎半徑太小"
    pieces: list[cadquery.Shape] = []
    for face in faces:
        try:
            solid = _guided_pipe(face.outerWire(), path_curve, guide_curves, twist, keep_normal, hint)
            for inner in face.innerWires():
                hole = _guided_pipe(inner, path_curve, guide_curves, twist, keep_normal, hint)
                solid = _check_solid(solid.cut(hole), "掃出", hint)
        except KernelError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise KernelError(f"掃出失敗：{exc or type(exc).__name__}") from None
        pieces.append(solid)
    if len(pieces) == 1:
        return pieces[0]
    try:
        fused = pieces[0].fuse(*pieces[1:]).clean()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"掃出的多個輪廓無法合併：{exc}") from None
    return _check_solid(fused, "掃出", hint)
