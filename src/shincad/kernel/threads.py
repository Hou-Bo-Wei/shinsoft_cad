"""Threads: cylinder analysis for cosmetic threads, a tapered pipe-thread drill tool and the modeled helical thread.

The modeled thread sweeps an ISO-like trapezoid profile along a helix (OCC pipe shell with a Frenet frame) and cuts it
from / fuses it to the solid. Boolean operations with helical B-spline faces are fragile in OCC (the result depends on
where the helix starts), so :func:`apply_thread` verifies every result against the analytic thread volume and retries
with the thread rotated to another phase (a thread's phase is arbitrary) before it gives up.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp_Face
from OCP.gp import gp_Pnt, gp_Vec

from shincad.kernel.errors import KernelError
from shincad.kernel.thread_data import external_depth, internal_depth

__all__ = [
    "CylinderInfo",
    "apply_thread",
    "cylinder_info",
    "expected_thread_volume",
    "tapered_hole_tool",
    "thread_solid",
]

Vec3 = tuple[float, float, float]

# degrees; which phases the OCC boolean accepts depends on the geometry (a window of ~100 degrees), so scan around
_PHASES = (60.0, 100.0, 30.0, 130.0, 80.0, 45.0, 115.0, 280.0, 300.0, 260.0, 320.0, 20.0, 200.0, 240.0, 170.0, 340.0, 150.0, 10.0)
_TAN30 = math.tan(math.radians(30.0))
#: Fuzzy tolerance of the thread booleans (mm).
_FUZZY = 1e-4


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    if n < 1e-12:
        raise KernelError("方向向量長度為零")
    return (v[0] / n, v[1] / n, v[2] / n)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


# ---------------------------------------------------------------------------
# cylinder analysis
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CylinderInfo:
    """A cylindrical face seen as a thread carrier.

    ``origin`` is the centre of the end circle the thread starts at, ``axis`` points from there along the face,
    ``length`` is the face's extent along the axis, ``external`` is true for a boss (material inside the cylinder).
    """

    origin: Vec3
    axis: Vec3
    radius: float
    length: float
    external: bool


def _face_axis(face: cadquery.Face) -> tuple[Vec3, Vec3, float]:
    if face.geomType() != "CYLINDER":
        raise KernelError("所選的面不是圓柱面，不能做螺紋")
    cyl = BRepAdaptor_Surface(face.wrapped, True).Cylinder()
    loc, d = cyl.Axis().Location(), cyl.Axis().Direction()
    return (loc.X(), loc.Y(), loc.Z()), _unit((d.X(), d.Y(), d.Z())), cyl.Radius()


def _is_external(face: cadquery.Face, base: Vec3, axis: Vec3) -> bool:
    """True when the outward normal of ``face`` points away from the axis (a boss, not a hole wall)."""
    point = face.Vertices()[0]
    p = (point.X, point.Y, point.Z)
    surface_point, normal = gp_Pnt(), gp_Vec()
    from OCP.BRep import BRep_Tool
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf

    projector = GeomAPI_ProjectPointOnSurf(gp_Pnt(*p), BRep_Tool.Surface_s(face.wrapped))
    u, v = projector.LowerDistanceParameters()
    BRepGProp_Face(face.wrapped).Normal(u, v, surface_point, normal)
    rel = _sub(p, base)
    along = _dot(rel, axis)
    radial = (rel[0] - along * axis[0], rel[1] - along * axis[1], rel[2] - along * axis[2])
    return normal.X() * radial[0] + normal.Y() * radial[1] + normal.Z() * radial[2] > 0.0


def cylinder_info(face: cadquery.Face, *, start_edge: cadquery.Edge | None = None, reverse: bool = False) -> CylinderInfo:
    """Analyse a cylindrical ``face``; the thread starts at ``start_edge``'s end (a circular edge of the face) or,
    without one, at the end that is higher along the axis (``reverse`` takes the other end)."""
    base, axis, radius = _face_axis(face)
    # orient the axis so that its dominant component is positive (a stable "up" for faces without an edge)
    dominant = max(range(3), key=lambda i: abs(axis[i]))
    if axis[dominant] < 0:
        axis = (-axis[0], -axis[1], -axis[2])
    projections = [_dot(_sub((v.X, v.Y, v.Z), base), axis) for v in face.Vertices()]
    if not projections:
        raise KernelError("圓柱面沒有端點，無法決定螺紋範圍")
    lo, hi = min(projections), max(projections)
    external = _is_external(face, base, axis)
    start_high = True
    if start_edge is not None:
        centre = start_edge.Center()
        t = _dot(_sub((centre.x, centre.y, centre.z), base), axis)
        start_high = abs(t - hi) < abs(t - lo)
    elif reverse:
        start_high = False
    if start_edge is not None and reverse:
        start_high = not start_high
    start, direction = (hi, (-axis[0], -axis[1], -axis[2])) if start_high else (lo, axis)
    origin = (base[0] + axis[0] * start, base[1] + axis[1] * start, base[2] + axis[2] * start)
    return CylinderInfo(origin, direction, radius, hi - lo, external)


# ---------------------------------------------------------------------------
# tapered hole (pipe thread drill)
# ---------------------------------------------------------------------------


def tapered_hole_tool(origin: Vec3, direction: Vec3, *, diameter: float, depth: float, taper: float, lead: float = 1.0) -> cadquery.Shape:
    """Cone tool for a tapered hole: ``diameter`` at the face, ``taper`` (diameter change per length) towards the bottom."""
    unit = _unit(direction)
    start = (origin[0] - unit[0] * lead, origin[1] - unit[1] * lead, origin[2] - unit[2] * lead)
    r_top = diameter / 2.0 + lead * taper / 2.0
    r_bottom = max(diameter / 2.0 - depth * taper / 2.0, 0.05)
    return cadquery.Solid.makeCone(r_top, r_bottom, depth + lead, cadquery.Vector(*start), cadquery.Vector(*unit))


# ---------------------------------------------------------------------------
# modeled thread
# ---------------------------------------------------------------------------


def _profile(radius: float, pitch: float, *, internal: bool, add: bool) -> tuple[list[tuple[float, float]], float, float, float]:
    """Trapezoid (x = radius, y = axial) of the groove / ridge cross-section around the helix start.

    Returns ``(points, in-body area, depth, centroid radius)``. ``radius`` is the surface that is threaded: the
    cylinder of an external thread (major diameter, or minor diameter when ``add``) or the bore of an internal one.
    """
    depth = internal_depth(pitch) if internal else external_depth(pitch)
    if add:
        width = 0.875 * pitch if internal else 0.8333 * pitch  # tooth width on the surface
    else:
        width = 0.75 * pitch if internal else 0.875 * pitch  # groove width on the surface
    tip = max(width - 2.0 * depth * _TAN30, 0.02 * pitch)
    eps = 0.05 * pitch
    sign = 1.0 if (not add) != internal else -1.0  # +1: the profile opens outwards of the surface into the air side
    # +1 = base at radius + eps, tip at radius - depth ;  -1 = base at radius - eps, tip at radius + depth
    base_half = width / 2.0 + eps * _TAN30
    x_base = radius + sign * eps
    x_tip = radius - sign * depth
    points = [(x_tip, -tip / 2.0), (x_tip, tip / 2.0), (x_base, base_half), (x_base, -base_half)]
    area = (width + tip) / 2.0 * depth
    offset = depth * (width + 2.0 * tip) / (3.0 * (width + tip))  # centroid distance from the surface side
    centroid = radius - sign * offset
    return points, area, depth, centroid


def expected_thread_volume(radius: float, pitch: float, length: float, *, internal: bool, add: bool) -> float:
    """Analytic volume of the thread groove / ridge over ``length`` (mm^3)."""
    _, area, _, centroid = _profile(radius, pitch, internal=internal, add=add)
    return area * 2.0 * math.pi * centroid * (length / pitch)


def thread_solid(
    radius: float,
    pitch: float,
    length: float,
    *,
    internal: bool,
    add: bool,
    left_hand: bool = False,
    run_in: float = 0.0,
    run_out: float = 0.0,
    phase: float = 60.0,
) -> cadquery.Shape:
    """The helical groove (or ridge when ``add``) in local coordinates: axis +Z, thread from z = 0 to ``length``.

    ``run_in`` / ``run_out`` extend the helix beyond both ends (grooves that run out of the body).
    """
    points, _, _, _ = _profile(radius, pitch, internal=internal, add=add)
    half = max(abs(p[1]) for p in points)
    z0 = -run_in if run_in > 0 else half
    z1 = length + run_out if run_out > 0 else length - half
    height = z1 - z0
    if height < pitch * 0.25:
        raise KernelError(f"螺紋長度 {length:g} mm 太短（至少約 {pitch:g} mm）")
    helix = cadquery.Wire.makeHelix(pitch, height, radius, center=cadquery.Vector(0, 0, z0), lefthand=left_hand)
    profile = cadquery.Workplane("XZ").polyline([(x, z + z0) for x, z in points]).close()
    try:
        solid = profile.sweep(cadquery.Workplane(obj=helix), isFrenet=True).val()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"螺旋掃出失敗：{exc}") from None
    if not solid.isValid():
        raise KernelError("螺旋掃出的結果無效")
    if phase:
        solid = solid.rotate(cadquery.Vector(0, 0, 0), cadquery.Vector(0, 0, 1), phase)
    return solid


def _place(solid: cadquery.Shape, origin: Vec3, direction: Vec3) -> cadquery.Shape:
    unit = _unit(direction)
    helper = (1.0, 0.0, 0.0) if abs(unit[0]) < 0.9 else (0.0, 1.0, 0.0)
    x_dir = _unit(
        (
            helper[1] * unit[2] - helper[2] * unit[1],
            helper[2] * unit[0] - helper[0] * unit[2],
            helper[0] * unit[1] - helper[1] * unit[0],
        )
    )
    plane = cadquery.Plane(origin=origin, xDir=x_dir, normal=unit)
    return solid.transformShape(plane.rG)


def apply_thread(
    shape: cadquery.Shape,
    *,
    origin: Vec3,
    direction: Vec3,
    radius: float,
    pitch: float,
    length: float,
    internal: bool,
    add: bool,
    left_hand: bool = False,
    through: bool = False,
) -> cadquery.Shape:
    """Cut the helical groove of a thread into ``shape`` (or fuse its ridge when ``add``).

    ``origin`` is the centre of the end circle where the thread starts, ``direction`` points along the thread
    into the material / along the cylinder, ``radius`` is the radius of the threaded surface. ``through`` lets the
    groove run out of the far end.
    """
    before = shape.Volume()
    solid_count = len(shape.Solids())
    expected = expected_thread_volume(radius, pitch, length, internal=internal, add=add)
    one_turn = expected_thread_volume(radius, pitch, pitch, internal=internal, add=add)
    run_in = 0.0 if add else pitch * 1.2
    run_out = 0.0 if (add or not through) else pitch * 1.2
    last = "未知原因"
    phases = _PHASES[7:] + _PHASES[:7] if (through and not add) else _PHASES
    for phase in phases:
        try:
            local = thread_solid(
                radius, pitch, length, internal=internal, add=add, left_hand=left_hand, run_in=run_in, run_out=run_out, phase=phase
            )
        except KernelError as exc:
            last = str(exc)
            continue
        tool = _place(local, origin, direction)
        try:
            result = shape.fuse(tool, tol=_FUZZY) if add else shape.cut(tool, tol=_FUZZY)
        except Exception as exc:  # noqa: BLE001
            last = f"布林運算失敗（{type(exc).__name__}）"
            continue
        if not result.isValid() or len(result.Solids()) != solid_count:
            last = "布林運算的結果無效"
            continue
        change = result.Volume() - before if add else before - result.Volume()
        if abs(change - expected) > 0.35 * expected + 1.5 * one_turn:
            last = f"螺紋體積 {change:.2f} mm³ 與預期的 {expected:.2f} mm³ 差太多"
            continue
        return result
    raise KernelError(f"螺紋建立失敗（{last}）；請試著改變螺紋長度或位置，或改用裝飾螺紋")
