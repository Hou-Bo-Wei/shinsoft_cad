"""Tests for per-face tessellation and per-edge discretization (tasks 2-4a + 2-4a-fix3)."""

import math
import numbers
import time

import numpy as np
import pytest

import cadquery
from OCP.BRep import BRep_Tool
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.TopAbs import TopAbs_State
from OCP.TopLoc import TopLoc_Location
from OCP.gp import gp_Pnt

from shincad.kernel.errors import KernelError
from shincad.kernel.mesh import discretize_edges, tessellate_faces
from shincad.kernel.topology import list_edges
from shincad.kernel.primitives import make_box, make_cylinder, make_sphere
from shincad.kernel.booleans import cut


def _triangle_areas(facemesh) -> np.ndarray:
    a, b, c = facemesh.triangles[:, 0], facemesh.triangles[:, 1], facemesh.triangles[:, 2]
    va = facemesh.vertices[a]
    cross = np.cross(facemesh.vertices[b] - va, facemesh.vertices[c] - va)
    return 0.5 * np.linalg.norm(cross, axis=1)


def _tri_area_sum(facemesh) -> float:
    if not len(facemesh.triangles):
        return 0.0
    return float(_triangle_areas(facemesh).sum())


def _winding_violations(facemesh, atol: float = 1e-6) -> int:
    """Count triangles whose winding disagrees with the indexed normals."""
    count = 0
    for a, b, c in facemesh.triangles:
        va, vb, vc = facemesh.vertices[a], facemesh.vertices[b], facemesh.vertices[c]
        mean_normal = (facemesh.normals[a] + facemesh.normals[b] + facemesh.normals[c]) / 3.0
        cross = np.cross(vb - va, vc - va)
        if float(np.dot(cross, mean_normal)) < -atol:
            count += 1
    return count


def test_box_face_mesh_counts_and_areas():
    box = make_box(10.0, 20.0, 30.0)
    meshes = tessellate_faces(box)
    assert len(meshes) == 6
    assert [m.index for m in meshes] == list(range(6))
    total = 0.0
    for mesh in meshes:
        assert mesh.vertices.dtype == np.float64 and mesh.vertices.shape[1] == 3
        assert mesh.normals.dtype == np.float64 and mesh.normals.shape[1] == 3
        assert mesh.triangles.dtype == np.int64 and mesh.triangles.shape[1] == 3
        assert len(mesh.triangles) >= 1
        areas = _triangle_areas(mesh)
        assert np.all(areas > 0.0)
        total += areas.sum()
    assert total == pytest.approx(box.Area(), rel=1e-3)


def test_box_normals_point_outward():
    box = make_box(10.0, 20.0, 30.0)
    center = np.array(box.Center().toTuple())
    for mesh in tessellate_faces(box):
        vectors = mesh.vertices - center
        dots = (mesh.normals * vectors).sum(axis=1)
        assert float(dots.min()) > 0.0, f"face {mesh.index} has normals not pointing outward"


def test_box_triangle_winding_matches_normals():
    box = make_box(10.0, 20.0, 30.0)
    for mesh in tessellate_faces(box):
        assert _winding_violations(mesh) == 0


def test_box_normals_are_unit_and_match_face_directions():
    box = make_box(10.0, 20.0, 30.0)
    directions = set()
    for mesh in tessellate_faces(box):
        lengths = np.linalg.norm(mesh.normals, axis=1)
        assert np.allclose(lengths, 1.0, atol=1e-9)
        mean = mesh.normals.mean(axis=0)
        # for an axis-aligned box face all normals identical and axis-aligned
        assert np.allclose(mesh.normals, mean[None, :], atol=1e-9)
        assert sorted(np.abs(mean)) == pytest.approx([0.0, 0.0, 1.0])
        directions.add(tuple(np.round(mean, 6)))
    assert directions == {
        (-1.0, 0.0, 0.0), (1.0, 0.0, 0.0),
        (0.0, -1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, -1.0), (0.0, 0.0, 1.0),
    }


def test_sphere_normals_outward_unit_and_smooth():
    sphere = make_sphere(8.0)
    meshes = tessellate_faces(sphere, tolerance=0.2, angular_tolerance=0.2)
    mesh = meshes[0]
    assert mesh.index == 0 and len(mesh.triangles) > 100
    center = np.array(sphere.Center().toTuple())
    dots = (mesh.normals * (mesh.vertices - center)).sum(axis=1)
    assert float(dots.min()) > 0.0
    assert np.allclose(np.linalg.norm(mesh.normals, axis=1), 1.0, atol=1e-9)
    assert _winding_violations(mesh) == 0

    edges = set()
    for a, b, c in mesh.triangles:
        for u, v in ((a, b), (b, c), (c, a)):
            edges.add((min(u, v), max(u, v)))
    diffs = [
        float(np.linalg.norm(mesh.normals[u] - mesh.normals[v]))
        for u, v in edges
        if np.linalg.norm(mesh.vertices[u] - mesh.vertices[v]) < 1.0
    ]
    assert max(diffs) < 0.2


def test_cylinder_normals_point_outward():
    cylinder = make_cylinder(5.0, 20.0)
    axis_point = np.array([0.0, 0.0, 0.0])
    meshes = tessellate_faces(cylinder, tolerance=0.2, angular_tolerance=0.2)
    assert len(meshes) == 3
    side = next(m for m in meshes if (m.vertices[:, 2].max() - m.vertices[:, 2].min()) > 19.0)
    radial = side.vertices - axis_point
    dots = (side.normals * radial).sum(axis=1)
    assert np.allclose(dots, 5.0, atol=1e-6)  # radial, unit, pointing away from axis
    for cap in (m for m in meshes if m is not side):
        zsign = np.sign(cap.normals[:, 2])
        assert np.allclose(np.abs(cap.normals), [0.0, 0.0, 1.0], atol=1e-9)
        assert len(set(zsign.round().tolist())) == 1  # whole cap faces one Z direction


def test_cut_hole_normals_point_toward_axis():
    box = make_box(10.0, 20.0, 5.0)
    hole = make_cylinder(3.0, 10.0, center=(5.0, 10.0, -2.0), axis="z")
    shape = cut(box, hole)
    meshes = tessellate_faces(shape, tolerance=0.1, angular_tolerance=0.1)
    hole_found = False
    for mesh in meshes:
        if not len(mesh.triangles):
            continue
        vertices = mesh.vertices
        # hole side face: vertices stay within 3.2mm of the hole axis
        offsets_xy = np.linalg.norm(
            np.stack([vertices[:, 0] - 5.0, vertices[:, 1] - 10.0], axis=1), axis=1
        )
        if offsets_xy.max() > 3.2:
            continue
        spread_z = float(vertices[:, 2].max() - vertices[:, 2].min())
        if spread_z < 4.9:
            continue  # the two half-plane faces at z=0/z=5 touch the circle too
        hole_found = True
        toward_axis = np.stack(
            [5.0 - vertices[:, 0], 10.0 - vertices[:, 1], np.zeros(len(vertices))], axis=1
        )
        toward_axis /= np.linalg.norm(toward_axis, axis=1)[:, None]
        dots = (mesh.normals * toward_axis).sum(axis=1)
        assert float(dots.min()) > 0.99
    assert hole_found


def test_fine_tolerance_gives_more_triangles():
    coarse = make_cylinder(5.0, 20.0)
    fine = make_cylinder(5.0, 20.0)
    coarse_count = len(tessellate_faces(coarse, 0.5, 0.5)[0].triangles)
    fine_count = len(tessellate_faces(fine, 0.1, 0.1)[0].triangles)
    assert fine_count > coarse_count


def test_invalid_tolerance_and_empty_shape_raise():
    box = make_box(10.0, 10.0, 10.0)
    for value in (0, -1.0, float("inf"), float("nan"), "0.1", True, 1e-320, 1e-7, 1e7):
        with pytest.raises(ValueError, match="範圍"):
            tessellate_faces(box, tolerance=value)
        with pytest.raises(ValueError, match="範圍"):
            tessellate_faces(box, angular_tolerance=value)
        with pytest.raises(ValueError, match="範圍"):
            discretize_edges(box, tolerance=value)
    with pytest.raises(KernelError, match="形狀"):
        tessellate_faces(cadquery.Compound.makeCompound([]))
    with pytest.raises(KernelError, match="形狀"):
        discretize_edges(cadquery.Compound.makeCompound([]))


def test_compound_two_boxes():
    a = make_box(10.0, 10.0, 10.0)
    b = make_box(5.0, 5.0, 5.0).translate((20.0, 0.0, 0.0))
    compound = cadquery.Compound.makeCompound([a, b])
    meshes = tessellate_faces(compound, 0.2, 0.2)
    assert len(meshes) == 12
    total = sum(_tri_area_sum(m) for m in meshes)
    assert total == pytest.approx(compound.Area(), rel=1e-3)
    # the first six meshes belong to box a (x in [0, 10]), the rest to box b
    # (x in [20, 25]) - contiguous faces-per-box blocks, not interleaved
    first_x = np.concatenate([m.vertices[:, 0] for m in meshes[:6]])
    second_x = np.concatenate([m.vertices[:, 0] for m in meshes[6:]])
    assert float(first_x.min()) >= -1e-6
    assert float(first_x.max()) <= 10.0 + 1e-6
    assert float(second_x.min()) >= 20.0 - 1e-6
    assert float(second_x.max()) <= 25.0 + 1e-6
    assert sum(_tri_area_sum(m) for m in meshes[:6]) == pytest.approx(600.0, rel=1e-3)
    assert sum(_tri_area_sum(m) for m in meshes[6:]) == pytest.approx(150.0, rel=1e-3)


def test_discretize_edges_box():
    box = make_box(10.0, 20.0, 30.0)
    polylines = discretize_edges(box)
    assert len(polylines) == 12
    assert [p.index for p in polylines] == list(range(12))
    seen_segments = set()
    for polyline in polylines:
        assert polyline.points.shape == (2, 3)
        segment = tuple(sorted(tuple(np.round(p, 4)) for p in polyline.points))
        seen_segments.add(segment)
    assert len(seen_segments) == 12


def test_discretize_edges_circle_closed_and_smooth():
    cylinder = make_cylinder(5.0, 20.0)
    polylines = discretize_edges(cylinder, tolerance=0.01)
    circles = [p for p in polylines if len(p.points) > 2]
    assert len(circles) == 2
    for circle in circles:
        assert circle.points.shape[0] >= 12
        assert np.allclose(circle.points[0], circle.points[-1], atol=1e-9)
        radii = np.linalg.norm(circle.points[:, :2], axis=1)
        assert np.allclose(radii, 5.0, atol=0.01)
        chord_lengths = np.linalg.norm(circle.points[1:] - circle.points[:-1], axis=1)
        assert float(chord_lengths.max()) < 0.7  # dense sampling within tolerance


def test_discretize_edges_tolerance_effects():
    coarse = discretize_edges(make_cylinder(5.0, 20.0), tolerance=1.0)
    fine = discretize_edges(make_cylinder(5.0, 20.0), tolerance=0.01)
    coarse_circle = next(p for p in coarse if len(p.points) > 2)
    fine_circle = next(p for p in fine if len(p.points) > 2)
    assert len(fine_circle.points) > len(coarse_circle.points)


def test_discretize_edges_translated_shape():
    box = make_box(2.0, 3.0, 4.0).translate((30.0, 40.0, 50.0))
    polylines = discretize_edges(box)
    all_points = np.vstack([p.points for p in polylines])
    assert np.isclose(all_points[:, 0].min(), 30.0, atol=1e-6)
    assert np.isclose(all_points[:, 2].max(), 54.0, atol=1e-6)


def test_cone_apex_and_sphere_degenerate_normals_repaired():
    frustum = cadquery.Solid.makeCone(3.0, 0.0, 6.0)
    meshes = tessellate_faces(frustum, 0.1, 0.1)
    cone = next(m for m in meshes if m.vertices[:, 2].max() > 5.9)
    assert float(cone.vertices[:, 2].min()) < 0.1
    lengths = np.linalg.norm(cone.normals, axis=1)
    assert float(lengths.min()) > 1e-9
    assert np.allclose(lengths, 1.0, atol=1e-9)
    assert _winding_violations(cone) == 0
    # makeCone(r1=3, r2=0) is a solid cone with the apex on top: outward
    # side normals tilt UP away from the axis (positive Z component) with
    # slope r/height = 0.5 -> nz in {0.4472..., 0.6...}
    nz = cone.normals[:, 2]
    assert float(nz.min()) > 0.4
    assert float(nz.max()) < 0.7
    # horizontally the normals must point away from the axis; skip nodes
    # too close to the apex/axis where the radial direction is unstable
    xy_dist = np.linalg.norm(cone.vertices[:, :2], axis=1)
    radial_dir = cone.vertices[:, :2].copy()
    radial_dir = radial_dir / np.maximum(xy_dist, 1e-9)[:, None]
    far = xy_dist > 0.5
    radial_dots = (cone.normals[far, :2] * radial_dir[far]).sum(axis=1)
    assert float(radial_dots.min()) > 0.3

    sphere = make_sphere(8.0)
    sphere_meshes = tessellate_faces(sphere, 0.2, 0.2)
    for mesh in sphere_meshes:
        assert np.all(
            _triangle_areas(mesh) >= 1e-12
        ), f"sphere face {mesh.index} has degenerate triangles"
        for tri in mesh.triangles:
            assert np.all(tri >= 0) and np.all(tri < len(mesh.vertices))


def test_monkeypatched_meshing_returns_empty_face_meshes(monkeypatch):
    monkeypatch.setattr(
        "shincad.kernel.mesh.BRepMesh_IncrementalMesh",
        lambda *args, **kwargs: None,
    )
    box = make_box(10.0, 10.0, 10.0)
    meshes = tessellate_faces(box, 0.2, 0.2)
    assert [m.index for m in meshes] == list(range(6))
    for mesh in meshes:
        assert mesh.vertices.shape == (0, 3)
        assert mesh.normals.shape == (0, 3)
        assert mesh.triangles.shape == (0, 3)


def test_brep_tools_clean_allows_same_shape_remesh():
    cylinder = make_cylinder(5.0, 20.0)
    fine_first = sum(len(m.triangles) for m in tessellate_faces(cylinder, 0.01, 0.01))
    coarse_total = sum(len(m.triangles) for m in tessellate_faces(cylinder, 0.5, 0.5))
    fine_again = sum(len(m.triangles) for m in tessellate_faces(cylinder, 0.01, 0.01))
    fine_total = sum(len(m.triangles) for m in tessellate_faces(cylinder, 0.01, 0.01))
    assert coarse_total < fine_first
    assert fine_again == fine_total == fine_first


def test_discretize_polylines_match_edge_start_end():
    shape = cut(
        make_box(10.0, 20.0, 5.0),
        make_cylinder(3.0, 10.0, center=(5.0, 10.0, -2.0), axis="z"),
    )
    polylines = discretize_edges(shape, 0.05)
    edge_infos = list_edges(shape)
    assert len(polylines) == len(edge_infos)
    checked_closed = 0
    for info, polyline in zip(edge_infos, polylines):
        assert polyline.points[0] == pytest.approx(info.start, abs=1e-6)
        assert polyline.points[-1] == pytest.approx(info.end, abs=1e-6)
        if info.curve_type == "circle":
            checked_closed += 1
            assert len(polyline.points) > 2
            assert np.allclose(polyline.points[0], polyline.points[-1], atol=0.05)
    assert checked_closed >= 2


def _sample_outward_violations(shape: cadquery.Shape, sample: int = 20) -> int:
    """Count sampled mesh vertices whose +1e-3*normal point is outside.

    Samples up to ``sample`` vertices per face mesh - the first for index 0
    and evenly spaced indices afterwards - and classifies the offset points
    with ``BRepClass3d_SolidClassifier``.
    """
    classifier = BRepClass3d_SolidClassifier(shape.wrapped)
    violations = 0
    for mesh in tessellate_faces(shape, 0.1, 0.1):
        if not len(mesh.vertices):
            continue
        # every stored normal is unit-length and non-zero-width, not just
        # the sampled ones
        lengths = np.linalg.norm(mesh.normals, axis=1)
        assert np.allclose(lengths, 1.0, atol=1e-9)
        indices = np.linspace(0, len(mesh.vertices) - 1, num=min(sample, len(mesh.vertices)), dtype=int)
        for k in indices:
            point = mesh.vertices[k] + mesh.normals[k] * 1e-3
            classifier.Perform(gp_Pnt(*point), 1e-6)
            if classifier.State() != TopAbs_State.TopAbs_OUT:
                violations += 1
    return violations


def _mesh_min_triangle_area(mesh) -> float:
    if not len(mesh.triangles):
        return float("inf")
    areas = _triangle_areas(mesh)
    return float(areas.min())


def test_revolved_dome_tessellated_normals_point_outward():
    dome = cadquery.Workplane("XZ").moveTo(0.0, 0.0).lineTo(5.0, 0.0).threePointArc(
        (3.5355, 3.5355), (0.0, 5.0)
    ).close().revolve(360.0, (0, 0), (0, 1)).val()
    meshes = tessellate_faces(dome, 0.1, 0.1)
    assert [len(m.triangles) for m in meshes] == [124, 2162]
    for mesh in meshes:
        assert _mesh_min_triangle_area(mesh) >= 1e-12
        for tri in mesh.triangles:
            assert np.all(tri >= 0) and np.all(tri < len(mesh.vertices))
    assert _sample_outward_violations(dome) == 0


def test_torus_tessellated_normals_point_outward():
    torus = cadquery.Solid.makeTorus(10.0, 2.0)
    meshes = tessellate_faces(torus, 0.1, 0.1)
    assert len(meshes) == 1 and len(meshes[0].triangles) == 31752
    assert _mesh_min_triangle_area(meshes[0]) >= 1e-12
    assert _sample_outward_violations(torus) == 0


def test_spherical_cavity_normals_point_toward_center():
    # the box with a spherical void: the void wall face carries TopAbs_REVERSED
    # orientation, so its per-node normals must point into the cavity
    shape = cut(make_box(10.0, 10.0, 10.0), make_sphere(3.0, center=(5.0, 5.0, 5.0)))
    meshes = tessellate_faces(shape, 0.1, 0.1)
    cavity = max(meshes, key=lambda m: len(m.triangles))
    assert len(cavity.triangles) == 8000
    center = np.array([5.0, 5.0, 5.0])
    to_center = center - cavity.vertices
    dots = (cavity.normals * (to_center / np.linalg.norm(to_center, axis=1)[:, None])).sum(axis=1)
    # sphere-pole UVs would yield flip-prone degenerate normals; the singularity
    # fix must route them to the triangle-mean repair so EVERY node aims at
    # the void center
    assert float(dots.min()) > 0.99
    assert np.allclose(np.linalg.norm(cavity.normals, axis=1), 1.0, atol=1e-9)
    assert _winding_violations(cavity) == 0


@pytest.mark.parametrize(
    "cone_kwargs, apex_point",
    [
        ((4.0, 0.0, 8.0), (10.0, 10.0, 14.0)),
        ((0.0, 4.0, 8.0), (10.0, 10.0, 6.0)),
    ],
)
def test_cone_cavity_lateral_normals_apex_not_backwards(cone_kwargs, apex_point):
    # a conical void in a box: the void wall is TopAbs_REVERSED, so its lateral
    # normals must point INTO the void (away from the wall material). For an
    # apex-up void that means nz < 0, for apex-down nz > 0; getting the sign
    # backwards is exactly the regression where REVERSED faces keep the
    # forward-facing triangle winding.
    r_base, r_top, height = cone_kwargs
    box = cut(
        make_box(20.0, 20.0, 20.0),
        cadquery.Solid.makeCone(r_base, r_top, height).translate((10.0, 10.0, 6.0)),
    )
    meshes = tessellate_faces(box, 0.1, 0.1)
    lateral = max(meshes, key=lambda m: len(m.triangles))
    assert len(lateral.triangles) == 1260
    nz = lateral.normals[:, 2]
    if r_base > r_top:
        assert float(nz.max()) < -0.42, f"apex-up void nz range [{nz.min()}, {nz.max()}]"
    else:
        assert float(nz.min()) > 0.42, f"apex-down void nz range [{nz.min()}, {nz.max()}]"
    # the node at the cone apex keeps a repaired (triangle-mean) normal that
    # still points into the void, never backwards
    apex = np.array(apex_point)
    apex_node = int(np.argmin(np.linalg.norm(lateral.vertices - apex, axis=1)))
    assert float(np.linalg.norm(lateral.vertices[apex_node] - apex)) < 1e-6
    assert float(lateral.normals[apex_node, 2] * (1.0 if r_base < r_top else -1.0)) > 0.42
    assert np.allclose(np.linalg.norm(lateral.normals, axis=1), 1.0, atol=1e-9)
    assert _winding_violations(lateral) == 0


def test_sphere_pole_normals_survive_placement_and_direction():
    # poles degenerate in the surface D1 cross product regardless of where
    # the sphere sits or how its parameter frame is rotated; the fix must
    # route those nodes to the repair in all cases
    for center, make_kwargs in (
        ((0.0, 0.0, 0.0), {}),
        ((5.0, 5.0, 5.0), {"center": (5.0, 5.0, 5.0)}),
        ((-7.0, 3.0, 2.0), {"center": (-7.0, 3.0, 2.0)}),
    ):
        sphere = make_sphere(3.0, **make_kwargs)
        meshes = tessellate_faces(sphere, 0.1, 0.1)
        assert len(meshes) == 1
        mesh = meshes[0]
        center_vec = np.array(center)
        radial = mesh.vertices - center_vec
        dots = (mesh.normals * (radial / np.linalg.norm(radial, axis=1)[:, None])).sum(axis=1)
        assert float(dots.min()) > 0.99, f"center {center} has flipped pole normals"
        assert np.allclose(np.linalg.norm(mesh.normals, axis=1), 1.0, atol=1e-9)
        assert _winding_violations(mesh) == 0
    rotated = cadquery.Solid.makeSphere(
        3.0,
        cadquery.Vector(-7.0, 3.0, 2.0),
        cadquery.Vector(1.0, 0.0, 0.0),
        angleDegrees1=-90,
        angleDegrees2=90,
        angleDegrees3=360,
    )
    assert pytest.approx(4.0 / 3.0 * math.pi * 27.0, rel=1e-6) == float(rotated.Volume())
    r_meshes = tessellate_faces(rotated, 0.1, 0.1)
    assert len(r_meshes) == 1
    r_mesh = r_meshes[0]
    center_vec = np.array([-7.0, 3.0, 2.0])
    r_radial = r_mesh.vertices - center_vec
    r_dots = (r_mesh.normals * (r_radial / np.linalg.norm(r_radial, axis=1)[:, None])).sum(axis=1)
    assert float(r_dots.min()) > 0.99, "dir-X sphere has flipped pole normals"
    assert np.allclose(np.linalg.norm(r_mesh.normals, axis=1), 1.0, atol=1e-9)
    assert _winding_violations(r_mesh) == 0


def test_numpy_scalar_index_and_tolerance_types():
    box = make_box(10.0, 10.0, 10.0)
    from shincad.kernel.topology import edge_index_of, face_index_of, get_face, get_edge

    assert face_index_of(box, get_face(box, np.int64(2))) == 2
    assert edge_index_of(box, get_edge(box, np.int64(1))) == 1
    # int/float/np.scalar/bool all funnel through operator.index; anything
    # that is not exactly an integer is rejected with a message that echoes
    # the ORIGINAL value (np.bool_ straddles the int path and 1.0 the float
    # path, so both must fail, but plain True/np.int64 must pass)
    for value in (np.bool_(True), True, 1.0, np.float64(1.0), np.str_("1")):
        with pytest.raises(IndexError, match="必須是整數"):
            get_face(box, value)  # type: ignore[arg-type]
        with pytest.raises(IndexError, match="必須是整數"):
            get_edge(box, value)  # type: ignore[arg-type]
    assert get_face(box, 1) == box.Faces()[1]
    assert face_index_of(box, get_face(box, 1)) == 1
    meshes = tessellate_faces(box, np.float64(0.5), np.float64(0.5))
    assert [m.index for m in meshes] == list(range(6))
    assert len(meshes[0].triangles) == 2
    assert isinstance(np.float32(0.5), numbers.Real)
    meshes32 = tessellate_faces(box, np.float32(0.5), np.float32(0.5))
    assert [m.index for m in meshes32] == list(range(6))


def test_cone_degenerate_triangles_filtered_and_indices_valid():
    cone = cadquery.Solid.makeCone(3.0, 0.0, 6.0)
    meshes = tessellate_faces(cone, 0.1, 0.1)
    cone_mesh = max(meshes, key=lambda m: len(m.triangles))
    assert len(cone_mesh.triangles) == 1260
    for mesh in meshes:
        if not len(mesh.triangles):
            continue
        assert _triangle_areas(mesh).min() >= 1e-12
        assert np.all(mesh.triangles >= 0) and np.all(mesh.triangles < len(mesh.vertices))
        # our vertices list must cover every OCC triangulation node exactly -
        # the repair pass re-roots normals, so a dropped/duplicated node would
        # silently shift all triangle indices
        triangulation = BRep_Tool.Triangulation_s(
            cone.Faces()[mesh.index].wrapped, TopLoc_Location()
        )
        assert triangulation is not None
        assert len(mesh.vertices) == triangulation.NbNodes()


def test_single_unmeshed_face_yields_empty_mesh_others_normal(monkeypatch):
    import shincad.kernel.mesh as mesh_module
    from OCP.BRep import BRep_Tool

    box = make_box(10.0, 10.0, 10.0)
    target = box.Faces()[0].wrapped

    class _NoTriangulationShim:
        @staticmethod
        def Triangulation_s(face, location):
            if face.IsSame(target):
                return None
            return BRep_Tool.Triangulation_s(face, location)

    monkeypatch.setattr(mesh_module, "BRep_Tool", _NoTriangulationShim)
    meshes = tessellate_faces(box, 0.2, 0.2)
    assert [m.index for m in meshes] == list(range(6))
    assert meshes[0].vertices.shape == (0, 3)
    assert meshes[0].normals.shape == (0, 3)
    assert meshes[0].triangles.shape == (0, 3)
    for mesh in meshes[1:]:
        assert len(mesh.triangles) == 2
        assert len(mesh.vertices) == 4


def test_hole_plate_tessellation_perf_gate():
    # 64-hole plate: geometry sharp reference (70 faces / 32524 triangles)
    # plus a coarse timing gate so a tessellation-path regression shows up
    # as a loud failure rather than a slow editor
    plate = (
        cadquery.Workplane("XY")
        .box(120.0, 120.0, 8.0)
        .faces(">Z")
        .workplane()
        .pushPoints(
            [(float(x), float(y)) for x in range(-42, 43, 12) for y in range(-42, 43, 12)]
        )
        .hole(4.0)
        .val()
    )
    assert len(plate.Faces()) == 70
    meshes = tessellate_faces(plate, 0.1, 0.1)
    total_tris = sum(len(m.triangles) for m in meshes)
    assert total_tris == 32524
    start = time.perf_counter()
    tessellate_faces(plate, 0.1, 0.1)
    elapsed = time.perf_counter() - start
    # measured ~0.47 s on the reference machine; the gate leaves ~3x headroom
    assert elapsed < 1.5, f"hole-plate tessellation took {elapsed:.3f} s (gate < 1.5 s)"
