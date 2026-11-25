"""Tests for face/edge topology listing, indexing and lookup (tasks 2-4a)."""

import json
import math
from dataclasses import asdict

import numpy as np
import pytest

import cadquery
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.TopAbs import TopAbs_State
from OCP.gp import gp_Pnt

from shincad.kernel.errors import KernelError
from shincad.kernel.mesh import discretize_edges, tessellate_faces
from shincad.kernel.topology import (
    EdgeInfo,
    FaceInfo,
    edge_index_of,
    get_edge,
    get_face,
    list_edges,
    list_faces,
    face_index_of,
)
from shincad.kernel.primitives import make_box, make_cylinder, make_sphere
from shincad.kernel.booleans import cut, fuse


def test_box_faces_normals_centers_areas():
    box = make_box(10.0, 20.0, 30.0)
    faces = list_faces(box)
    assert len(faces) == 6
    assert all(isinstance(f, FaceInfo) for f in faces)
    expected = {
        0: (-1.0, 0.0, 0.0),
        1: (1.0, 0.0, 0.0),
        2: (0.0, -1.0, 0.0),
        3: (0.0, 1.0, 0.0),
        4: (0.0, 0.0, -1.0),
        5: (0.0, 0.0, 1.0),
    }
    for face_info in faces:
        assert face_info.surface_type == "plane"
        assert face_info.normal is not None
        assert sorted(round(abs(c), 6) for c in face_info.normal) == [0.0, 0.0, 1.0]
        assert any(
            math.isclose(face_info.area, expected, rel_tol=1e-9)
            for expected in (600.0, 300.0, 200.0)
        ), f"face {face_info.index} area {face_info.area!r} not in (600, 300, 200)"
        bbox_min, bbox_max = face_info.bbox
        for axis in range(3):
            assert bbox_min[axis] <= face_info.center[axis] <= bbox_max[axis]
    normals = {f.index: tuple(round(float(c), 6) for c in f.normal) for f in faces}
    assert normals == expected
    assert sorted(f.area for f in faces) == pytest.approx([200.0, 200.0, 300.0, 300.0, 600.0, 600.0])
    assert faces[0].center == pytest.approx((0.0, 10.0, 15.0))
    assert faces[0].area == pytest.approx(600.0)
    assert faces[5].center == pytest.approx((5.0, 10.0, 30.0))
    assert faces[5].area == pytest.approx(200.0)
    assert faces[1].bbox == ((10.0, 0.0, 0.0), (10.0, 20.0, 30.0))
    assert all(f.radius is None for f in faces)
    assert all(f.axis is None for f in faces)
    assert sum(f.area for f in faces) == pytest.approx(box.Area(), rel=1e-9)


def test_cylinder_face_radius_axis_and_normal():
    cylinder = make_cylinder(5.0, 20.0, center=(0.0, 0.0, 0.0))
    faces = list_faces(cylinder)
    cylinder_faces = [f for f in faces if f.surface_type == "cylinder"]
    assert len(cylinder_faces) == 1
    side = cylinder_faces[0]
    assert side.radius == pytest.approx(5.0)
    assert side.axis == pytest.approx((0.0, 0.0, 1.0), abs=1e-9)
    assert side.normal is None
    assert side.area == pytest.approx(2 * math.pi * 5.0 * 20.0, rel=1e-6)
    plane_faces = [f for f in faces if f.surface_type == "plane"]
    assert len(plane_faces) == 2
    zs = {round(f.center[2], 6) for f in plane_faces}
    assert zs == {0.0, 20.0}
    for f in plane_faces:
        assert f.normal is not None
        assert tuple(abs(round(c, 6)) for c in f.normal) == (0.0, 0.0, 1.0)
    caps_top = [f for f in plane_faces if f.center[2] > 19.9][0]
    assert caps_top.normal == pytest.approx((0.0, 0.0, 1.0), abs=1e-9)
    caps_bottom = [f for f in plane_faces if f.center[2] < 0.1][0]
    assert caps_bottom.normal == pytest.approx((0.0, 0.0, -1.0), abs=1e-9)


def test_box_edges_basic_properties():
    box = make_box(10.0, 20.0, 30.0)
    edges = list_edges(box)
    assert len(edges) == 12
    assert all(isinstance(e, EdgeInfo) for e in edges)
    for edge in edges:
        assert edge.curve_type == "line"
        assert edge.radius is None
        assert edge.direction is not None
        assert tuple(abs(round(c, 6)) for c in edge.direction) in {
            (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)
        }
        assert len(edge.face_indices) == 2
        assert edge.face_indices == tuple(sorted(edge.face_indices))
        assert edge.length > 0.0
        start = edge.start
        end = edge.end
        diff = (end[0] - start[0], end[1] - start[1], end[2] - start[2])
        assert edge.length == pytest.approx(math.sqrt(diff[0] ** 2 + diff[1] ** 2 + diff[2] ** 2))
        # center is the geometric midpoint
        assert edge.center == pytest.approx(
            ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2, (start[2] + end[2]) / 2)
        )
    lengths = sorted(round(e.length, 6) for e in edges)
    assert lengths == sorted([20.0] * 4 + [30.0] * 4 + [10.0] * 4)
    # every face touches exactly 4 box edges
    usage: dict[int, int] = {}
    for edge in edges:
        for face_index in edge.face_indices:
            usage[face_index] = usage.get(face_index, 0) + 1
    assert set(usage.values()) == {4}


def test_box_edge_direction_from_start_to_end():
    box = make_box(10.0, 20.0, 30.0)
    edges = list_edges(box)
    for edge in edges:
        start, end, direction = edge.start, edge.end, edge.direction
        assert direction is not None
        parallel = (end[0] - start[0]) * direction[0]
        parallel += (end[1] - start[1]) * direction[1]
        parallel += (end[2] - start[2]) * direction[2]
        assert parallel == pytest.approx(edge.length, abs=1e-6)


def test_cylinder_circle_edges():
    cylinder = make_cylinder(5.0, 20.0)
    edges = list_edges(cylinder)
    circles = [e for e in edges if e.curve_type == "circle"]
    assert len(circles) == 2
    for circle in circles:
        assert circle.radius == pytest.approx(5.0)
        assert circle.length == pytest.approx(2 * math.pi * 5.0, rel=1e-9)
        assert circle.direction is None
        assert len(circle.face_indices) == 2
    lines = [e for e in edges if e.curve_type == "line"]
    assert len(lines) == 1
    assert lines[0].length == pytest.approx(20.0)
    assert lines[0].face_indices == (0,)  # seam edge belongs to the cylinder face only


def _tri_area_sum_mesh(mesh) -> float:
    import numpy as np

    total = 0.0
    for a, b, c in mesh.triangles:
        va, vb, vc = mesh.vertices[a], mesh.vertices[b], mesh.vertices[c]
        total += 0.5 * float(np.linalg.norm(np.cross(vb - va, vc - va)))
    return total


@pytest.mark.parametrize(
    "label, shape",
    [
        ("box", make_box(10.0, 20.0, 30.0)),
        (
            "cut",
            cut(
                make_box(10.0, 20.0, 5.0),
                make_cylinder(3.0, 10.0, center=(5.0, 10.0, -2.0)),
            ),
        ),
        (
            "fuse",
            fuse(
                make_box(10.0, 10.0, 5.0),
                make_cylinder(3.0, 8.0, center=(5.0, 10.0, 5.0)),
            ),
        ),
        (
            "compound",
            cadquery.Compound.makeCompound(
                [
                    make_box(10.0, 10.0, 10.0),
                    make_box(5.0, 5.0, 5.0).translate((20.0, 0.0, 0.0)),
                ]
            ),
        ),
        ("translated", make_box(4.0, 4.0, 4.0).translate((7.0, 8.0, 9.0))),
        (
            "moved-rotated",
            make_box(4.0, 4.0, 4.0).moved(
                cadquery.Location(
                    cadquery.Vector(5.0, 5.0, 5.0), cadquery.Vector(0.0, 0.0, 1.0), 30.0
                )
            ),
        ),
    ],
)
def test_face_edge_index_alignment_with_mesh_module(label, shape):
    face_infos = list_faces(shape)
    face_meshes = tessellate_faces(shape, 0.2, 0.2)
    assert len(face_infos) == len(face_meshes)
    for info, mesh in zip(face_infos, face_meshes):
        assert info.index == mesh.index
        if len(mesh.triangles):
            for vertex in mesh.vertices:
                for axis in range(3):
                    assert (
                        info.bbox[0][axis] - 1e-3 <= vertex[axis] <= info.bbox[1][axis] + 1e-3
                    )
    total = sum(_tri_area_sum_mesh(mesh) for mesh in face_meshes)
    assert total == pytest.approx(sum(f.area for f in face_infos), rel=1e-3)
    edge_infos = list_edges(shape)
    assert all(e.index == i for i, e in enumerate(edge_infos))
    polylines = discretize_edges(shape, 0.1)
    assert len(polylines) == len(edge_infos)
    for info, line in zip(edge_infos, polylines):
        assert line.index == info.index
        assert len(line.points) >= 2
        assert line.points[0] == pytest.approx(info.start, abs=1e-6)
        assert line.points[-1] == pytest.approx(info.end, abs=1e-6)


def test_index_order_stability_same_object():
    sphere = make_sphere(8.0)
    first = [(f.surface_type, f.area) for f in list_faces(sphere)]
    second = [(f.surface_type, f.area) for f in list_faces(sphere)]
    assert first == second
    e1 = [(e.curve_type, e.length) for e in list_edges(sphere)]
    e2 = [(e.curve_type, e.length) for e in list_edges(sphere)]
    assert e1 == e2
    box_and_cyl = fuse(
        make_box(10.0, 20.0, 5.0),
        make_cylinder(3.0, 8.0, center=(5.0, 10.0, 5.0)),
    )
    f1 = [(f.surface_type, round(f.area, 6)) for f in list_faces(box_and_cyl)]
    f2 = [(f.surface_type, round(f.area, 6)) for f in list_faces(box_and_cyl)]
    assert f1 == f2
    m1 = [(e.curve_type, round(e.length, 6)) for e in list_edges(box_and_cyl)]
    m2 = [(e.curve_type, round(e.length, 6)) for e in list_edges(box_and_cyl)]
    assert m1 == m2


def test_face_of_and_edge_of_roundtrip():
    box = make_box(10.0, 20.0, 30.0)
    for i in range(6):
        assert face_index_of(box, get_face(box, i)) == i
    for i in range(12):
        assert edge_index_of(box, get_edge(box, i)) == i


def test_index_of_translated_shape_roundtrip():
    shape = make_box(4.0, 4.0, 4.0).translate((7.0, 8.0, 9.0))
    faces = list_faces(shape)
    for face_info in faces:
        face = get_face(shape, face_info.index)
        assert face_index_of(shape, face) == face_info.index
    for edge_info in list_edges(shape):
        edge = get_edge(shape, edge_info.index)
        assert edge_index_of(shape, edge) == edge_info.index


def test_index_out_of_bounds_and_type_errors():
    box = make_box(10.0, 10.0, 10.0)
    with pytest.raises(IndexError, match="超出範圍"):
        get_face(box, 6)
    with pytest.raises(IndexError, match="超出範圍"):
        get_edge(box, -1)
    with pytest.raises(IndexError, match="收到 '1'"):
        get_face(box, "1")
    with pytest.raises(IndexError, match="收到 True"):
        get_edge(box, True)
    with pytest.raises(IndexError, match="收到 1.0"):
        get_face(box, 1.0)  # type: ignore[arg-type]
    with pytest.raises(IndexError, match="收到 None"):
        get_edge(box, None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Face"):
        face_index_of(box, "面")
    with pytest.raises(TypeError, match="Edge"):
        edge_index_of(box, "邊")
    with pytest.raises(TypeError, match="Face"):
        face_index_of(box, None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Edge"):
        edge_index_of(box, None)  # type: ignore[arg-type]


def test_index_of_foreign_shape_raises_value_error():
    box1 = make_box(10.0, 10.0, 10.0)
    box2 = make_box(3.0, 3.0, 3.0)
    other_face = get_face(box2, 0)
    other_edge = get_edge(box2, 0)
    with pytest.raises(ValueError, match="此面不屬於該形狀"):
        face_index_of(box1, other_face)
    with pytest.raises(ValueError, match="此邊不屬於該形狀"):
        edge_index_of(box1, other_edge)


def test_empty_shape_raises_kernel_error():
    empty = cadquery.Compound.makeCompound([])
    with pytest.raises(KernelError, match="形狀"):
        list_faces(empty)
    with pytest.raises(KernelError, match="形狀"):
        list_edges(empty)
    with pytest.raises(KernelError, match="形狀"):
        get_face(empty, 0)
    with pytest.raises(KernelError, match="形狀"):
        get_edge(empty, 0)
    with pytest.raises(KernelError, match="形狀"):
        edge_index_of(empty, None)  # type: ignore[arg-type]


def test_json_serializable():
    box = make_box(10.0, 20.0, 30.0)
    cylinder = make_cylinder(5.0, 20.0)
    decoded_box = json.loads(json.dumps([asdict(f) for f in list_faces(box)]))
    decoded_cyl = json.loads(json.dumps([asdict(f) for f in list_faces(cylinder)]))
    decoded_edges = json.loads(json.dumps([asdict(e) for e in list_edges(cylinder)]))
    assert all(isinstance(f["area"], float) for f in decoded_box + decoded_cyl)
    assert len(decoded_box) == 6 and len(decoded_cyl) == 3
    for face in decoded_box:
        assert face["surface_type"] == "plane"
        assert face["radius"] is None and face["axis"] is None
        assert face["normal"] is not None and len(face["normal"]) == 3
    cylinder_side = [f for f in decoded_cyl if f["surface_type"] == "cylinder"][0]
    assert cylinder_side["radius"] == pytest.approx(5.0)
    assert cylinder_side["axis"] == pytest.approx([0.0, 0.0, 1.0], abs=1e-9)
    circles = [e for e in decoded_edges if e["curve_type"] == "circle"]
    assert len(circles) == 2
    for circle in circles:
        assert circle["radius"] == pytest.approx(5.0)
        assert circle["direction"] is None
    assert all(isinstance(e["face_indices"], list) for e in decoded_edges)
    assert all(isinstance(i, int) for e in decoded_edges for i in e["face_indices"])


def test_multi_solid_compound():
    a = make_box(10.0, 10.0, 10.0)
    b = make_box(5.0, 5.0, 5.0).translate((20.0, 0.0, 0.0))
    compound = cadquery.Compound.makeCompound([a, b])
    faces = list_faces(compound)
    edges = list_edges(compound)
    assert len(faces) == 12
    assert len(edges) == 24
    assert sum(f.area for f in faces) == pytest.approx(a.Area() + b.Area(), rel=1e-9)
    x_coords = {round(v, 6) for f in faces for v in (f.bbox[0][0], f.bbox[1][0])}
    assert x_coords == {0.0, 10.0, 20.0, 25.0}
    assert all(len(e.face_indices) == 2 for e in edges)


def test_box_with_cylinder_fused_faces_and_edges():
    base = make_box(10.0, 20.0, 10.0)
    boss = make_cylinder(4.0, 8.0, center=(5.0, 10.0, 10.0))
    solid = fuse(base, boss)
    faces = list_faces(solid)
    kinds = {f.surface_type for f in faces}
    assert kinds == {"plane", "cylinder"}
    side = [f for f in faces if f.surface_type == "cylinder"][0]
    assert side.radius == pytest.approx(4.0)
    assert side.axis == pytest.approx((0.0, 0.0, 1.0), abs=1e-9)
    edges = list_edges(solid)
    lines = [e for e in edges if e.curve_type == "line"]
    circles = [e for e in edges if e.curve_type == "circle"]
    # seam circle at z=10 disappears after fuse (boss base merges into the plane);
    # remaining full circles: the seam boundary (z=10) and the cap circle (z=18)
    assert len(circles) == 2
    assert len(lines) == 13
    for circle in circles:
        assert circle.radius == pytest.approx(4.0)
    upper = [c for c in circles if abs(c.center[2] - 18.0) < 0.1]
    assert len(upper) == 1


def test_box_with_cylindrical_hole():
    box = make_box(10.0, 20.0, 5.0)
    hole = make_cylinder(3.0, 10.0, center=(5.0, 10.0, -2.0))
    solid = cut(box, hole)
    faces = list_faces(solid)
    kinds = {f.surface_type for f in faces}
    assert kinds == {"plane", "cylinder"}
    side = [f for f in faces if f.surface_type == "cylinder"][0]
    assert side.radius == pytest.approx(3.0)
    assert side.axis == pytest.approx((0.0, 0.0, 1.0), abs=1e-9)
    edges = list_edges(solid)
    circles = [e for e in edges if e.curve_type == "circle"]
    assert len(circles) == 2
    for circle in circles:
        # circle edges on the hole boundary are full circles of radius 3
        assert circle.radius == pytest.approx(3.0)
        assert circle.length == pytest.approx(2 * math.pi * 3.0, rel=1e-6)
        assert circle.face_indices == tuple(sorted(set(circle.face_indices)))


def test_arc_edge_curve_and_faces():
    shape = (
        cadquery.Workplane("XY")
        .moveTo(0.0, 0.0)
        .lineTo(10.0, 0.0)
        .threePointArc((15.0, 5.0), (10.0, 10.0))
        .lineTo(0.0, 10.0)
        .close()
        .extrude(2.0)
    )
    edges = list_edges(_to_shape(shape))
    arcs = [e for e in edges if e.curve_type == "circle"]
    assert len(arcs) == 2
    for arc in arcs:
        assert arc.radius == pytest.approx(5.0, abs=1e-6)
        assert arc.length == pytest.approx(math.pi * 5.0, rel=1e-6)
        assert arc.direction is None
        assert all(0 <= i < 6 for i in arc.face_indices)
        # the two arcs sit on the x=10 wall, running y=0..10 at z=0 and z=2;
        # orientation alternates between the top/bottom walls, so assert
        # unordered endpoints
        assert {tuple(arc.start), tuple(arc.end)} in [
            {(10.0, 0.0, 0.0), (10.0, 10.0, 0.0)},
            {(10.0, 0.0, 2.0), (10.0, 10.0, 2.0)},
        ]
    assert sorted(arc.face_indices for arc in arcs) == [(1, 4), (1, 5)]


def _to_shape(result) -> cadquery.Shape:
    return result if isinstance(result, cadquery.Shape) else result.val()


def test_planar_face_normals_match_mesh_and_point_outward():
    boxes = cadquery.Workplane("XY").box(12.0, 8.0, 10.0).val()
    chamfered = _to_shape(boxes.chamfer(2.0, None, boxes.edges(">Z")))
    shapes = [
        ("chamfer", chamfered),
        ("xz_revolve", _to_shape(
            cadquery.Workplane("XZ")
            .moveTo(2.0, 0.0)
            .lineTo(6.0, 0.0)
            .lineTo(6.0, 10.0)
            .lineTo(2.0, 10.0)
            .close()
            .revolve(360.0, (0, 0), (0, 1))
        )),
        (
            "mirror",
            make_box(10.0, 20.0, 30.0).mirror("YZ").translate((3.5, 2.0, 2.5)),
        ),
        ("rotate", make_box(10.0, 10.0, 10.0).rotate((0, 0, 0), (0, 0, 1), 37.0)),
    ]
    checked = 0
    for label, shape in shapes:
        checked += _planar_normal_checks(shape)
    assert checked >= 2


def _planar_normal_checks(shape: cadquery.Shape) -> int:
    infos = list_faces(shape)
    meshes = tessellate_faces(shape, 0.1, 0.1)
    assert len(infos) == len(meshes)
    checked = 0
    for info, mesh in zip(infos, meshes):
        if info.surface_type != "plane":
            continue
        checked += 1
        assert info.normal is not None
        assert math.isclose(math.sqrt(sum(c * c for c in info.normal)), 1.0, abs_tol=1e-9)
        assert mesh.normals.size, f"plane face {info.index} has empty mesh"
        mean = mesh.normals.mean(axis=0)
        assert info.normal == pytest.approx(tuple(float(c) for c in mean), abs=1e-6)
        _assert_outward_normal(shape, mesh, info.normal)
    return checked


def _largest_triangle_centroid(mesh) -> np.ndarray:
    areas = [
        0.5
        * float(np.linalg.norm(np.cross(vb - va, vc - va)))
        for va, vb, vc in (
            (mesh.vertices[a], mesh.vertices[b], mesh.vertices[c])
            for a, b, c in mesh.triangles
        )
    ]
    a, b, c = mesh.triangles[int(np.argmax(areas))]
    return (mesh.vertices[a] + mesh.vertices[b] + mesh.vertices[c]) / 3.0


def _assert_outward_normal(
    shape: cadquery.Shape,
    mesh,
    normal: tuple[float, float, float],
) -> None:
    solid = shape.Solids()[0].wrapped if not isinstance(shape, cadquery.Solid) else shape.wrapped
    centroid = _largest_triangle_centroid(mesh)
    point = centroid + np.asarray(normal, dtype=np.float64) * 1e-3
    classifier = BRepClass3d_SolidClassifier(solid)
    classifier.Perform(gp_Pnt(*point), 1e-6)
    assert classifier.State() == TopAbs_State.TopAbs_OUT
    inside = centroid - np.asarray(normal, dtype=np.float64) * 1e-3
    classifier.Perform(gp_Pnt(*inside), 1e-6)
    assert classifier.State() == TopAbs_State.TopAbs_IN


def test_chamfer_face_normals_all_outward():
    boxes = cadquery.Workplane("XY").box(12.0, 8.0, 10.0).val()
    shape = _to_shape(boxes.chamfer(2.0, None, boxes.edges(">Z")))
    faces = list_faces(shape)
    assert len(faces) == 10
    assert all(f.surface_type == "plane" for f in faces)
    meshes = tessellate_faces(shape, 0.1, 0.1)
    for info, mesh in zip(faces, meshes):
        assert info.normal is not None
        _assert_outward_normal(shape, mesh, info.normal)


def test_surface_type_classification():
    cases = [
        (
            "frustum",
            _to_shape(cadquery.Solid.makeCone(3.0, 0.0, 6.0)),
            {"cone", "plane"},
        ),
        ("torus", _to_shape(cadquery.Solid.makeTorus(6.0, 2.0)), {"torus"}),
        ("sphere", _to_shape(make_sphere(8.0)), {"sphere"}),
        (
            "loft",
            _to_shape(
                cadquery.Workplane("XY").circle(2.0).workplane(offset=4.0).rect(3.0, 3.0).loft(ruled=False)
            ),
            {"bspline"},
        ),
    ]
    for label, shape, expected in cases:
        kinds = {f.surface_type for f in list_faces(shape)}
        assert expected <= kinds, f"{label}: {kinds}"
    frustum = _to_shape(cadquery.Solid.makeCone(3.0, 0.0, 6.0))
    cone_faces = [f for f in list_faces(frustum) if f.surface_type == "cone"]
    assert cone_faces[0].radius == pytest.approx(3.0)
    assert cone_faces[0].axis == pytest.approx((0.0, 0.0, 1.0), abs=1e-9)
    torus = _to_shape(cadquery.Solid.makeTorus(6.0, 2.0))
    torus_faces = [f for f in list_faces(torus) if f.surface_type == "torus"]
    assert torus_faces[0].radius == pytest.approx(2.0)
    spheres = [f for f in list_faces(_to_shape(make_sphere(8.0))) if f.surface_type == "sphere"]
    assert spheres[0].radius == pytest.approx(8.0)


def test_revolved_dome_has_plane_and_revolution():
    dome = _to_shape(
        cadquery.Workplane("XZ")
        .moveTo(0.0, 0.0)
        .lineTo(8.0, 0.0)
        .threePointArc((5.656854249492381, 5.656854249492381), (0.0, 8.0))
        .close()
        .revolve(360.0, (0, 0), (0, 1))
    )
    kinds = {f.surface_type for f in list_faces(dome)}
    # the arc has radius 8 centered on the revolve axis, so it produces a
    # genuine sphere surface; a non-circular (ellipse) arc yields "other"
    assert kinds == {"plane", "sphere"}
    revolved = _to_shape(
        cadquery.Workplane("XZ")
        .moveTo(8.0, 0.0)
        .ellipseArc(8.0, 5.0, 0.0, 90.0)
        .lineTo(0.0, 0.0)
        .close()
        .revolve(360.0, (0, 0), (0, 1))
    )
    assert {f.surface_type for f in list_faces(revolved)} == {"plane", "other"}


def _build_two_box_compound() -> cadquery.Shape:
    a = make_box(10.0, 20.0, 30.0).translate((-5.0, -10.0, 0.0))  # center (0, 0, 15)
    b = a.translate((50.0, 0.0, 0.0))  # center (55, 10, 15)
    return cadquery.Compound.makeCompound([a, b])


_TRANSLATE_FRAMES = {
    (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
    (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
}
_ROTATE_FRAMES = {
    (math.sqrt(0.5), math.sqrt(0.5), 0.0),
    (math.sqrt(0.5), -math.sqrt(0.5), 0.0),
    (-math.sqrt(0.5), math.sqrt(0.5), 0.0),
    (-math.sqrt(0.5), -math.sqrt(0.5), 0.0),
    (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
}


def _assert_moved_consistency(
    plain: cadquery.Shape,
    moved: cadquery.Shape,
    apply,
    frames,
) -> None:
    plain_faces = list_faces(plain)
    moved_faces = list_faces(moved)
    assert len(plain_faces) == len(moved_faces) == 12
    plain_meshes = tessellate_faces(plain, 0.1, 0.1)
    moved_meshes = tessellate_faces(moved, 0.1, 0.1)
    for plain_info, moved_info, plain_mesh, moved_mesh in zip(
        plain_faces, moved_faces, plain_meshes, moved_meshes
    ):
        assert moved_info.surface_type == plain_info.surface_type == "plane"
        assert moved_info.normal is not None
        moved_mean = tuple(float(c) for c in moved_mesh.normals.mean(axis=0))
        assert math.isclose(math.sqrt(sum(c * c for c in moved_mean)), 1.0, abs_tol=1e-6)
        matches = [
            frame
            for frame in frames
            if all(abs(moved_mean[i] - frame[i]) <= 1e-6 for i in range(3))
        ]
        assert len(matches) == 1, f"mesh mean {moved_mean} not in frame set"
        expected = apply(tuple(float(c) for c in plain_mesh.normals.mean(axis=0)))
        assert moved_info.normal == pytest.approx(expected, abs=1e-6)
        assert moved_mean == pytest.approx(tuple(float(c) for c in expected), abs=1e-6)
        if len(plain_mesh.vertices) and len(moved_mesh.vertices):
            moved_min, moved_max = moved_info.bbox
            bb = moved.BoundingBox()
            axis_bounds = (
                (0, moved_min[0], moved_max[0]),
                (0, bb.xmin, bb.xmax),
                (1, moved_min[1], moved_max[1]),
                (1, bb.ymin, bb.ymax),
                (2, moved_min[2], moved_max[2]),
                (2, bb.zmin, bb.zmax),
            )
            for v in moved_mesh.vertices:
                for axis, lo, hi in axis_bounds:
                    assert lo - 1e-3 <= v[axis] <= hi + 1e-3


def test_moved_compound_translate_normals_consistent():
    plain = _build_two_box_compound()
    moved = plain.moved(
        cadquery.Location(cadquery.Vector(50.0, 0.0, 0.0))
    )

    def translate_normal(normal):
        return normal

    _assert_moved_consistency(plain, moved, translate_normal, _TRANSLATE_FRAMES)
    # regression guard: with normals taken straight from face locations (no
    # mesh-side transform) the moved compound's Ax+Y-A faces read wrong
    moved_normals = {f.normal for f in list_faces(moved)}
    assert moved_normals == _TRANSLATE_FRAMES


def test_moved_compound_rotate_normals_consistent():
    plain = _build_two_box_compound()
    moved = plain.moved(
        cadquery.Location(cadquery.Vector(0.0, 0.0, 0.0), cadquery.Vector(0.0, 0.0, 1.0), 45.0)
    )

    def rotate_normal(normal):
        nx, ny, nz = normal
        s = math.sqrt(0.5)
        return (nx * s - ny * s, nx * s + ny * s, nz)

    _assert_moved_consistency(plain, moved, rotate_normal, _ROTATE_FRAMES)


def test_moved_shape_vertices_fill_moved_bounding_box():
    moved = make_box(4.0, 4.0, 4.0).moved(
        cadquery.Location(cadquery.Vector(5.0, 5.0, 5.0), cadquery.Vector(0.0, 0.0, 1.0), 30.0)
    )
    bb = moved.BoundingBox()
    for mesh in tessellate_faces(moved, 0.2, 0.2):
        for vertex in mesh.vertices:
            assert bb.xmin - 1e-3 <= vertex[0] <= bb.xmax + 1e-3
            assert bb.ymin - 1e-3 <= vertex[1] <= bb.ymax + 1e-3
            assert bb.zmin - 1e-3 <= vertex[2] <= bb.zmax + 1e-3
    face_infos = list_faces(moved)
    for info, mesh in zip(face_infos, tessellate_faces(moved, 0.2, 0.2)):
        (fmin, fmax) = info.bbox
        for vertex in mesh.vertices:
            for axis in range(3):
                assert fmin[axis] - 1e-3 <= vertex[axis] <= fmax[axis] + 1e-3
