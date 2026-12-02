"""Sweep (掃出) and loft (疊層拉伸) solids from profile faces.

Pure geometry on ``cadquery`` shapes; no document logic. Failures raise
``KernelError`` with a zh-TW message; a result that intersects itself is
rejected instead of being returned as a wrong solid.
"""

from __future__ import annotations

import math

import cadquery
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
from OCP.BRepBuilderAPI import BRepBuilderAPI_TransitionMode
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume

__all__ = ["loft_faces", "orient_path", "sweep_faces", "TRANSITIONS", "ORIENTATIONS"]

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
    tangent = _vec(oriented.tangentAt(0.0))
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
