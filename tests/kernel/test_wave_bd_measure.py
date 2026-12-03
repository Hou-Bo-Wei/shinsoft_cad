"""Wave BD: the 量測 engine behind the in-view graphics (measured points, X/Y/Z legs, normal distance, angle, projection)."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel.analysis_measure import PlaneItem, pair_distance
from shincad.kernel.errors import KernelError
from shincad.kernel.measure import measure
from shincad.kernel.measure_result import MeasureFormat, brief_text, measure_items
from shincad.kernel.primitives import make_box, make_cylinder


def _face(solid, axis: int, high: bool):
    faces = [f for f in solid.Faces() if f.geomType() == "PLANE"]
    key = lambda f: (f.Center().x, f.Center().y, f.Center().z)[axis]  # noqa: E731
    return max(faces, key=key) if high else min(faces, key=key)


def _roles(result):
    return [g.role for g in result.graphics]


def test_parallel_faces_give_a_distance_line_a_normal_distance_and_a_label():
    box = make_box(40, 30, 10)
    result = measure_items([_face(box, 2, True), _face(box, 2, False)])
    assert result.values["distance"] == pytest.approx(10.0)
    assert result.values["normal_distance"] == pytest.approx(10.0)
    assert result.values["angle"] == pytest.approx(0.0)
    main = next(g for g in result.graphics if g.kind == "segment" and g.role == "main")
    assert main.label == "距離 10.000 mm\n法向距離 10.000 mm"
    assert {a[2] for a in main.points} == {0.0, 10.0} and result.points is not None
    assert dict(result.lines)["法向距離"] == "10.000 mm"


def test_faces_offset_sideways_show_a_second_normal_segment():
    a = make_box(10, 10, 10)
    b = make_box(10, 10, 10).translate(cq.Vector(30, 0, 20))
    result = measure_items([_face(a, 2, True), _face(b, 2, False)])
    assert result.values["normal_distance"] == pytest.approx(10.0)
    assert result.values["distance"] == pytest.approx(math.hypot(20, 10))
    normal = [g for g in result.graphics if g.role == "normal"]
    assert len(normal) == 1 and normal[0].label.startswith("法向")


def test_non_parallel_faces_give_an_angle_and_an_arc():
    box = make_box(40, 30, 10)
    result = measure_items([_face(box, 2, True), _face(box, 0, True)])
    assert result.values["angle"] == pytest.approx(90.0)
    assert "normal_distance" not in result.values
    arc = [g for g in result.graphics if g.role == "angle"]
    assert len(arc) == 1 and arc[0].kind == "polyline" and arc[0].label == "角度 90.000°"


def test_xyz_legs_follow_the_measured_points_in_red_green_blue():
    posts = cq.Workplane().pushPoints([(0, 0), (30, 40)]).circle(5).extrude(20).val()
    a, b = [f for f in posts.Faces() if f.geomType() == "CYLINDER"]
    result = measure_items([a, b], "center")
    assert result.values["distance"] == pytest.approx(50.0)
    legs = {g.role: g for g in result.graphics if g.role in "xyz" and len(g.role) == 1}
    assert set(legs) == {"x", "y"}  # no Z leg: both axes are at the same height
    assert legs["x"].label == "ΔX 30.000 mm" and legs["y"].label == "ΔY 40.000 mm"
    # the legs chain from the first point to the second one
    assert legs["x"].points[1] == pytest.approx(legs["y"].points[0])
    assert legs["y"].points[1] == pytest.approx(result.points[1])


def test_circle_conditions_centre_min_max():
    posts = cq.Workplane().pushPoints([(0, 0), (30, 0)]).circle(5).extrude(20).val()
    circles = [e for e in posts.Edges() if e.geomType() == "CIRCLE" and abs(e.Center().z) < 1e-6]
    assert len(circles) == 2
    assert measure_items(circles, "center").values["distance"] == pytest.approx(30.0)
    assert measure_items(circles, "min").values["distance"] == pytest.approx(20.0, abs=1e-6)
    assert measure_items(circles, "max").values["distance"] == pytest.approx(40.0, abs=0.05)


def test_single_edge_face_vertex_graphics_and_labels():
    box = make_box(40, 30, 10)
    edge = max(box.Edges(), key=lambda e: e.Length())
    single = measure_items([edge])
    assert single.graphics[0].label == "長度 40.000 mm" and single.values["length"] == pytest.approx(40.0)
    face = measure_items([_face(box, 2, True)])
    label = next(g.label for g in face.graphics if g.label)
    assert "面積 1200.000 mm²" in label and "周長 140.000 mm" in label
    vertex = measure_items([box.Vertices()[0]])
    assert vertex.graphics[0].kind == "point" and vertex.graphics[0].label.startswith("X ")


def test_circle_edge_has_centre_diameter_and_length():
    cyl = make_cylinder(5, 20)
    circle = next(e for e in cyl.Edges() if e.geomType() == "CIRCLE")
    result = measure_items([circle])
    labels = [g.label for g in result.graphics]
    assert "Ø10.000 mm" in labels and any(l.startswith("周長 31.416") for l in labels) and any(l.startswith("中心 ") for l in labels)
    assert result.values["diameter"] == pytest.approx(10.0) and result.values["closed"] is True
    arc = cq.Edge.makeCircle(5, angle1=0, angle2=90)
    sweep = measure_items([arc])
    assert sweep.values["sweep"] == pytest.approx(90.0) and any(g.label.startswith("弧長") for g in sweep.graphics)


def test_cylinder_face_shows_diameter_and_axis():
    side = next(f for f in make_cylinder(5, 20).Faces() if f.geomType() == "CYLINDER")
    result = measure_items([side])
    assert any(g.role == "axis" for g in result.graphics)
    assert any(g.label == "Ø10.000 mm" for g in result.graphics)
    assert result.values["perimeter"] == pytest.approx(2 * math.pi * 5 * 2)  # the seam does not count
    assert result.values["axis_length"] == pytest.approx(20.0)


def test_projection_on_a_plane_gives_projected_and_normal_distance():
    a, b = cq.Vertex.makeVertex(0, 0, 0), cq.Vertex.makeVertex(30, 0, 40)
    result = measure_items([a, b], project=((0, 0, 0), (0, 0, 1)))
    assert result.values["distance"] == pytest.approx(50.0)
    assert result.values["projected"] == pytest.approx(30.0) and result.values["projection_normal"] == pytest.approx(40.0)
    assert any(g.role == "projected" and g.label == "投影距離 30.000 mm" for g in result.graphics)
    assert dict(result.lines)["投影距離"] == "30.000 mm"


def test_point_to_point_with_plain_points():
    result = measure_items([(0, 0, 0), (3, 4, 12)])
    assert result.values["distance"] == pytest.approx(13.0)
    assert "angle" not in result.values and "normal_distance" not in result.values
    assert result.lines[0] == ("距離", "13.000 mm")  # the arc condition means nothing between two points


def test_datum_plane_items():
    box = make_box(40, 30, 10)
    top_plane = PlaneItem((0, 0, 0), (0, 0, 1))
    point = measure_items([top_plane, cq.Vertex.makeVertex(5, 5, 7)])
    assert point.values["distance"] == pytest.approx(7.0) and point.values["normal_distance"] == pytest.approx(7.0)
    face = measure_items([_face(box, 2, True), top_plane])
    assert face.values["distance"] == pytest.approx(10.0) and face.values["angle"] == pytest.approx(0.0)
    side = measure_items([_face(box, 0, True), top_plane])
    assert side.values["distance"] == pytest.approx(0.0) and side.values["angle"] == pytest.approx(90.0)
    assert pair_distance(top_plane, PlaneItem((0, 0, 3), (0, 0, 1)))[0] == pytest.approx(3.0)


def test_edge_to_face_angle_is_the_line_to_plane_angle():
    box = make_box(40, 30, 10)
    vertical = next(e for e in box.Edges() if abs(e.tangentAt(0.5).z) > 0.99)
    assert measure_items([vertical, _face(box, 2, True)]).values["angle"] == pytest.approx(90.0)
    assert measure_items([vertical, _face(box, 0, True)]).values["angle"] == pytest.approx(0.0)


def test_units_and_precision_follow_the_format():
    fmt = MeasureFormat(length_factor=25.4, length_unit="in", decimals=2)
    box = make_box(40, 30, 10)
    result = measure_items([_face(box, 2, True), _face(box, 2, False)], fmt=fmt)
    assert dict(result.lines)["最短距離"] == "0.39 in"
    assert "0.39 in" in next(g.label for g in result.graphics if g.role == "main" and g.label)
    assert brief_text(_face(box, 2, True), fmt).startswith("面積 1.86 in²")


def test_three_or_more_items_give_totals_and_per_item_labels():
    box = make_box(40, 30, 10)
    faces = [_face(box, 2, True), _face(box, 2, False), _face(box, 0, True)]
    result = measure_items(faces)
    assert dict(result.lines)["總面積"] == "2700.000 mm²" and len(result.graphics) == 3
    edges = box.Edges()[:3]
    assert "總長度" in dict(measure_items(edges).lines)


def test_measure_text_stays_compatible_and_errors_are_refused():
    box = make_box(40, 30, 10)
    assert measure([_face(box, 2, True), _face(box, 2, False)]).lines[0] == ("最短距離", "10.000 mm")
    with pytest.raises(KernelError):
        measure_items([])
    with pytest.raises(KernelError):
        measure_items([box])
    with pytest.raises(KernelError):
        measure_items([(0, 0, 0), (1, 1, 1)], "nearest")
