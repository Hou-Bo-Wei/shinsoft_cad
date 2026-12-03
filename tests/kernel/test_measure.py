"""評估 (shincad.kernel.measure): mass properties and measurements of picked faces, edges and vertices."""

import math

import cadquery
import pytest

from shincad.kernel.errors import KernelError
from shincad.kernel.measure import mass_properties, measure
from shincad.kernel.primitives import make_box, make_cylinder


def _face(solid, axis: int, high: bool) -> cadquery.Face:
    faces = [f for f in solid.Faces() if f.geomType() == "PLANE"]
    key = lambda f: (f.Center().x, f.Center().y, f.Center().z)[axis]  # noqa: E731
    return max(faces, key=key) if high else min(faces, key=key)


def test_mass_properties_of_a_box():
    props = mass_properties(make_box(40, 30, 10))
    assert props.volume == pytest.approx(12000.0)
    assert props.area == pytest.approx(2 * (40 * 30 + 40 * 10 + 30 * 10))
    assert props.center == pytest.approx((20.0, 15.0, 5.0))


def test_mass_properties_of_a_cylinder_use_the_exact_volume():
    props = mass_properties(make_cylinder(5, 20))
    assert props.volume == pytest.approx(math.pi * 25 * 20, rel=1e-6)


def test_mass_properties_without_a_solid_is_refused():
    with pytest.raises(KernelError):
        mass_properties(None)


def test_one_planar_face_reports_its_area():
    box = make_box(40, 30, 10)
    result = measure([_face(box, 2, True)])
    assert result.lines[0][0] == "面積" and "1200.000 mm²" in result.lines[0][1]
    assert result.lines[1] == ("周長", "140.000 mm")  # Wave BD: the perimeter comes with the area


def test_a_cylindrical_face_and_a_circular_edge_report_radius_and_diameter():
    cyl = make_cylinder(5, 20)
    side = next(f for f in cyl.Faces() if f.geomType() == "CYLINDER")
    labels = dict(measure([side]).lines)
    assert labels["半徑"] == "5.000 mm" and labels["直徑"] == "10.000 mm"
    circle = next(e for e in cyl.Edges() if e.geomType() == "CIRCLE")
    labels = dict(measure([circle]).lines)
    assert labels["半徑"] == "5.000 mm" and labels["長度"] == f"{2 * math.pi * 5:.3f} mm"


def test_a_straight_edge_and_a_vertex():
    box = make_box(40, 30, 10)
    edge = max(box.Edges(), key=lambda e: e.Length())
    assert measure([edge]).lines[0] == ("長度", "40.000 mm")
    vertex = box.Vertices()[0]
    assert measure([vertex]).lines[0][0] == "點座標"


def test_two_parallel_faces_give_distance_components_and_zero_angle():
    box = make_box(40, 30, 10)
    result = dict(measure([_face(box, 2, True), _face(box, 2, False)]).lines)
    assert result["最短距離"] == "10.000 mm" and result["ΔZ"] == "10.000 mm"
    assert result["角度"] == "0.000°"


def test_two_perpendicular_faces_give_ninety_degrees():
    box = make_box(40, 30, 10)
    result = dict(measure([_face(box, 2, True), _face(box, 0, True)]).lines)
    assert result["角度"] == "90.000°" and result["最短距離"] == "0.000 mm"


def test_a_curved_pair_has_a_distance_but_no_angle():
    cyl = make_cylinder(5, 20)
    side = next(f for f in cyl.Faces() if f.geomType() == "CYLINDER")
    result = dict(measure([side, cyl.Vertices()[0]]).lines)
    assert "最短距離" in result and "角度" not in result


def test_invalid_selections_are_refused():
    box = make_box(1, 1, 1)
    with pytest.raises(KernelError):
        measure([])
    totals = dict(measure([box.Faces()[0], box.Faces()[1], box.Faces()[2]]).lines)  # Wave BD: three or more give totals
    assert totals["總面積"] == "3.000 mm²"
    with pytest.raises(KernelError):
        measure([box])
    assert "沒有" in str(pytest.raises(KernelError, mass_properties, None).value)
