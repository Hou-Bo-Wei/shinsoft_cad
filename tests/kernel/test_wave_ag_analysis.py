"""Wave AG engines: draft / undercut / curvature / zebra / thickness analyses, geometry check, arc-condition measure,
section plane math. No Qt, no VTK."""

from __future__ import annotations

import math

import cadquery as cq
import numpy as np
import pytest

from shincad.kernel import analysis as an
from shincad.kernel.analysis_check import DEFAULT_TINY_EDGE, check_geometry
from shincad.kernel.analysis_measure import CONDITIONS, circle_center, pair_distance
from shincad.kernel.analysis_section import STANDARD_FRAMES, SectionPlane, offset_range
from shincad.kernel.errors import KernelError
from shincad.kernel.measure import measure

Z = (0.0, 0.0, 1.0)


def box(x=40, y=30, z=20):
    return cq.Workplane().box(x, y, z).val()


def tapered(degrees=5.0):
    return cq.Workplane().rect(40, 30).extrude(20, taper=degrees).val()


def face_with(shape, normal, tol=0.2):
    n = np.asarray(normal, dtype=float)
    for index, face in enumerate(shape.Faces()):
        got = face.normalAt(face.Center())
        if np.allclose([got.x, got.y, got.z], n, atol=tol):
            return index
    raise AssertionError(f"no face with normal {normal}")


# -- 拔模分析 ------------------------------------------------------------------------------------------------


def test_drafted_block_classes_top_positive_bottom_negative_sides_by_angle():
    shape = tapered(5.0)
    result = an.draft_analysis(shape, Z, 1.0)
    assert result.classes[face_with(shape, (0, 0, 1))] == "positive"
    assert result.classes[face_with(shape, (0, 0, -1))] == "negative"
    sides = [i for i in range(6) if i not in (face_with(shape, (0, 0, 1)), face_with(shape, (0, 0, -1)))]
    assert all(result.classes[i] == "positive" for i in sides)
    assert result.counts == {"positive": 5, "negative": 1, "requires": 0, "straddle": 0}
    # the side faces lean 5 degrees: draft 5
    assert all(result.min_draft[i] == pytest.approx(5.0, abs=0.05) for i in sides)


def test_a_stricter_angle_turns_the_drafted_sides_into_requires_draft():
    result = an.draft_analysis(tapered(5.0), Z, 10.0)
    assert result.counts["requires"] == 4 and result.counts["positive"] == 1


def test_vertical_walls_require_draft_and_reversing_the_direction_swaps_signs():
    shape = box()
    up = an.draft_analysis(shape, Z, 1.0)
    assert up.counts == {"positive": 1, "negative": 1, "requires": 4, "straddle": 0}
    down = an.draft_analysis(shape, (0, 0, -1), 1.0)
    assert down.classes[face_with(shape, (0, 0, 1))] == "negative"
    assert down.classes[face_with(shape, (0, 0, -1))] == "positive"
    assert "需要拔模 4" in up.summary()


def test_a_sphere_straddles_the_parting_plane():
    result = an.draft_analysis(cq.Workplane().sphere(10).val(), Z, 1.0)
    assert result.counts["straddle"] == 1


def test_draft_analysis_validates_input():
    with pytest.raises(KernelError):
        an.draft_analysis(box(), (0, 0, 0), 1.0)
    with pytest.raises(KernelError):
        an.draft_analysis(box(), Z, 95.0)


# -- 底切分析 ------------------------------------------------------------------------------------------------


def test_plain_block_has_no_undercut():
    shape = box()
    result = an.undercut_analysis(shape, Z)
    assert result.counts["undercut"] == 0
    assert result.classes[face_with(shape, (0, 0, 1))] == "direction1"
    assert result.classes[face_with(shape, (0, 0, -1))] == "direction2"


def test_a_cross_hole_is_an_undercut_for_a_vertical_pull():
    shape = cq.Workplane().box(40, 40, 40).faces(">X").workplane().hole(10).val()
    result = an.undercut_analysis(shape, Z)
    cylinder = [i for i, f in enumerate(shape.Faces()) if f.geomType() == "CYLINDER"][0]
    assert result.classes[cylinder] == "undercut"
    # pulled along the hole axis it opens freely
    along = an.undercut_analysis(shape, (1, 0, 0))
    assert along.classes[cylinder] != "undercut"


# -- 曲率 ---------------------------------------------------------------------------------------------------


def _values(fields, shape=None, geom=None):
    out = []
    for face, field in zip(shape.Faces(), fields):
        if geom is None or face.geomType() == geom:
            out.append(field.values[np.isfinite(field.values)])
    return np.concatenate(out)


def test_curvature_of_a_sphere_is_one_over_r_everywhere():
    sphere = cq.Workplane().sphere(10).val()
    for kind, expected in (("mean", 0.1), ("max", 0.1), ("min", 0.1), ("gaussian", 0.01)):
        values = _values(an.curvature_fields(sphere, kind), sphere)
        assert len(values) > 20
        assert np.allclose(values, expected, atol=1e-9), kind


def test_curvature_of_a_cylinder_and_the_sign_of_a_hole():
    cylinder = cq.Workplane().cylinder(30, 5).val()
    assert np.allclose(_values(an.curvature_fields(cylinder, "max"), cylinder, "CYLINDER"), 0.2)
    assert np.allclose(_values(an.curvature_fields(cylinder, "min"), cylinder, "CYLINDER"), 0.0, atol=1e-9)
    assert np.allclose(_values(an.curvature_fields(cylinder, "mean"), cylinder, "CYLINDER"), 0.1)
    hole = cq.Workplane().box(40, 40, 40).faces(">Z").workplane().hole(10).val()
    wall = _values(an.curvature_fields(hole, "mean"), hole, "CYLINDER")
    assert np.allclose(wall, -0.1)  # concave seen from outside the material
    plane = _values(an.curvature_fields(hole, "gaussian"), hole, "PLANE")
    assert np.allclose(plane, 0.0, atol=1e-12)


def test_unknown_curvature_kind_is_refused():
    with pytest.raises(KernelError):
        an.curvature_fields(box(), "nope")


# -- 斑馬紋 -------------------------------------------------------------------------------------------------


def test_zebra_coordinates_are_constant_on_a_plane_and_vary_on_a_curve():
    flat = np.tile([0.0, 0.0, 1.0], (5, 1))
    values = an.zebra_coordinates(flat, (0, 0, -1), (1, 0, 0), 12.0)
    assert np.allclose(values, values[0])
    angles = np.radians(np.linspace(-60, 60, 7))
    curved = np.column_stack([np.sin(angles), np.zeros(7), np.cos(angles)])
    varying = an.zebra_coordinates(curved, (0, 0, -1), (1, 0, 0), 12.0)
    assert np.all(np.diff(varying) != 0) and varying.max() - varying.min() > 2.0
    # a turned view moves the stripes
    turned = an.zebra_coordinates(curved, (0.3, 0, -0.95), (1, 0, 0), 12.0)
    assert not np.allclose(turned, varying)


# -- 厚度分析 -----------------------------------------------------------------------------------------------


def test_thickness_of_a_plate_is_its_thickness_on_the_big_faces():
    plate = cq.Workplane().box(50, 50, 2).val()
    fields = an.thickness_fields(plate)
    top = fields[face_with(plate, (0, 0, 1))].values
    bottom = fields[face_with(plate, (0, 0, -1))].values
    assert np.allclose(top, 2.0, atol=1e-3) and np.allclose(bottom, 2.0, atol=1e-3)
    assert len(top) > 100  # refined: a thin spot in the middle of a face would show
    assert an.thin_area_fraction(fields, 3.0) > 0.2
    assert an.thin_area_fraction(fields, 1.0) == 0.0


def test_thin_region_of_a_stepped_part_is_found():
    base = cq.Workplane().box(60, 40, 2, centered=(False, True, False))
    block = cq.Workplane().box(30, 40, 12, centered=(False, True, False)).translate((30, 0, 0))
    part = base.union(block).val()
    fields = an.thickness_fields(part)
    verts = np.concatenate([f.vertices[:, 0][np.isfinite(f.values)] for f in fields])
    values = np.concatenate([f.values[np.isfinite(f.values)] for f in fields])
    assert values.min() == pytest.approx(2.0, abs=0.01)
    thin = verts[values < 3.0]
    assert len(thin) and thin.max() <= 30.01  # only the 2 mm part
    assert an.thin_area_fraction(fields, 3.0) > 0.0


def test_thickness_of_a_hollow_sphere_wall():
    shell = cq.Workplane().sphere(10).cut(cq.Workplane().sphere(8)).val()
    fields = an.thickness_fields(shell)
    outer = [f for face, f in zip(shell.Faces(), fields) if face.Area() > 1000]
    values = np.concatenate([f.values[np.isfinite(f.values)] for f in outer])
    assert np.median(values) == pytest.approx(2.0, abs=0.15)


def test_first_hits_ray_triangle():
    triangle = (np.array([[0.0, 0.0, 5.0]]), np.array([[10.0, 0.0, 0.0]]), np.array([[0.0, 10.0, 0.0]]))
    origins = np.array([[1.0, 1.0, 0.0], [20.0, 20.0, 0.0], [1.0, 1.0, 9.0]])
    directions = np.tile([0.0, 0.0, 1.0], (3, 1))
    hits = an.first_hits(origins, directions, triangle)
    assert hits[0] == pytest.approx(5.0) and math.isinf(hits[1]) and math.isinf(hits[2])


# -- 幾何檢查 -----------------------------------------------------------------------------------------------


def test_a_good_solid_passes_the_geometry_check():
    for shape in (box(), cq.Workplane().sphere(5).val(), cq.Workplane().cylinder(10, 3).val()):
        result = check_geometry(shape)
        assert result.valid and not result.issues and "通過" in result.summary()


def test_a_self_intersecting_face_is_flagged_invalid():
    wire = cq.Wire.makePolygon([cq.Vector(0, 0, 0), cq.Vector(10, 10, 0), cq.Vector(10, 0, 0), cq.Vector(0, 10, 0)], close=True)
    result = check_geometry(cq.Face.makeFromWires(wire))
    assert not result.valid
    assert result.of_kind("invalid_face") and result.of_kind("invalid_face")[0].index == 0
    assert "無效的面" in result.summary()


def test_an_open_shell_is_flagged_with_its_free_edges():
    cube = box(10, 10, 10)
    shell = cq.Shell.makeShell(cube.Faces()[:5])
    result = check_geometry(cq.Solid.makeSolid(shell))
    assert not result.valid
    free = result.of_kind("free_edge")
    assert len(free) == 4  # the rim of the missing face
    edges = cq.Solid.makeSolid(shell).Edges()
    assert all(0 <= issue.index < len(edges) for issue in free)


def test_a_surface_body_is_not_reported_as_an_open_shell():
    assert not check_geometry(box().Faces()[0]).of_kind("free_edge")


def test_tiny_edges_are_reported():
    shape = cq.Workplane().box(10, 10, 10).faces(">Z").edges("|X").chamfer(0.004).val()
    result = check_geometry(shape)
    tiny = result.of_kind("tiny_edge")
    assert tiny and all(shape.Edges()[i.index].Length() < DEFAULT_TINY_EDGE for i in tiny)
    assert check_geometry(shape, tiny_edge=0.001).of_kind("tiny_edge") == []


def test_geometry_check_needs_a_shape():
    with pytest.raises(KernelError):
        check_geometry(None)


# -- 量測 with arc conditions --------------------------------------------------------------------------------


def two_posts():
    return cq.Workplane().pushPoints([(0, 0), (30, 0)]).circle(5).extrude(20).val()


def _round_faces(shape):
    return [f for f in shape.Faces() if f.geomType() == "CYLINDER"]


def test_two_cylinder_faces_min_center_max_distance():
    a, b = _round_faces(two_posts())
    low, p1, p2 = pair_distance(a, b, "min")
    assert low == pytest.approx(20.0, abs=1e-6)
    centre, c1, c2 = pair_distance(a, b, "center")
    assert centre == pytest.approx(30.0, abs=1e-6)
    far, f1, f2 = pair_distance(a, b, "max")
    assert far == pytest.approx(math.hypot(40.0, 20.0), abs=0.05)  # the far rim points: 40 apart in X, 20 in Z
    assert abs(f2[0] - f1[0]) == pytest.approx(40.0, abs=0.05) and abs(f2[2] - f1[2]) == pytest.approx(20.0, abs=0.05)


def test_measure_reports_distance_components_points_and_the_condition_name():
    a, b = _round_faces(two_posts())
    result = measure([a, b], condition="center")
    labels = dict(result.lines)
    assert result.lines[0][0] == CONDITIONS["center"] and labels[CONDITIONS["center"]] == "30.000 mm"
    assert labels["ΔX"] == "30.000 mm" and labels["ΔY"] == "0.000 mm" and labels["ΔZ"] == "0.000 mm"
    assert "點 1" in labels and "點 2" in labels
    # the default is still the shortest distance
    assert measure([a, b]).lines[0] == ("最短距離", "20.000 mm")


def test_circle_edge_centre_and_projected_distance_to_a_vertex():
    post = cq.Workplane().cylinder(10, 5, centered=(True, True, False)).translate((3, 4, 0)).val()
    circle = [e for e in post.Edges() if e.geomType() == "CIRCLE" and abs(e.Center().z) < 1e-6][0]  # the foot circle
    centre = circle_center(circle)
    assert centre[0] == pytest.approx(3.0) and centre[1] == pytest.approx(4.0)
    single = dict(measure([circle]).lines)
    assert single["圓心"].startswith("X 3.000  Y 4.000")
    vertex = cq.Vertex.makeVertex(13, 4, 0)
    lines = dict(measure([circle, vertex], condition="center").lines)
    assert lines[CONDITIONS["center"]] == "10.000 mm" and lines["ΔX"] == "10.000 mm"


def test_sphere_face_reports_its_centre():
    sphere = cq.Workplane().sphere(5).translate((1, 2, 3)).val()
    face = sphere.Faces()[0]
    assert "球心" in dict(measure([face]).lines) and circle_center(face) == pytest.approx((1.0, 2.0, 3.0))


def test_unknown_condition_is_refused():
    a, b = _round_faces(two_posts())
    with pytest.raises(KernelError):
        measure([a, b], condition="nearest")


# -- section plane math --------------------------------------------------------------------------------------


def test_standard_planes_match_the_sketch_planes():
    from shincad.sketch.plane import SketchPlane

    for name in STANDARD_FRAMES:
        plane = SketchPlane.named(name)
        expected = np.cross(plane.x_dir, plane.y_dir)
        assert np.allclose(SectionPlane.standard(name).normal(), expected)


def test_section_plane_offset_rotation_and_flip():
    plane = SectionPlane.standard("right", offset=5.0)
    assert plane.normal() == pytest.approx((1.0, 0.0, 0.0)) and plane.point() == pytest.approx((5.0, 0.0, 0.0))
    assert plane.signed_distance((8.0, 3.0, 0.0)) == pytest.approx(3.0)  # the side that is cut away
    flipped = SectionPlane.standard("right", offset=5.0, flip=True)
    assert flipped.normal() == pytest.approx((-1.0, 0.0, 0.0)) and flipped.signed_distance((8, 0, 0)) == pytest.approx(-3.0)
    turned = SectionPlane.standard("top", rotation_x=90.0)  # normal +Z turned about X by 90 degrees
    assert turned.normal() == pytest.approx((0.0, -1.0, 0.0), abs=1e-9)
    tilted = SectionPlane.standard("top", rotation_y=45.0)
    assert np.linalg.norm(tilted.normal()) == pytest.approx(1.0) and tilted.normal()[2] == pytest.approx(math.cos(math.radians(45)))


def test_offset_range_spans_the_model():
    bounds = (0.0, 40.0, 0.0, 30.0, 0.0, 20.0)
    assert offset_range(bounds, SectionPlane.standard("right")) == pytest.approx((0.0, 40.0))
    low, high = offset_range(bounds, SectionPlane.standard("front"))  # front normal is -Y
    assert (low, high) == pytest.approx((-30.0, 0.0))


# -- the mesh normals this relies on --------------------------------------------------------------------------


def test_face_mesh_normals_of_a_turned_hole_are_radial():
    """A hole drilled from a side face has a surface that is placed apart from its triangulation (regression)."""
    from shincad.kernel.mesh import tessellate_faces

    shape = cq.Workplane().box(40, 40, 40).faces(">X").workplane().hole(10).val()
    for face, mesh in zip(shape.Faces(), tessellate_faces(shape, 0.05, 0.1)):
        if face.geomType() != "CYLINDER":
            continue
        radial = mesh.vertices.copy()
        radial[:, 0] = 0.0
        radial /= np.linalg.norm(radial, axis=1)[:, None]
        assert np.allclose((radial * mesh.normals).sum(axis=1), -1.0, atol=1e-6)  # towards the axis: out of the material
