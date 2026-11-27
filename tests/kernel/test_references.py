"""Persistent face/edge/vertex references (selector specs that survive a rebuild)."""

from __future__ import annotations

import math

import cadquery
import pytest

from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import SelectorError
from shincad.kernel.primitives import make_box, make_cylinder
from shincad.kernel.references import (
    StaleReferenceError,
    edge_line,
    edge_reference,
    face_axis_line,
    face_plane_frame,
    face_reference,
    offset_frame,
    plane_frame,
    plane_intersection_line,
    resolve_edge_reference,
    resolve_face_reference,
    resolve_vertex_reference,
    standard_plane_frame,
    vertex_reference,
)
from shincad.kernel.selectors import select_faces, validate_selector
from shincad.kernel.topology import list_edges, list_faces


def _solid(result) -> cadquery.Shape:
    return result if isinstance(result, cadquery.Shape) else result.val()


def _block_with_hole() -> cadquery.Shape:
    return _solid(cut(make_box(40, 30, 10), make_cylinder(5, 20, center=(20, 15, -5))))


def _two_holes() -> cadquery.Shape:
    body = _solid(cut(make_box(60, 30, 10), make_cylinder(5, 20, center=(15, 15, -5))))
    return _solid(cut(body, make_cylinder(3, 20, center=(45, 15, -5))))


def _stepped() -> cadquery.Shape:
    return _solid(fuse(make_box(40, 30, 10), make_box(20, 30, 10).translate((0, 0, 10))))


@pytest.mark.parametrize(
    "factory",
    [
        lambda: make_box(10, 20, 30),
        lambda: make_cylinder(5, 20),
        _block_with_hole,
        _two_holes,
        _stepped,
    ],
    ids=["box", "cylinder", "hole", "two-holes", "stepped"],
)
def test_every_face_and_edge_round_trips(factory):
    shape = factory()
    for info in list_faces(shape):
        spec = face_reference(shape, info.index)
        validate_selector("face", spec)
        assert resolve_face_reference(shape, spec) == info.index
    for info in list_edges(shape):
        spec = edge_reference(shape, info.index)
        assert resolve_edge_reference(shape, spec) == info.index


def test_vertices_round_trip():
    shape = _block_with_hole()
    for index in range(len(shape.Vertices())):
        assert resolve_vertex_reference(shape, vertex_reference(shape, index)) == index


def test_reference_follows_a_changed_dimension():
    short = make_box(40, 30, 10)
    top = next(f.index for f in list_faces(short) if f.normal and f.normal[2] > 0.9)
    spec = face_reference(short, top)
    tall = make_box(40, 30, 25)
    index = resolve_face_reference(tall, spec)
    info = list_faces(tall)[index]
    assert info.normal == pytest.approx((0, 0, 1))
    assert info.center[2] == pytest.approx(25)


def test_reference_to_the_right_one_of_two_parallel_faces():
    shape = _stepped()
    tops = sorted(
        (f for f in list_faces(shape) if f.normal and f.normal[2] > 0.9), key=lambda f: f.center[2]
    )
    assert len(tops) == 2
    for info in tops:
        assert resolve_face_reference(shape, face_reference(shape, info.index)) == info.index


def test_hole_wall_follows_a_bigger_diameter():
    shape = _two_holes()
    wall = next(f for f in list_faces(shape) if f.surface_type == "cylinder" and f.radius == pytest.approx(3))
    spec = face_reference(shape, wall.index)
    wide = _solid(
        cut(
            _solid(cut(make_box(60, 30, 10), make_cylinder(5, 20, center=(15, 15, -5)))),
            make_cylinder(4, 20, center=(45, 15, -5)),
        )
    )
    index = resolve_face_reference(wide, spec)
    info = list_faces(wide)[index]
    assert info.surface_type == "cylinder"
    assert info.radius == pytest.approx(4)
    assert info.center[0] == pytest.approx(45)


def test_concentric_tube_walls_are_told_apart():
    tube = _solid(cut(make_cylinder(10, 20), make_cylinder(6, 30, center=(0, 0, -5))))
    for info in list_faces(tube):
        assert resolve_face_reference(tube, face_reference(tube, info.index)) == info.index


def test_removed_face_gives_a_clear_message():
    shape = _block_with_hole()
    wall = next(f.index for f in list_faces(shape) if f.surface_type == "cylinder")
    spec = face_reference(shape, wall)
    with pytest.raises(StaleReferenceError, match="找不到先前選取的面"):
        resolve_face_reference(make_box(40, 30, 10), spec)


def test_removed_edge_gives_a_clear_message():
    shape = _block_with_hole()
    circle = next(e.index for e in list_edges(shape) if e.curve_type == "circle")
    with pytest.raises(StaleReferenceError, match="找不到先前選取的邊"):
        resolve_edge_reference(make_box(40, 30, 10), edge_reference(shape, circle))


def test_no_solid_gives_a_clear_message():
    with pytest.raises(StaleReferenceError, match="沒有可供參照的實體"):
        resolve_face_reference(None, {"filters": []})


def test_nearest_pick_in_selector_spec():
    box = make_box(10, 10, 10)
    spec = {"filters": [{"type": "plane"}], "pick": {"nearest": [5, 5, 10]}}
    (index,) = select_faces(box, spec)
    assert list_faces(box)[index].normal == pytest.approx((0, 0, 1))
    with pytest.raises(SelectorError):
        validate_selector("face", {"filters": [], "pick": {"nearest": [1, 2]}})
    with pytest.raises(SelectorError):
        validate_selector("face", {"filters": [], "pick": {"nearest": [1, 2, 3], "nth": 0}})


def test_bad_index_is_reported():
    box = make_box(1, 1, 1)
    with pytest.raises(StaleReferenceError):
        face_reference(box, 99)
    with pytest.raises(StaleReferenceError):
        edge_reference(box, 99)
    with pytest.raises(StaleReferenceError):
        vertex_reference(box, 99)


def test_plane_frame_of_top_and_side_faces():
    box = make_box(40, 30, 10)
    faces = list_faces(box)
    top = next(f.index for f in faces if f.normal and f.normal[2] > 0.9)
    frame = face_plane_frame(box, top)
    assert frame.origin == pytest.approx((0, 0, 10))
    assert frame.x_dir == pytest.approx((1, 0, 0))
    assert frame.normal == pytest.approx((0, 0, 1))
    bottom = next(f.index for f in faces if f.normal and f.normal[2] < -0.9)
    assert face_plane_frame(box, bottom).normal == pytest.approx((0, 0, -1))
    for info in faces:
        f = face_plane_frame(box, info.index)
        assert f.normal == pytest.approx(info.normal, abs=1e-9)
        assert sum(a * b for a, b in zip(f.x_dir, f.y_dir)) == pytest.approx(0, abs=1e-12)
    side = next(f.index for f in faces if f.normal and f.normal[1] > 0.9)
    f = face_plane_frame(box, side)
    assert f.y_dir == pytest.approx((0, 0, 1))  # vertical faces keep Z up
    assert f.origin == pytest.approx((0, 30, 0))


def test_plane_frame_of_a_tilted_plane_is_orthonormal():
    n = (1 / math.sqrt(3),) * 3
    frame = plane_frame(n, (1, 2, 3))
    for v in (frame.x_dir, frame.y_dir, frame.normal):
        assert math.sqrt(sum(c * c for c in v)) == pytest.approx(1)
    assert frame.normal == pytest.approx(n)
    assert frame.x_dir[2] == pytest.approx(0)  # x stays horizontal


def test_non_planar_face_is_refused():
    cyl = make_cylinder(5, 10)
    wall = next(f.index for f in list_faces(cyl) if f.surface_type == "cylinder")
    with pytest.raises(StaleReferenceError, match="不是平面"):
        face_plane_frame(cyl, wall)


def test_standard_frames_match_the_sketch_planes():
    from shincad.sketch.plane import SketchPlane

    for name in ("top", "front", "right"):
        frame = standard_plane_frame(name)
        plane = SketchPlane.named(name)
        assert (frame.origin, frame.x_dir, frame.y_dir) == (plane.origin, plane.x_dir, plane.y_dir)
        assert frame.normal == pytest.approx(plane.normal)
    with pytest.raises(StaleReferenceError):
        standard_plane_frame("side")


def test_offset_frame_moves_along_the_normal():
    moved = offset_frame(standard_plane_frame("front"), 30)
    assert moved.origin == pytest.approx((0, -30, 0))  # the front normal is -Y
    assert offset_frame(standard_plane_frame("top"), -5).origin == pytest.approx((0, 0, -5))


def test_edge_line_and_face_axis_line():
    cyl = make_cylinder(5, 20, center=(3, 4, 0))
    wall = next(f.index for f in list_faces(cyl) if f.surface_type == "cylinder")
    point, direction = face_axis_line(cyl, wall)
    assert direction == pytest.approx((0, 0, 1))
    assert (point[0], point[1]) == pytest.approx((3, 4))
    line_edge = next(e.index for e in list_edges(cyl) if e.curve_type == "line")
    start, d = edge_line(cyl, line_edge)
    assert abs(d[2]) == pytest.approx(1)
    circle = next(e.index for e in list_edges(cyl) if e.curve_type == "circle")
    with pytest.raises(StaleReferenceError, match="不是直線"):
        edge_line(cyl, circle)
    box = make_box(1, 1, 1)
    with pytest.raises(StaleReferenceError, match="沒有軸線"):
        face_axis_line(box, 0)


def test_plane_intersection_line():
    point, direction = plane_intersection_line(standard_plane_frame("top"), standard_plane_frame("front"))
    assert abs(direction[0]) == pytest.approx(1)  # XY and XZ meet along X
    assert point == pytest.approx((0, 0, 0))
    shifted = offset_frame(standard_plane_frame("top"), 7)
    point, direction = plane_intersection_line(shifted, offset_frame(standard_plane_frame("right"), 3))
    assert point[2] == pytest.approx(7)
    assert point[0] == pytest.approx(3)
    with pytest.raises(StaleReferenceError, match="平行"):
        plane_intersection_line(standard_plane_frame("top"), shifted)


def test_rotate_frame_about_a_line():
    from shincad.kernel.references import rotate_frame_about_line

    top = standard_plane_frame("top")
    x_axis = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
    flat = rotate_frame_about_line(top, *x_axis, 0)
    assert flat.normal == pytest.approx((0, 0, 1))
    upright = rotate_frame_about_line(top, *x_axis, 90)
    assert upright.normal == pytest.approx((0, -1, 0))  # the front plane's normal
    tilted = rotate_frame_about_line(top, (5, 6, 7), (1, 0, 0), 45)
    assert tilted.origin == pytest.approx((5, 6, 7))
    assert tilted.normal == pytest.approx((0, -math.sin(math.radians(45)), math.cos(math.radians(45))))
    for v in (tilted.x_dir, tilted.y_dir):
        assert math.sqrt(sum(c * c for c in v)) == pytest.approx(1)
    with pytest.raises(StaleReferenceError, match="平行"):
        rotate_frame_about_line(top, (0, 0, 0), (0, 0, 1), 30)


def test_edge_between_two_faces_survives_a_big_dimension_change():
    short = make_box(40, 30, 10)
    top_front = next(
        e for e in list_edges(short)
        if e.curve_type == "line" and abs(e.direction[0]) > 0.9 and e.center[1] == pytest.approx(0) and e.center[2] == pytest.approx(10)
    )
    spec = edge_reference(short, top_front.index)
    assert "between_faces" in str(spec)
    tall = make_box(40, 30, 60)  # the edge moves 50 mm, the nearest other edge is only 10 mm away
    found = list_edges(tall)[resolve_edge_reference(tall, spec)]
    assert found.center == pytest.approx((20, 0, 60))
