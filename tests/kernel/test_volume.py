"""Volume measurement on B-spline trimmed faces (shincad.kernel.volume).

``Shape.Volume()`` (OCC's fixed Gauss rule) is off by up to 1e-3 of the
solid on such faces: a hole drilled into a cone reported a larger volume
after the cut than before.
"""

import math

import cadquery
import numpy as np
import pytest

from shincad.kernel.booleans import cut
from shincad.kernel.errors import KernelError
from shincad.kernel.extrude import intersection_volume
from shincad.kernel.inspect import shape_summary
from shincad.kernel.primitives import make_box, make_cylinder
from shincad.kernel.volume import measure_volume, volume

V = cadquery.Vector

_CONE_R1, _CONE_R2, _CONE_H = 100.0, 30.0, 150.0
_CONE_EXACT = math.pi * _CONE_H / 3 * (_CONE_R1**2 + _CONE_R1 * _CONE_R2 + _CONE_R2**2)


def _cone_and_oblique_drill():
    """Truncated cone and a thin oblique drill near the top (found by random probing)."""
    cone = cadquery.Solid.makeCone(_CONE_R1, _CONE_R2, _CONE_H)
    direction = V(-0.964702, 0.196382, 0.175455).normalized()
    centre = V(-16.6248, -51.9746, 99.362)
    drill = cadquery.Solid.makeCylinder(3.0102, 500.0, centre - direction * 250.0, direction)
    return cone, drill


def test_drilled_cone_reports_smaller_volume_after_cut():
    cone, drill = _cone_and_oblique_drill()
    result = cut(cone, drill, keep_small_solids=True)
    before = shape_summary(cone)["volume"]
    after = shape_summary(result)["volume"]
    # ~347 mm^3 are removed; Shape.Volume() reported +732 mm^3 instead
    assert after < before - 300.0


def test_drilled_cone_cut_and_overlap_add_up_to_exact_cone():
    cone, drill = _cone_and_oblique_drill()
    result = cut(cone, drill, keep_small_solids=True)
    total = shape_summary(result)["volume"] + intersection_volume(cone, drill)
    assert total == pytest.approx(_CONE_EXACT, rel=1e-8)


def _green_area(edge: cadquery.Edge) -> float:
    """Exact area inside a closed planar B-spline (Green's theorem per knot span)."""
    curve = edge._geomAdaptor()
    spline = curve.BSpline()
    knots = [spline.Knot(i) for i in range(1, spline.NbKnots() + 1)]
    xs, ws = np.polynomial.legendre.leggauss(20)
    total = 0.0
    for a, b in zip(knots[:-1], knots[1:]):
        for x, w in zip(xs, ws):
            u = 0.5 * (b - a) * x + 0.5 * (b + a)
            p, d = curve.Value(u), curve.DN(u, 1)
            total += 0.5 * (b - a) * w * 0.5 * (p.X() * d.Y() - p.Y() * d.X())
    return abs(total)


def _spline_prism(height: float = 7.0):
    radii = [8.2, 6.1, 9.7, 5.4, 9.9, 7.3, 6.6]
    points = [
        V(r * math.cos(2 * math.pi * i / len(radii)), r * math.sin(2 * math.pi * i / len(radii)), 0.0)
        for i, r in enumerate(radii)
    ]
    edge = cadquery.Edge.makeSpline(points, periodic=True)
    face = cadquery.Face.makeFromWires(cadquery.Wire.assembleEdges([edge]))
    prism = cadquery.Solid.extrudeLinear(face, V(0.0, 0.0, height))
    prism = prism.rotate(V(0, 0, 0), V(1, 2, 3), 37.0)
    return prism, _green_area(edge) * height


def test_spline_prism_volume_matches_exact():
    prism, exact = _spline_prism()
    assert abs(prism.Volume() / exact - 1.0) > 1e-5  # the defect being fixed
    assert shape_summary(prism)["volume"] == pytest.approx(exact, rel=1e-6)


def test_error_estimate_covers_true_error():
    prism, exact = _spline_prism()
    estimate = measure_volume(prism)
    assert abs(estimate.value - exact) <= estimate.error
    cone, drill = _cone_and_oblique_drill()
    parts = [measure_volume(cut(cone, drill, keep_small_solids=True)), measure_volume(cone.intersect(drill))]
    assert abs(sum(p.value for p in parts) - _CONE_EXACT) <= sum(p.error for p in parts)


@pytest.mark.parametrize(
    "shape, expected",
    [
        (make_box(10.0, 20.0, 30.0), 6000.0),
        (make_cylinder(2.0, 10.0), math.pi * 40.0),
        (cadquery.Solid.makeSphere(5.0, angleDegrees1=-90, angleDegrees2=90, angleDegrees3=360), 4 / 3 * math.pi * 125.0),
        (cadquery.Solid.makeCone(4.0, 0.0, 9.0), math.pi * 16.0 * 3.0),
    ],
    ids=["box", "cylinder", "sphere", "cone"],
)
def test_analytic_solids_are_exact(shape, expected):
    estimate = measure_volume(shape)
    assert estimate.value == pytest.approx(expected, rel=1e-12)
    assert estimate.error <= 1e-11 * expected


def test_cross_drilled_cylinder_matches_exact():
    # cylinder r=10 h=20 with a full-length r=6 cross hole: B-spline edges
    body = cadquery.Solid.makeCylinder(10.0, 20.0).cut(
        cadquery.Solid.makeCylinder(6.0, 40.0, V(-20.0, 0.0, 10.0), V(1.0, 0.0, 0.0))
    )
    xs, ws = np.polynomial.legendre.leggauss(200)
    theta = xs * math.pi / 2
    removed = (math.pi / 2) * float(np.sum(ws * 4 * 36 * np.cos(theta) ** 2 * np.sqrt(100 - 36 * np.sin(theta) ** 2)))
    assert volume(body) == pytest.approx(math.pi * 100.0 * 20.0 - removed, rel=1e-8)


def test_empty_and_faceless_shapes_have_zero_volume():
    face = cadquery.Face.makePlane(1.0, 1.0)
    assert measure_volume(face).value == 0.0


def test_non_finite_integration_raises(monkeypatch):
    import shincad.kernel.volume as volume_module

    monkeypatch.setattr(volume_module, "_integrate", lambda shape: float("nan"))
    with pytest.raises(KernelError, match="體積計算失敗"):
        measure_volume(make_box(1.0, 2.0, 3.0))


def test_volume_is_cached_by_shape_identity(monkeypatch):
    import shincad.kernel.volume as volume_module

    box = make_box(3.0, 3.0, 3.0)
    assert volume(box) == pytest.approx(27.0)
    monkeypatch.setattr(volume_module, "_integrate", lambda shape: float("nan"))
    assert volume(box) == pytest.approx(27.0)
    with pytest.raises(KernelError):
        volume(box.translate((1.0, 0.0, 0.0)))
