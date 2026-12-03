"""Whole-body deformations: scale (比例縮放) and flex bend (彎曲).

Scaling is exact (a similarity transform keeps planes, cylinders... as they are; unequal factors turn the faces
into B-spline surfaces). The bend converts the body to NURBS, refines the control nets inside the bent zone and
moves every control point with the bend map, so the result is a valid solid whose geometry follows the exact bend
to well under 0.1 % of the zone's length (a flat face becomes a curved B-spline surface; the topology and
the pcurves of the faces are unchanged).
"""

from __future__ import annotations

import math

import cadquery
import numpy as np
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform, BRepBuilderAPI_NurbsConvert, BRepBuilderAPI_Transform
from OCP.gp import gp_GTrsf, gp_Mat, gp_Pnt, gp_Trsf, gp_XYZ
from OCP.ShapeFix import ShapeFix_Shape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape

from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume

__all__ = ["AXES", "bend_shape", "scale_shape"]

Vec3 = tuple[float, float, float]
AXES = ("x", "y", "z")
_MAX_SCALE = 1e4
_MIN_SCALE = 1e-4
#: Target spacing of control points in the bent zone, in mm of the zone's length (min/max divisions per face edge).
_MIN_DIVISIONS = 6
_MAX_DIVISIONS = 120
_DIVISION_MM = 1.0


# -- scale ---------------------------------------------------------------------------------------------------


def scale_shape(
    shape: cadquery.Shape,
    factors: Vec3,
    center: Vec3,
    axes: tuple[Vec3, Vec3, Vec3] | None = None,
) -> cadquery.Shape:
    """Scale ``shape`` by ``factors`` along x, y, z about ``center`` (one factor for all three = uniform).

    ``axes`` = three orthonormal directions of a coordinate system at ``center``: the factors then apply along
    those directions instead of the global axes (only matters for non-uniform factors). This is the one scaling
    routine shared by the ``scale`` and ``shrink`` features.
    """
    for f in factors:
        if not math.isfinite(f) or not _MIN_SCALE <= f <= _MAX_SCALE:
            raise KernelError(f"縮放比例必須在 {_MIN_SCALE:g} 到 {_MAX_SCALE:g} 之間，目前為 {f!r}")
    if max(factors) - min(factors) < 1e-12:
        trsf = gp_Trsf()
        trsf.SetScale(gp_Pnt(*center), factors[0])
        builder = BRepBuilderAPI_Transform(shape.wrapped, trsf, True)
        builder.Build()
        result = cadquery.Shape.cast(builder.Shape())
    else:
        # x' = A (x - c) + c with A = R diag(f) R^T  (R's columns = the coordinate system's axes)
        rot = np.eye(3) if axes is None else np.array(axes, dtype=float).T
        a = rot @ np.diag([float(f) for f in factors]) @ rot.T
        gt = gp_GTrsf()
        gt.SetVectorialPart(gp_Mat(*[float(a[i, j]) for i in range(3) for j in range(3)]))
        c = np.array(center, dtype=float)
        gt.SetTranslationPart(gp_XYZ(*[float(v) for v in (c - a @ c)]))
        builder = BRepBuilderAPI_GTransform(shape.wrapped, gt, True)
        builder.Build()
        if not builder.IsDone():
            raise KernelError("非等比縮放失敗")
        result = cadquery.Shape.cast(builder.Shape())
    if not result.isValid():
        raise KernelError("縮放後的實體無效")
    return result


# -- bend ----------------------------------------------------------------------------------------------------------


class _Bend:
    """The map of a bend about an axis parallel to the third axis: lengths along ``s`` between ``s1`` and ``s2`` curve toward +h."""

    def __init__(self, axis: int, bend: int, s1: float, s2: float, h0: float, angle: float) -> None:
        self.s_idx, self.h_idx = axis, bend
        self.sign = 1.0 if angle > 0.0 else -1.0
        self.alpha = abs(math.radians(angle))
        self.s1, self.s2, self.h0 = s1, s2, h0
        self.rho = (s2 - s1) / self.alpha

    def __call__(self, p: Vec3) -> Vec3:
        s, h = p[self.s_idx], p[self.h_idx]
        ht = self.sign * (h - self.h0)  # the bend always goes toward +ht
        if s <= self.s1:
            s2, h2 = s, ht
        else:
            phi = min(s - self.s1, self.s2 - self.s1) / self.rho
            r = self.rho - ht
            s2 = self.s1 + r * math.sin(phi)
            h2 = self.rho - r * math.cos(phi)
            if s > self.s2:
                tail = s - self.s2
                s2 += tail * math.cos(phi)
                h2 += tail * math.sin(phi)
        out = list(p)
        out[self.s_idx] = s2
        out[self.h_idx] = self.h0 + self.sign * h2
        return (out[0], out[1], out[2])

    def inside(self, lo: float, hi: float) -> bool:
        """Does the span ``[lo, hi]`` along the axis reach into the bent zone (so it needs a finer net)?"""
        return hi > self.s1 and lo < self.s2


def _divisions(length: float) -> int:
    return max(_MIN_DIVISIONS, min(_MAX_DIVISIONS, int(math.ceil(length / _DIVISION_MM))))


def _extent(points: list[Vec3], idx: int) -> tuple[float, float]:
    values = [p[idx] for p in points]
    return min(values), max(values)


def _move_poles(poles: list[tuple[int, int | None, gp_Pnt]], setter, tr, inv, bend: _Bend) -> None:  # type: ignore[no-untyped-def]
    for i, j, pole in poles:
        w = pole.Transformed(tr)
        q = gp_Pnt(*bend((w.X(), w.Y(), w.Z()))).Transformed(inv)
        setter(i, q) if j is None else setter(i, j, q)


def _radius_check(box, h_idx: int, start: float, end: float, neutral: float, angle: float) -> str:  # type: ignore[no-untyped-def]
    """Raise when the material would reach through the bend centre; otherwise return a hint for later failures."""
    lo, hi = (box.xmin, box.ymin, box.zmin)[h_idx], (box.xmax, box.ymax, box.zmax)[h_idx]
    alpha = math.radians(abs(angle))
    radius = (end - start) / alpha
    inner = (hi - neutral) if angle > 0 else (neutral - lo)  # material on the side the part curls toward
    thickness = hi - lo
    min_length = alpha * max(inner, 0.0)
    detail = (
        f"彎曲半徑（區域長度 {end - start:.2f} mm ÷ 角度 {abs(angle):g}° ＝ {radius:.2f} mm）"
        f"{'小於' if radius <= inner else '太接近'}材料從中性層往彎曲內側的厚度 {max(inner, 0.0):.2f} mm（零件在彎曲方向總厚 {thickness:.2f} mm）"
    )
    fix = f"請把彎曲區域加長到至少 {min_length * 1.1 + 0.01:.2f} mm、減小彎曲角度，或把中性層移到彎曲內側以外"
    if inner > 0.0 and radius <= inner * 1.0000001:
        raise KernelError(f"{detail}，材料會穿過彎曲中心而自相交。{fix}")
    if inner > 0.0 and radius < 1.2 * inner:
        return f"{detail}。{fix}"
    return f"（彎曲半徑 {radius:.2f} mm，零件厚度 {thickness:.2f} mm；若失敗請加長彎曲區域或減小角度）"


def bend_shape(shape: cadquery.Shape, axis: str, bend_axis: str, start: float, end: float, angle: float, neutral: float) -> cadquery.Shape:
    """Bend ``shape`` between the planes ``axis = start`` and ``axis = end`` by ``angle`` degrees toward ``bend_axis``.

    The part before ``start`` stays, the part after ``end`` is carried along rigidly. ``neutral`` is the coordinate
    on ``bend_axis`` whose fibre keeps its length (the others stretch or shorten).
    """
    if axis not in AXES or bend_axis not in AXES or axis == bend_axis:
        raise KernelError("彎曲的長度軸與彎曲方向必須是兩條不同的座標軸")
    if not end > start:
        raise KernelError("彎曲區域的終點必須大於起點")
    if not 0.0 < abs(angle) <= 270.0:
        raise KernelError("彎曲角度的絕對值必須大於 0 且不超過 270°")
    s_idx, h_idx = AXES.index(axis), AXES.index(bend_axis)
    mapping = _Bend(s_idx, h_idx, start, end, neutral, angle)
    before = measure_volume(shape).value
    box = shape.BoundingBox()
    hint = _radius_check(box, h_idx, start, end, neutral, angle)
    reach = max(box.DiagonalLength, 1.0)
    converted = BRepBuilderAPI_NurbsConvert(shape.wrapped, True)
    converted.Build()
    moved = converted.Shape()
    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(moved, TopAbs_FACE, faces)
    for index in range(1, faces.Extent() + 1):
        face = TopoDS.Face_s(faces.FindKey(index))
        loc = TopLoc_Location()
        surface = BRep_Tool.Surface_s(face, loc)
        if surface is None or not hasattr(surface, "InsertUKnot"):
            raise KernelError("彎曲：無法把面轉成 B 雲形面")
        tr = loc.Transformation()
        inv = tr.Inverted()
        world = [
            (lambda w: (w.X(), w.Y(), w.Z()))(surface.Pole(a, b).Transformed(tr))
            for a in range(1, surface.NbUPoles() + 1)
            for b in range(1, surface.NbVPoles() + 1)
        ]
        lo, hi = _extent(world, s_idx)
        if mapping.inside(lo, hi):
            u0, u1, v0, v1 = surface.Bounds()
            nu_poles, nv_poles = surface.NbUPoles(), surface.NbVPoles()
            at = lambda a, b: world[(a - 1) * nv_poles + (b - 1)]  # noqa: E731
            nu = _divisions(max(math.dist(at(1, 1), at(nu_poles, 1)), math.dist(at(1, nv_poles), at(nu_poles, nv_poles))))
            nv = _divisions(max(math.dist(at(1, 1), at(1, nv_poles)), math.dist(at(nu_poles, 1), at(nu_poles, nv_poles))))
            for k in range(1, nu):
                surface.InsertUKnot(u0 + (u1 - u0) * k / nu, 1, 1e-9)
            for k in range(1, nv):
                surface.InsertVKnot(v0 + (v1 - v0) * k / nv, 1, 1e-9)
        for a in range(1, surface.NbUPoles() + 1):
            for b in range(1, surface.NbVPoles() + 1):
                w = surface.Pole(a, b).Transformed(tr)
                surface.SetPole(a, b, gp_Pnt(*mapping((w.X(), w.Y(), w.Z()))).Transformed(inv))
    edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(moved, TopAbs_EDGE, edges)
    for index in range(1, edges.Extent() + 1):
        edge = TopoDS.Edge_s(edges.FindKey(index))
        loc = TopLoc_Location()
        curve = BRep_Tool.Curve_s(edge, loc, 0.0, 1.0)
        if curve is None:
            continue  # a degenerated edge (the tip of a cone) has no 3D curve
        tr = loc.Transformation()
        inv = tr.Inverted()
        adaptor = BRepAdaptor_Curve(edge)
        first, last = adaptor.FirstParameter(), adaptor.LastParameter()
        world = [(lambda w: (w.X(), w.Y(), w.Z()))(curve.Pole(a).Transformed(tr)) for a in range(1, curve.NbPoles() + 1)]
        lo, hi = _extent(world, s_idx)
        if mapping.inside(lo, hi):
            n = _divisions(max(hi - lo, 1.0) * 1.5)
            for k in range(1, n):
                curve.InsertKnot(first + (last - first) * k / n, 1, 1e-9)
        for a in range(1, curve.NbPoles() + 1):
            w = curve.Pole(a).Transformed(tr)
            curve.SetPole(a, gp_Pnt(*mapping((w.X(), w.Y(), w.Z()))).Transformed(inv))
    vertices = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(moved, TopAbs_VERTEX, vertices)
    builder = BRep_Builder()
    tolerance = max(1e-4 * reach, 1e-3)
    for index in range(1, vertices.Extent() + 1):
        vertex = TopoDS.Vertex_s(vertices.FindKey(index))
        p = BRep_Tool.Pnt_s(vertex)
        q = gp_Pnt(*mapping((p.X(), p.Y(), p.Z()))).Transformed(vertex.Location().Transformation().Inverted())
        builder.UpdateVertex(vertex, q, tolerance)
    fixer = ShapeFix_Shape(moved)
    fixer.SetPrecision(tolerance)
    fixer.SetMaxTolerance(10.0 * tolerance)
    fixer.Perform()
    result = cadquery.Shape.cast(fixer.Shape())
    if not result.isValid() or not result.Solids():
        raise KernelError(f"彎曲後的實體無效。{hint}")
    after = measure_volume(result).value
    if abs(after - before) > 0.02 * before + 1e-6:
        raise KernelError(f"彎曲後的體積與原來相差太多。{hint}")
    return result
