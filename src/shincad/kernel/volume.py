"""Reliable volume measurement for kernel solids.

cadquery's ``Shape.Volume()`` calls OCC's default ``BRepGProp`` volume
integration, a fixed-order Gauss rule per face. That rule is exact for faces
bounded by analytic geometry (planes, cylinders, cones, spheres trimmed by
lines and circles) but under-resolved along B-spline curves and on B-spline
like surfaces: spline extrusions and lofts, and every face that a boolean
trims with an intersection curve (a hole drilled into a cone or a sphere).
The error reaches 1e-3 of the whole solid, more than a small cut removes, so
a cut can report a larger volume than its input.

OCC's adaptive mode (``Eps``) fixes the trimming-curve error: on plane,
cylinder, cone and sphere faces it matched exact references to 1e-9 or
better. On extrusion, revolution and B-spline surfaces it is silently wrong
(1e-2 while reporting 1e-16), so there a value is only accepted when two
methods agree: the adaptive value confirmed by the fixed rule on ever smaller
patches of the face, or two successive patch refinements that agree. The
remaining disagreement is returned as the error estimate.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass

import cadquery
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp, BRepGProp_Domain, BRepGProp_Face, BRepGProp_Vinert
from OCP.GeomAbs import (
    GeomAbs_Circle,
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Ellipse,
    GeomAbs_Line,
    GeomAbs_Plane,
    GeomAbs_Sphere,
)
from OCP.gp import gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.ShapeUpgrade import ShapeUpgrade_ShapeDivideArea, ShapeUpgrade_ShapeDivideClosed
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Face, TopoDS_Shape

from shincad.kernel.errors import KernelError

__all__ = ["VolumeEstimate", "measure_volume", "volume"]

_ANALYTIC_SURFACES = (GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere)
_ANALYTIC_CURVES = (GeomAbs_Line, GeomAbs_Circle, GeomAbs_Ellipse)
# relative error assumed for the adaptive rule on analytic surfaces (the
# exact-reference tests in tests/kernel/test_volume.py stay below 1e-9)
_ADAPTIVE_TRUST_REL = 1e-8
# patches per face side for each refinement level; 0 = only split closed faces
_LEVELS = (0, 2, 4, 8, 16)
_ADAPTIVE_EPS = 1e-9
# tolerances relative to the solid's volume
_AGREE_REL = 1e-6
_ROUNDING_REL = 1e-12


@dataclass(frozen=True)
class VolumeEstimate:
    """Total solid volume (mm^3) and an estimate of its absolute error."""

    value: float
    error: float


def _faces(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    """Faces of every solid, with the orientation they have inside the solid."""
    faces: list[TopoDS_Shape] = []
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    while solids.More():
        explorer = TopExp_Explorer(solids.Current(), TopAbs_FACE)
        while explorer.More():
            faces.append(explorer.Current())
            explorer.Next()
        solids.Next()
    return faces


def _has_analytic_surface(face: TopoDS_Face) -> bool:
    return BRepAdaptor_Surface(face, False).GetType() in _ANALYTIC_SURFACES


def _is_analytic(face_shape: TopoDS_Shape) -> bool:
    """Analytic surface trimmed only by lines, circles and ellipses."""
    face = TopoDS.Face_s(face_shape)
    if not _has_analytic_surface(face):
        return False
    explorer = TopExp_Explorer(face, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        if BRepAdaptor_Curve2d(edge, face).GetType() not in _ANALYTIC_CURVES:
            return False
        explorer.Next()
    return True


def _compound(shapes: list[TopoDS_Shape]) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _integrate(shape: TopoDS_Shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return float(props.Mass())


def _face_volume(face: TopoDS_Face, origin: gp_Pnt, adaptive: bool = False) -> float:
    """Signed volume of the cone from ``origin`` over ``face``.

    Contributions with one common origin add up to the solid's volume.
    """
    integrator = BRepGProp_Vinert()
    integrator.SetLocation(origin)
    surface = BRepGProp_Face(face, False)
    domain = BRepGProp_Domain(face)
    if adaptive:
        integrator.Perform(surface, domain, origin, _ADAPTIVE_EPS)
    else:
        integrator.Perform(surface, domain, origin)
    return float(integrator.Mass())


def _patches(face: TopoDS_Face, splits: int) -> list[TopoDS_Face]:
    closed = ShapeUpgrade_ShapeDivideClosed(face)
    closed.SetNbSplitPoints(1)
    closed.Perform()
    result = closed.Result()
    if splits > 1:
        area = ShapeUpgrade_ShapeDivideArea(result)
        area.SetSplittingByNumber(True)
        area.SetNumbersUVSplits(splits, splits)
        area.Perform()
        result = area.Result()
    patches: list[TopoDS_Face] = []
    explorer = TopExp_Explorer(result, TopAbs_FACE)
    while explorer.More():
        patches.append(TopoDS.Face_s(explorer.Current()))
        explorer.Next()
    return patches


def _curved_face_volume(face: TopoDS_Face, origin: gp_Pnt, tolerance: float) -> tuple[float, float]:
    """(value, error) for a face the fixed Gauss rule may under-resolve."""
    adaptive = _face_volume(face, origin, adaptive=True)
    previous: float | None = None
    previous_count = 0
    value = adaptive
    error = math.inf
    for splits in _LEVELS:
        patches = _patches(face, splits)
        refined = sum(_face_volume(p, origin) for p in patches)
        if not math.isfinite(refined):
            break
        if math.isfinite(adaptive) and abs(refined - adaptive) <= tolerance:
            return adaptive, abs(refined - adaptive)
        # a level that did not split the face further proves nothing
        if len(patches) <= previous_count:
            continue
        if previous is not None:
            step = abs(refined - previous)
            # two quiet steps in a row: one can be a split that missed the
            # curve carrying the error (a small hole inside one patch)
            if step <= tolerance and error <= tolerance:
                return refined, max(step, error)
            error = step
        previous = refined
        previous_count = len(patches)
    if previous is None:
        return value, error
    # not converged: the adaptive value may be the right one
    value = previous
    gap = abs(value - adaptive) if math.isfinite(adaptive) else math.inf
    return value, max(error, gap) if math.isfinite(error) else gap


_cache = threading.local()
_CACHE_SIZE = 32


def measure_volume(shape: cadquery.Shape) -> VolumeEstimate:
    """Volume of all solids in ``shape`` with an estimated absolute error.

    Raises KernelError when the integration does not produce a finite value.
    The last few results of a thread are cached by shape identity (same
    TShape, location and orientation), since a boolean check measures the
    body that the previous feature's check already measured.
    """
    entries: list = getattr(_cache, "entries", None) or []
    _cache.entries = entries
    wrapped = shape.wrapped
    for index, (cached_shape, estimate) in enumerate(entries):
        if cached_shape.IsEqual(wrapped):
            entries.append(entries.pop(index))
            return estimate
    estimate = _measure(wrapped, shape)
    entries.append((wrapped, estimate))
    del entries[:-_CACHE_SIZE]
    return estimate


def _measure(wrapped: TopoDS_Shape, shape: cadquery.Shape) -> VolumeEstimate:
    faces = _faces(wrapped)
    if not faces:
        return VolumeEstimate(0.0, 0.0)
    try:
        analytic = [_is_analytic(face) for face in faces]
        first = _integrate(_compound(faces))
        if all(analytic):
            return _finite(VolumeEstimate(first, _ROUNDING_REL * abs(first)))
        box = shape.BoundingBox()
        origin = gp_Pnt(box.center.x, box.center.y, box.center.z)
        tolerance = _AGREE_REL * abs(first)
        value = 0.0
        error = _ROUNDING_REL * abs(first)
        for face_shape, is_analytic in zip(faces, analytic):
            face = TopoDS.Face_s(face_shape)
            if not is_analytic and _has_analytic_surface(face):
                value += _face_volume(face, origin, adaptive=True)
                error += _ADAPTIVE_TRUST_REL * abs(first)
            elif not is_analytic:
                face_value, face_error = _curved_face_volume(face, origin, tolerance)
                value += face_value
                error += face_error
            else:
                value += _face_volume(face, origin)
    except KernelError:
        raise
    except Exception as exc:
        raise KernelError(f"體積計算失敗：{exc}") from exc
    return _finite(VolumeEstimate(value, error))


def _finite(estimate: VolumeEstimate) -> VolumeEstimate:
    if not (math.isfinite(estimate.value) and math.isfinite(estimate.error)):
        raise KernelError(f"體積計算失敗：結果不是有限數值（{estimate.value!r}）")
    return estimate


def volume(shape: cadquery.Shape) -> float:
    """Total volume of all solids in ``shape`` (mm^3)."""
    return measure_volume(shape).value
