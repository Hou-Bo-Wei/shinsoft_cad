"""Wrap planar sketch regions onto a cylindrical, conical or planar face (包覆) and project sketch curves onto faces (分割線).

A sketch region is described by plain 2D data (no sketch types), so this module stays below the sketch layer:
a *region* is a list of loops (the first is the outer boundary, the others are holes) and a *loop* is a list of
*pieces* ``(points, smooth)``: consecutive pieces share their end points, ``smooth`` pieces are sampled curves
(interpolated), the others straight segments.

The wrap is the usual developable mapping of SolidWorks: the sketch x direction becomes the arc length around
the cylinder and the sketch y direction the distance along its axis, so lengths and areas are kept on the
cylinder surface.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section, BRepAlgoAPI_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepFeat import BRepFeat_SplitShape
from OCP.BRepLib import BRepLib
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
from OCP.GCE2d import GCE2d_MakeSegment
from OCP.Geom import Geom_ConicalSurface, Geom_CylindricalSurface, Geom_Plane
from OCP.Geom2dAPI import Geom2dAPI_Interpolate
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Pnt2d
from OCP.ShapeFix import ShapeFix_Face
from OCP.TColgp import TColgp_HArray1OfPnt2d
from OCP.TopTools import TopTools_ListOfShape

from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume

__all__ = [
    "ConeMap",
    "CylinderMap",
    "Loop",
    "PlaneMap",
    "Region",
    "cylinder_map",
    "emboss",
    "wrap_map",
    "scribe",
    "split_faces_with_walls",
    "wrapped_faces",
]

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
Piece = tuple[list[Vec2], bool]
Loop = list[Piece]
Region = list[Loop]

_EPS = 1e-9
MODES = ("emboss", "deboss", "scribe")


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _scale(a: Vec3, k: float) -> Vec3:
    return (a[0] * k, a[1] * k, a[2] * k)


def _unit(a: Vec3) -> Vec3 | None:
    n = math.sqrt(_dot(a, a))
    return None if n < _EPS else (a[0] / n, a[1] / n, a[2] / n)


@dataclass(frozen=True)
class CylinderMap:
    """A cylinder and the linear map from sketch coordinates to its ``(u, v)`` parameters."""

    location: Vec3  # a point on the axis (v = 0)
    axis: Vec3  # unit, v grows along it
    x_dir: Vec3  # unit, u = 0
    y_dir: Vec3  # axis x x_dir
    radius: float
    sign: int  # +1: the face normal points away from the axis (an outside surface); -1: a bore
    u0: float
    v0: float
    # (u, v) = (u0 + (a*x + b*y) / R, v0 + c*x + d*y)
    a: float
    b: float
    c: float
    d: float

    def uv(self, p: Vec2) -> Vec2:
        return (self.u0 + (self.a * p[0] + self.b * p[1]) / self.radius, self.v0 + self.c * p[0] + self.d * p[1])

    def point(self, u: float, v: float, radius: float | None = None) -> Vec3:
        r = self.radius if radius is None else radius
        cu, su = math.cos(u), math.sin(u)
        return (
            self.location[0] + r * (cu * self.x_dir[0] + su * self.y_dir[0]) + v * self.axis[0],
            self.location[1] + r * (cu * self.x_dir[1] + su * self.y_dir[1]) + v * self.axis[1],
            self.location[2] + r * (cu * self.x_dir[2] + su * self.y_dir[2]) + v * self.axis[2],
        )

    def surface(self, radius: float | None = None) -> Geom_CylindricalSurface:
        r = self.radius if radius is None else radius
        ax = gp_Ax3(gp_Pnt(*self.location), gp_Dir(*self.axis), gp_Dir(*self.x_dir))
        return Geom_CylindricalSurface(ax, r)

    def width_limit(self) -> float:
        """Widest sketch extent along the circumference that still fits (the full circle)."""
        return 2.0 * math.pi * self.radius

    nonlinear = False

    def surface_at(self, d: float) -> Geom_CylindricalSurface:
        """The surface ``d`` mm along the (geometric, radial) normal from the face."""
        return self.surface(self.radius + d)

    def v_shift(self, d: float) -> float:
        return 0.0

    def check_offsets(self, *offsets: float) -> None:
        if any(self.radius + d <= 1e-6 for d in offsets):
            raise KernelError("包覆：深度超過圓柱半徑")

    def check_regions(self, regions: list["Region"]) -> None:
        us = [self.uv(p)[0] for region in regions for loop in region for points, _ in loop for p in points]
        if us and (max(us) - min(us)) * self.radius >= self.width_limit() - 1e-6:
            raise KernelError(
                f"包覆：圖形繞圓柱的寬度（{(max(us) - min(us)) * self.radius:.2f} mm）超過圓周 {self.width_limit():.2f} mm"
            )


@dataclass(frozen=True)
class ConeMap:
    """A cone (apex, widening ``axis``) and the developable map from sketch coordinates to its ``(u, v)``.

    ``u`` is the angle around the axis and ``v`` the distance from the apex along the generatrix. The sketch is
    laid onto the unrolled cone: lengths and angles are kept (the sketch origin sits at slant distance ``s0`` from
    the apex, at angle ``theta0``; sketch x/y are projected onto the circumferential/generatrix directions there).
    """

    apex: Vec3
    axis: Vec3  # unit, the direction in which the cone widens
    x_dir: Vec3  # unit, u = 0
    y_dir: Vec3  # axis x x_dir
    half_angle: float
    sign: int  # +1: the face normal agrees with the geometric normal (cos(a) r - sin(a) axis); -1: opposite
    theta0: float
    s0: float
    a: float  # tangential = a*x + b*y, along the generatrix = c*x + d*y
    b: float
    c: float
    d: float

    nonlinear = True

    def uv(self, p: Vec2) -> Vec2:
        s_along = self.s0 + self.c * p[0] + self.d * p[1]
        tang = self.a * p[0] + self.b * p[1]
        if s_along <= 1e-6:
            raise KernelError("包覆：圖形超出圓錐頂點，無法展開到圓錐面上（請縮小圖形或把草圖原點移離頂點）")
        phi = math.atan2(tang, s_along)
        return (self.theta0 + phi / math.sin(self.half_angle), math.hypot(s_along, tang))

    def point(self, u: float, v: float) -> Vec3:
        sa, ca = math.sin(self.half_angle), math.cos(self.half_angle)
        cu, su = math.cos(u), math.sin(u)
        return tuple(  # type: ignore[return-value]
            self.apex[i] + v * (sa * (cu * self.x_dir[i] + su * self.y_dir[i]) + ca * self.axis[i]) for i in range(3)
        )

    def surface_at(self, d: float) -> Geom_ConicalSurface:
        """The offset cone ``d`` mm along the geometric normal: the same cone with its apex moved by ``-d / sin(a)``."""
        apex = tuple(self.apex[i] - d / math.sin(self.half_angle) * self.axis[i] for i in range(3))
        return Geom_ConicalSurface(gp_Ax3(gp_Pnt(*apex), gp_Dir(*self.axis), gp_Dir(*self.x_dir)), self.half_angle, 0.0)

    def v_shift(self, d: float) -> float:
        """Added to ``v`` to get the parameter on the offset cone (it is measured from the moved apex)."""
        return d / math.tan(self.half_angle)

    def check_offsets(self, *offsets: float) -> None:
        return None

    def check_regions(self, regions: list["Region"]) -> None:
        us = [self.uv(p)[0] for region in regions for loop in region for points, _ in loop for p in points]
        if us and max(us) - min(us) >= 2.0 * math.pi - 1e-6:
            raise KernelError("包覆：圖形繞圓錐一圈以上，超過圓周")


@dataclass(frozen=True)
class PlaneMap:
    """A planar face: the sketch is projected onto it along the face normal (``(u, v)`` = coordinates in the plane)."""

    origin: Vec3
    normal: Vec3  # unit, pointing out of the material
    x_dir: Vec3
    y_dir: Vec3
    u0: float
    v0: float
    a: float
    b: float
    c: float
    d: float
    sign: int = 1

    nonlinear = False

    def uv(self, p: Vec2) -> Vec2:
        return (self.u0 + self.a * p[0] + self.b * p[1], self.v0 + self.c * p[0] + self.d * p[1])

    def surface_at(self, d: float) -> Geom_Plane:
        o = tuple(self.origin[i] + d * self.normal[i] for i in range(3))
        return Geom_Plane(gp_Ax3(gp_Pnt(*o), gp_Dir(*self.normal), gp_Dir(*self.x_dir)))

    def v_shift(self, d: float) -> float:
        return 0.0

    def check_offsets(self, *offsets: float) -> None:
        return None

    def check_regions(self, regions: list["Region"]) -> None:
        return None


def cylinder_map(
    face: cadquery.Face, origin: Vec3, x_dir: Vec3, y_dir: Vec3, *, flip: bool = False
) -> CylinderMap:
    """Frame of the cylindrical ``face`` and the wrap map of a sketch plane (origin and axes in world space).

    The sketch origin lands on the side of the cylinder it lies on (or the side its plane normal looks at when
    the origin is on the axis); ``flip`` takes the opposite side.
    """
    adaptor = BRepAdaptor_Surface(face.wrapped)
    if adaptor.GetType() != GeomAbs_Cylinder:
        raise KernelError("包覆只能用在圓柱面（選到的面不是圓柱面）")
    cylinder = adaptor.Cylinder()
    pos = cylinder.Position()
    loc = pos.Location()
    location = (loc.X(), loc.Y(), loc.Z())
    axis = pos.Direction()
    axis_v = (axis.X(), axis.Y(), axis.Z())
    xd = pos.XDirection()
    x_axis = (xd.X(), xd.Y(), xd.Z())
    y_axis = _cross(axis_v, x_axis)
    radius = cylinder.Radius()

    sx, sy = _unit(x_dir), _unit(y_dir)
    if sx is None or sy is None:
        raise KernelError("草圖平面的方向無效")
    normal = _cross(sx, sy)
    off = _sub(origin, location)
    radial = _sub(off, _scale(axis_v, _dot(off, axis_v)))
    r_hat = _unit(radial)
    if r_hat is None:
        r_hat = _unit(_sub(normal, _scale(axis_v, _dot(normal, axis_v))))
        if r_hat is None:
            raise KernelError("草圖平面垂直於圓柱的軸，無法包覆；請把草圖放在與軸平行的平面上")
    if flip:
        r_hat = _scale(r_hat, -1.0)
    u0 = math.atan2(_dot(r_hat, y_axis), _dot(r_hat, x_axis))
    t_hat = (
        -math.sin(u0) * x_axis[0] + math.cos(u0) * y_axis[0],
        -math.sin(u0) * x_axis[1] + math.cos(u0) * y_axis[1],
        -math.sin(u0) * x_axis[2] + math.cos(u0) * y_axis[2],
    )
    a, b = _dot(sx, t_hat), _dot(sy, t_hat)
    c, d = _dot(sx, axis_v), _dot(sy, axis_v)
    if abs(a * d - b * c) < 1e-6:
        raise KernelError("草圖平面與圓柱的軸向、圓周方向幾乎共線，無法包覆（請改用與軸平行的草圖平面）")
    # which way the material lies: the face normal against the radial direction at some point of the face
    try:
        centre = face.Center()
        normal_at = face.normalAt(centre)
        rel = _sub((centre.x, centre.y, centre.z), location)
        rad = _sub(rel, _scale(axis_v, _dot(rel, axis_v)))
        sign = 1 if _dot((normal_at.x, normal_at.y, normal_at.z), rad) >= 0.0 else -1
    except Exception:  # noqa: BLE001
        sign = 1
    v0 = _dot(off, axis_v)
    return CylinderMap(location, axis_v, x_axis, y_axis, radius, sign, u0, v0, a, b, c, d)


def _surface_sign(face: cadquery.Face, geom_normal) -> int:  # type: ignore[no-untyped-def]
    """+1 when the face's own (orientation-aware) normal agrees with the surface's geometric normal."""
    try:
        centre = face.Center()
        n = face.normalAt(centre)
        g = geom_normal((centre.x, centre.y, centre.z))
        return 1 if n.x * g[0] + n.y * g[1] + n.z * g[2] >= 0.0 else -1
    except Exception:  # noqa: BLE001
        return 1


def cone_map(face: cadquery.Face, origin: Vec3, x_dir: Vec3, y_dir: Vec3, *, flip: bool = False) -> ConeMap:
    """Wrap map onto a conical ``face`` (the sketch is developed onto the cone like a paper pattern)."""
    adaptor = BRepAdaptor_Surface(face.wrapped)
    if adaptor.GetType() != GeomAbs_Cone:
        raise KernelError("選到的面不是圓錐面")
    cone = adaptor.Cone()
    pos = cone.Position()
    loc = pos.Location()
    o = (loc.X(), loc.Y(), loc.Z())
    z = pos.Direction()
    axis = (z.X(), z.Y(), z.Z())
    xd = pos.XDirection()
    x_axis = (xd.X(), xd.Y(), xd.Z())
    alpha = cone.SemiAngle()
    ref_radius = cone.RefRadius()
    if abs(math.sin(alpha)) < 1e-9:
        raise KernelError("圓錐面的半頂角無效")
    v_apex = -ref_radius / math.sin(alpha)
    apex = tuple(o[i] + v_apex * math.cos(alpha) * axis[i] for i in range(3))
    if alpha < 0.0:  # the cone widens against the stored axis
        axis = _scale(axis, -1.0)
        alpha = -alpha
    y_axis = _cross(axis, x_axis)
    sx, sy = _unit(x_dir), _unit(y_dir)
    if sx is None or sy is None:
        raise KernelError("草圖平面的方向無效")
    normal = _cross(sx, sy)
    off = _sub(origin, apex)
    radial = _sub(off, _scale(axis, _dot(off, axis)))
    r_hat = _unit(radial)
    if r_hat is None:
        r_hat = _unit(_sub(normal, _scale(axis, _dot(normal, axis))))
        if r_hat is None:
            raise KernelError("草圖平面垂直於圓錐的軸，無法包覆；請把草圖放在通過軸或與軸平行的平面上")
    if flip:
        r_hat = _scale(r_hat, -1.0)
    theta0 = math.atan2(_dot(r_hat, y_axis), _dot(r_hat, x_axis))
    sa, ca = math.sin(alpha), math.cos(alpha)
    r0 = (math.cos(theta0) * x_axis[0] + math.sin(theta0) * y_axis[0],
          math.cos(theta0) * x_axis[1] + math.sin(theta0) * y_axis[1],
          math.cos(theta0) * x_axis[2] + math.sin(theta0) * y_axis[2])
    t_hat = _cross(axis, r0)
    g_hat = tuple(sa * r0[i] + ca * axis[i] for i in range(3))
    s0 = _dot(off, g_hat)  # type: ignore[arg-type]
    if s0 <= 1e-6:
        raise KernelError("草圖原點落在圓錐頂點的另一側，無法包覆")
    # Isometric map: the generatrix' image in the sketch plane becomes the development's generatrix axis, the
    # circumferential axis is its perpendicular on the side the sketch sees the tangent.
    gx, gy = _dot(sx, g_hat), _dot(sy, g_hat)  # type: ignore[arg-type]
    tx, ty = _dot(sx, t_hat), _dot(sy, t_hat)
    gn = math.hypot(gx, gy)
    if gn < 1e-6 or math.hypot(tx, ty) < 1e-6:
        raise KernelError("草圖平面與圓錐面的母線、圓周方向幾乎共線，無法包覆")
    c, d = gx / gn, gy / gn
    a, b = -d, c
    if a * tx + b * ty < 0.0:
        a, b = d, -c

    def geom_normal(p: Vec3) -> Vec3:
        rel = _sub(p, apex)
        rad = _unit(_sub(rel, _scale(axis, _dot(rel, axis)))) or r0
        return tuple(ca * rad[i] - sa * axis[i] for i in range(3))  # type: ignore[return-value]

    return ConeMap(apex, axis, x_axis, y_axis, alpha, _surface_sign(face, geom_normal), theta0, s0, a, b, c, d)


def plane_map(face: cadquery.Face, origin: Vec3, x_dir: Vec3, y_dir: Vec3) -> PlaneMap:
    """Wrap map onto a planar ``face``: an orthogonal projection of the sketch along the face normal."""
    adaptor = BRepAdaptor_Surface(face.wrapped)
    if adaptor.GetType() != GeomAbs_Plane:
        raise KernelError("選到的面不是平面")
    centre = face.Center()
    n = face.normalAt(centre)
    normal = _unit((n.x, n.y, n.z))
    if normal is None:
        raise KernelError("平面的法向無效")
    p0 = (centre.x, centre.y, centre.z)
    pos = adaptor.Plane().Position()
    xd = pos.XDirection()
    px = (xd.X(), xd.Y(), xd.Z())
    px = _unit(_sub(px, _scale(normal, _dot(px, normal))))
    if px is None:
        raise KernelError("平面的方向無效")
    py = _cross(normal, px)
    sx, sy = _unit(x_dir), _unit(y_dir)
    if sx is None or sy is None:
        raise KernelError("草圖平面的方向無效")
    off = _sub(origin, p0)
    a, b, c, d = _dot(sx, px), _dot(sy, px), _dot(sx, py), _dot(sy, py)
    if abs(a * d - b * c) < 1e-6:
        raise KernelError("草圖平面與所選平面垂直，投影後沒有面積；請把草圖放在與該平面平行的位置")
    return PlaneMap(p0, normal, px, py, _dot(off, px), _dot(off, py), a, b, c, d)


def wrap_map(face: cadquery.Face, origin: Vec3, x_dir: Vec3, y_dir: Vec3, *, flip: bool = False):  # type: ignore[no-untyped-def]
    """The wrap map of ``face`` (cylinder, cone or plane) for a sketch plane given by origin and axes."""
    kind = BRepAdaptor_Surface(face.wrapped).GetType()
    if kind == GeomAbs_Cylinder:
        return cylinder_map(face, origin, x_dir, y_dir, flip=flip)
    if kind == GeomAbs_Cone:
        return cone_map(face, origin, x_dir, y_dir, flip=flip)
    if kind == GeomAbs_Plane:
        return plane_map(face, origin, x_dir, y_dir)
    raise KernelError("包覆只能用在圓柱面、圓錐面與平面（選到的面不是這三種）")


# -- building faces on the cylinder ---------------------------------------------------------------------


def _interpolated(uv: list[Vec2], periodic: bool):  # type: ignore[no-untyped-def]
    """A 2D B-spline through the points (``periodic``: a closed curve whose last point repeats the first)."""
    pts = uv[:-1] if periodic else uv
    arr = TColgp_HArray1OfPnt2d(1, len(pts))
    for i, (u, v) in enumerate(pts, start=1):
        arr.SetValue(i, gp_Pnt2d(u, v))
    interp = Geom2dAPI_Interpolate(arr, periodic, 1e-7)
    interp.Perform()
    if not interp.IsDone():
        raise KernelError("包覆：曲線無法對應到圓柱面")
    return interp.Curve()


#: Sketch-space spacing of the points a straight piece is sampled at when the map is not linear.
_NONLINEAR_STEP = 1.0


def _densified(points: list[Vec2]) -> list[Vec2]:
    out: list[Vec2] = [points[0]]
    for p, q in zip(points, points[1:]):
        n = max(6, min(120, int(math.ceil(math.dist(p, q) / _NONLINEAR_STEP))))
        out.extend((p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n) for k in range(1, n + 1))
    return out


def _loop_wire(cmap, surface, loop: Loop, dv: float):  # type: ignore[no-untyped-def]
    maker = BRepBuilderAPI_MakeWire()
    for points, smooth in loop:
        if cmap.nonlinear and not smooth:
            points, smooth = _densified(points), True
        uv = [cmap.uv(p) for p in points]
        if dv:
            uv = [(u, v + dv) for u, v in uv]
        closed = math.dist(uv[0], uv[-1]) < _EPS
        if smooth and len(uv) > 3:
            curve = _interpolated(uv, closed)
        elif closed:
            continue
        else:
            curve = GCE2d_MakeSegment(gp_Pnt2d(*uv[0]), gp_Pnt2d(*uv[-1])).Value()
        maker.Add(BRepBuilderAPI_MakeEdge(curve, surface).Edge())
    if not maker.IsDone():
        raise KernelError("包覆：輪廓無法連成封閉的線圈")
    return maker.Wire()


def _region_face(cmap, region: Region, d: float) -> cadquery.Face:  # type: ignore[no-untyped-def]
    surface = cmap.surface_at(d)
    dv = cmap.v_shift(d)
    wires = [_loop_wire(cmap, surface, loop, dv) for loop in region]
    maker = BRepBuilderAPI_MakeFace(surface, wires[0], True)
    for hole in wires[1:]:
        maker.Add(hole)
    face = maker.Face()
    BRepLib.BuildCurves3d_s(face)
    fixer = ShapeFix_Face(face)
    fixer.Perform()
    fixed = cadquery.Face(fixer.Face())
    if not fixed.isValid() or fixed.Area() < 1e-9:
        raise KernelError("包覆：輪廓對應到曲面後無效（太大、自相交，或跨過太多圈）")
    return fixed


def wrapped_faces(cmap, regions: list[Region], offset: float = 0.0) -> list[cadquery.Face]:  # type: ignore[no-untyped-def]
    """The regions as faces lying on the wrapped surface (moved ``offset`` mm along its geometric normal)."""
    if not regions:
        raise KernelError("包覆：草圖沒有可用的輪廓")
    cmap.check_regions(regions)
    return [_region_face(cmap, region, offset) for region in regions]


def _positive_solid(shape: cadquery.Shape) -> cadquery.Shape:
    solids = shape.Solids()
    if not solids:
        raise KernelError("包覆：加厚後沒有實體")
    solid = solids[0] if len(solids) == 1 else cadquery.Compound.makeCompound(solids)
    if solid.Volume() < 0.0:
        solid = cadquery.Shape.cast(solid.wrapped.Reversed())
    return solid


def _tool_solids(cmap, regions: list[Region], depth: float, add: bool) -> list[cadquery.Shape]:  # type: ignore[no-untyped-def]
    """Solids filling the shell of thickness ``depth`` over each region (they start a little inside the body).

    The overlap with the body avoids coincident-face booleans: an emboss tool starts below the surface and ends
    ``depth`` above it, a deboss tool starts above and ends ``depth`` below.
    """
    margin = min(0.5, 0.5 * depth)
    sign = cmap.sign
    if add:
        start = -sign * margin  # inside the material
        offset = sign * (depth + margin)
    else:
        start = sign * margin  # outside the material
        offset = -sign * (depth + margin)
    cmap.check_offsets(start, start + offset)
    tools: list[cadquery.Shape] = []
    for face in wrapped_faces(cmap, regions, start):
        thick = BRepOffsetAPI_MakeThickSolid()
        thick.MakeThickSolidBySimple(face.wrapped, offset)
        thick.Build()
        if not thick.IsDone():
            raise KernelError("包覆：無法把輪廓加厚成實體")
        tools.append(_positive_solid(cadquery.Shape.cast(thick.Shape())))
    return tools


def emboss(shape: cadquery.Shape, cmap: CylinderMap, regions: list[Region], depth: float, add: bool) -> cadquery.Shape:
    """Add (浮凸) or cut (刻蝕) the wrapped regions, ``depth`` mm high or deep, on ``shape``."""
    if not depth > 0.0:
        raise KernelError("包覆：深度必須大於 0")
    cmap.check_regions(regions)
    result = shape
    before = measure_volume(shape).value
    for tool in _tool_solids(cmap, regions, depth, add):
        result = fuse(result, tool, keep_small_solids=True) if add else cut(result, tool, keep_small_solids=True)
    after = measure_volume(result).value
    floating = add and len(result.Solids()) > len(shape.Solids())
    if floating or ((after <= before) if add else (after >= before)):
        raise KernelError("包覆：圖形沒有碰到所選的圓柱面，實體沒有改變（請檢查草圖位置與圓柱面）")
    return result


def scribe(shape: cadquery.Shape, cmap: CylinderMap, regions: list[Region]) -> cadquery.Shape:
    """Imprint the wrapped regions on the cylindrical face (刻畫): the face is split along their outlines."""
    faces = wrapped_faces(cmap, regions)
    splitter = BRepAlgoAPI_Splitter()
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(shape.wrapped)
    for face in faces:
        tools.Append(face.wrapped)
    splitter.SetArguments(arguments)
    splitter.SetTools(tools)
    splitter.Build()
    if not splitter.IsDone():
        raise KernelError("包覆：刻畫失敗")
    result = cadquery.Shape.cast(splitter.Shape())
    if len(result.Faces()) <= len(shape.Faces()):
        raise KernelError("包覆：圖形沒有碰到所選的圓柱面，沒有刻出任何線")
    return result


# -- split line ---------------------------------------------------------------------------------------


def split_faces_with_walls(
    shape: cadquery.Shape, walls: cadquery.Shape, faces: list[cadquery.Face] | None = None
) -> cadquery.Shape:
    """Split the faces of ``shape`` along where the ``walls`` (faces extruded from a sketch) cut them.

    ``faces`` limits the split to those faces (``None``: every face the walls cross). The solid itself stays
    one piece with the same volume; only its faces get more edges.
    """
    splitter = BRepFeat_SplitShape(shape.wrapped)
    count = 0
    for face in faces if faces is not None else shape.Faces():
        section = BRepAlgoAPI_Section(face.wrapped, walls.wrapped)
        section.ComputePCurveOn1(True)
        section.Approximation(True)
        section.Build()
        if not section.IsDone():
            continue
        for edge in cadquery.Shape.cast(section.Shape()).Edges():
            splitter.Add(edge.wrapped, face.wrapped)
            count += 1
    if count == 0:
        raise KernelError("分割線：草圖投影沒有碰到任何面")
    splitter.Build()
    if not splitter.IsDone():
        raise KernelError("分割線：分割失敗")
    result = cadquery.Shape.cast(splitter.Shape())
    if not result.isValid():
        raise KernelError("分割線：分割後的實體無效")
    if len(result.Faces()) <= len(shape.Faces()):
        raise KernelError("分割線：草圖投影沒有把任何面切開（線要完整穿過面或圍成封閉區域）")
    return result
