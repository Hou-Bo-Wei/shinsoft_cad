"""Pure 2D helpers of the sketch editor: hit tests, snapping, inference, picking math."""

from __future__ import annotations

import math

import pytest

vtk = pytest.importorskip("vtk")

from shincad.gui.sketch.geometry2d import (  # noqa: E402
    Snap,
    arc_polyline,
    axis_inference,
    circle_polyline,
    entity_anchor,
    entity_polyline,
    hit_test,
    pick,
    point_arc_distance,
    point_segment_distance,
    snap_point,
)
from shincad.gui.sketch.picking import PlaneProjector, ray_plane_intersection  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402


def _sketch() -> Sketch:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_line_xy(0, 0, 40, 0)
    sketch.add_circle_xy(20, 20, 5)
    return sketch


def test_point_segment_distance_clamps_to_the_ends():
    assert point_segment_distance((5, 3), (0, 0), (10, 0)) == pytest.approx(3)
    assert point_segment_distance((-3, 4), (0, 0), (10, 0)) == pytest.approx(5)
    assert point_segment_distance((1, 1), (2, 2), (2, 2)) == pytest.approx(math.sqrt(2))


def test_arc_distance_respects_the_swept_span():
    # quarter arc from (10, 0) to (0, 10) around the origin
    assert point_arc_distance((7.07, 7.07), (0, 0), (10, 0), (0, 10)) == pytest.approx(0, abs=0.01)
    # the opposite side of the circle is off the arc: nearest end point counts
    assert point_arc_distance((-10, 0), (0, 0), (10, 0), (0, 10)) == pytest.approx(math.hypot(10, 10), abs=1e-6)


def test_hit_test_prefers_points_then_nearest_edge():
    sketch = _sketch()
    near_end = hit_test(sketch, (0.2, 0.1), 1.0)
    assert near_end[0].kind == "point"
    assert {h.kind for h in near_end} == {"point", "line"}
    assert pick(sketch, (20, 0.3), 1.0) == "ln1"
    assert pick(sketch, (25.2, 20), 1.0) == "ci1"  # on the circle edge
    assert pick(sketch, (20, 20), 1.0) == "pt3"  # centre point wins over nothing else
    assert pick(sketch, (100, 100), 1.0) is None
    assert pick(sketch, (20, 0.3), 1.0, kinds=("circle",)) is None


def test_snap_point_finds_existing_points_and_the_virtual_origin():
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_line_xy(10, 0, 40, 0)
    assert snap_point(sketch, (10.5, 0.2), 1.0).point_id == "pt1"
    origin = snap_point(sketch, (0.4, -0.3), 1.0)
    assert origin == Snap("origin", (0.0, 0.0), None)
    assert snap_point(sketch, (25, 5), 1.0) is None
    assert snap_point(sketch, (10.5, 0.2), 1.0, exclude=frozenset({"pt1"})) is None


def test_snap_origin_becomes_a_real_point_once_it_exists():
    sketch = Sketch(SketchPlane.named("top"))
    point_id = sketch.add_point(0, 0)
    snap = snap_point(sketch, (0.1, 0.1), 1.0)
    assert snap == Snap("point", (0.0, 0.0), point_id)


@pytest.mark.parametrize(
    ("end", "expected"),
    [((10, 0.3), "horizontal"), ((10, -0.3), "horizontal"), ((0.4, 10), "vertical"), ((10, 10), None), ((10, 0.6), None)],
)
def test_axis_inference_uses_a_three_degree_window(end, expected):
    assert axis_inference((0, 0), end) == expected


def test_axis_inference_ignores_degenerate_segments():
    assert axis_inference((1, 1), (1, 1)) is None


def test_polylines_and_anchors():
    sketch = _sketch()
    assert entity_polyline(sketch, "ln1") == [(0, 0), (40, 0)]
    circle = entity_polyline(sketch, "ci1")
    assert len(circle) > 20 and circle[0] == pytest.approx(circle[-1])
    assert entity_anchor(sketch, "ln1") == (20, 0)
    arc = arc_polyline((0, 0), (10, 0), (0, 10))
    assert arc[0] == (10, 0) and arc[-1] == (0, 10)
    assert all(math.hypot(x, y) == pytest.approx(10) for x, y in arc)
    assert len(circle_polyline((0, 0), 1, 8)) == 9


def test_ray_plane_intersection():
    hit = ray_plane_intersection((0, 0, 10), (0, 0, -1), (0, 0, 0), (0, 0, 1))
    assert hit == pytest.approx((0, 0, 0))
    assert ray_plane_intersection((0, 0, 10), (1, 0, 0), (0, 0, 0), (0, 0, 1)) is None


def _renderer(plane: SketchPlane, size=(400, 300)):
    """(window, renderer); the window must stay referenced while the renderer is used."""
    renderer = vtk.vtkRenderer()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(*size)
    window.AddRenderer(renderer)
    camera = renderer.GetActiveCamera()
    camera.ParallelProjectionOn()
    focal = plane.to_3d(0, 0)
    normal = plane.normal
    camera.SetFocalPoint(*focal)
    camera.SetPosition(*(focal[i] + normal[i] * 300 for i in range(3)))
    camera.SetViewUp(*plane.y_dir)
    camera.SetParallelScale(50)
    window.Render()
    return window, renderer


@pytest.mark.parametrize("name", ["top", "front", "right"])
def test_projector_round_trips_through_every_standard_plane(name):
    plane = SketchPlane.named(name)
    window, renderer = _renderer(plane)
    projector = PlaneProjector(renderer, plane)
    for u, v in [(0, 0), (12.5, -7.25), (-30, 20)]:
        x, y = projector.to_display(u, v)
        back = projector.to_plane(x, y)
        assert back == pytest.approx((u, v), abs=1e-6)


def test_projector_axes_match_the_screen_and_scale_matches_the_zoom():
    plane = SketchPlane.named("front")
    window, renderer = _renderer(plane)
    projector = PlaneProjector(renderer, plane)
    x0, y0 = projector.to_display(0, 0)
    x1, y1 = projector.to_display(10, 0)
    x2, y2 = projector.to_display(0, 10)
    assert x1 > x0 and y1 == pytest.approx(y0)  # sketch x is screen right
    assert y2 > y0 and x2 == pytest.approx(x0)  # sketch y is screen up
    # parallel scale 50 mm over a 300 px high window
    assert projector.mm_per_pixel() == pytest.approx(100.0 / 300.0, rel=1e-3)
