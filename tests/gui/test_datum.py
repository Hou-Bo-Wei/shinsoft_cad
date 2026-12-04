"""Tests for DatumDisplay and Scene datum integration."""

from __future__ import annotations

import math

import numpy as np
import pytest

from shincad.gui.datum import (
    AXIS_COLORS,
    DEFAULT_HALF_EXTENT,
    ORIGIN_COLOR,
    PLANE_COLORS,
    DatumDisplay,
)
from shincad.gui.scene import Scene
from shincad.kernel.primitives import make_box

KINDS = ("origin", "axes", "planes")


def _renderer_actors(renderer):
    collection = renderer.GetActors()
    collection.InitTraversal()
    actors = []
    while True:
        actor = collection.GetNextItemAsObject()
        if actor is None:
            break
        actors.append(actor)
    return actors


def _color_key(color) -> tuple[int, int, int]:
    """VTK stores colors as 0..255 float; map to 0..255 int key."""
    return tuple(int(round(255.0 * component)) for component in color)  # type: ignore[return-value]


def _props(actor):
    return actor.GetProperty()


def _fill_key(color) -> tuple:
    return tuple(round(value, 4) for value in color)


def _is_fill(actor) -> bool:
    """Fill actor: polydata has polygon cells (border has only lines)."""
    return actor.GetMapper().GetInput().GetPolys().GetNumberOfCells() > 0


def _is_border(actor) -> bool:
    return actor.GetMapper().GetInput().GetLines().GetNumberOfCells() > 0


@pytest.fixture
def datum():
    import vtk

    renderer = vtk.vtkRenderer()
    return DatumDisplay(renderer), renderer


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


def test_default_visibility_all_true(datum):
    display, _ = datum
    for kind in KINDS:
        assert display.is_visible(kind) is True


@pytest.mark.parametrize("kind", ["origin", "axes", "planes"])
def test_set_visible_roundtrip_and_errors(datum, kind):
    display, _ = datum
    assert display.set_visible(kind, False) is False
    assert display.is_visible(kind) is False
    assert display.group_actors(kind)[0].GetVisibility() == 0
    assert display.set_visible(kind, True) is True
    assert display.is_visible(kind) is True
    assert display.group_actors(kind)[0].GetVisibility() == 1


@pytest.mark.parametrize("bad", ["bogus", "", "ORIGIN"])
def test_unknown_kind_raises(datum, bad):
    display, _ = datum
    with pytest.raises(ValueError):
        display.set_visible(bad, True)
    with pytest.raises(ValueError):
        display.is_visible(bad)
    with pytest.raises(ValueError):
        display.group_actors(bad)


@pytest.mark.parametrize("bad", ["0", -1.0, float("nan"), float("inf"), float("-inf")])
def test_set_size_invalid_values_raise(datum, bad):
    display, _ = datum
    before = display.half_extent
    with pytest.raises(ValueError):
        display.set_size(bad)
    assert display.half_extent == before


def test_actor_counts(datum):
    display, renderer = datum
    assert len(display.all_actors()) == 10
    assert len(display.group_actors("origin")) == 1
    assert len(display.group_actors("axes")) == 3
    assert len(display.group_actors("planes")) == 6
    assert len(_renderer_actors(renderer)) == 10


def test_all_actors_use_bounds_off_and_not_pickable(datum):
    display, _ = datum
    for actor in display.all_actors():
        assert actor.GetUseBounds() == 0
        assert actor.GetPickable() == 0


def test_plane_fill_geometry(datum):
    display, _ = datum
    fills = [actor for actor in display.group_actors("planes") if _is_fill(actor)]
    assert len(fills) == 3
    polydata = fills[0].GetMapper().GetInput()
    assert polydata.GetNumberOfPoints() == 4
    assert polydata.GetNumberOfCells() == 1


def test_plane_fill_spans_correct_axis(datum):
    display, _ = datum
    fills = [actor for actor in display.group_actors("planes") if _is_fill(actor)]
    # Order of construction: top, front, right.
    fixed_axis = {"top": 2, "front": 1, "right": 0}
    for fill_actor, (kind, axis) in zip(fills, fixed_axis.items()):
        polydata = fill_actor.GetMapper().GetInput()
        points = polydata.GetPoints()
        for index in range(points.GetNumberOfPoints()):
            value = points.GetPoint(index)
            assert value[axis] == pytest.approx(0.0)
        for other_axis in range(3):
            if other_axis != axis:
                values = [points.GetPoint(index)[other_axis] for index in range(4)]
                expected = [-display.half_extent, -display.half_extent,
                            display.half_extent, display.half_extent]
                assert sorted(values) == pytest.approx(expected)


def test_plane_border_has_four_line_cells(datum):
    display, _ = datum
    borders = [actor for actor in display.group_actors("planes") if _is_border(actor)]
    assert len(borders) == 3
    for border_actor in borders:
        polydata = border_actor.GetMapper().GetInput()
        assert polydata.GetNumberOfCells() == 4
        assert _props(border_actor).GetLineWidth() == pytest.approx(1.0)


def test_axes_colors_and_geometry(datum):
    display, _ = datum
    axes = display.group_actors("axes")
    assert len(axes) == 3
    keys = [_color_key(AXIS_COLORS[key]) for key in ("x", "y", "z")]
    for actor, key in zip(axes, keys):
        color = _props(actor).GetColor()
        assert _color_key(color) == pytest.approx(key, rel=1e-6)
        assert _props(actor).GetLineWidth() == pytest.approx(2.0)

    extent = display.half_extent
    endpoints = {
        "x": (1.25 * extent, 0.0, 0.0),
        "y": (0.0, 1.25 * extent, 0.0),
        "z": (0.0, 0.0, 1.25 * extent),
    }
    for actor, (key, endpoint) in zip(axes, endpoints.items()):
        polydata = actor.GetMapper().GetInput()
        point = polydata.GetPoints().GetPoint(1)
        assert point == pytest.approx(endpoint)
        assert point["xyz".index(key)] == pytest.approx(1.25 * extent)


def test_origin_sphere_geometry_and_color(datum):
    display, _ = datum
    origin_actor = display.group_actors("origin")[0]
    bounds = origin_actor.GetMapper().GetInput().GetBounds()
    radius = 0.018 * display.half_extent
    assert (bounds[1] - bounds[0]) == pytest.approx(2 * radius, rel=2e-2)
    assert (bounds[3] - bounds[2]) == pytest.approx(2 * radius, rel=2e-2)
    assert (bounds[5] - bounds[4]) == pytest.approx(2 * radius, rel=2e-2)
    color = _props(origin_actor).GetColor()
    assert _color_key(color) == pytest.approx(_color_key(ORIGIN_COLOR), rel=1e-3)


def test_plane_fill_and_border_colors(datum):
    display, _ = datum
    fills = [a for a in display.group_actors("planes") if _is_fill(a)]
    borders = [a for a in display.group_actors("planes") if _is_border(a)]
    for actor, kind in zip(fills, ("top", "front", "right")):
        fill_color, border_color = PLANE_COLORS[kind]
        got_fill = [int(round(255 * c)) for c in _props(actor).GetColor()]
        want_fill = [int(round(255 * c)) for c in fill_color]
        assert got_fill == want_fill
        assert _props(actor).GetOpacity() == pytest.approx(0.07)
        border_actor = borders[("top", "front", "right").index(kind)]
        got_border = [int(round(255 * c)) for c in _props(border_actor).GetColor()]
        want_border = [int(round(255 * c)) for c in border_color]
        assert got_border == want_border
        assert _props(border_actor).GetOpacity() == pytest.approx(0.55)


def test_visibility_survives_set_size(datum):
    display, _ = datum
    display.set_visible("planes", False)
    display.set_visible("origin", False)
    display.set_size(80.0)
    assert display.is_visible("planes") is False
    assert display.is_visible("origin") is False
    assert display.is_visible("axes") is True
    assert display.half_extent == 80.0


def test_rebuild_leaves_no_dead_handles(datum):
    """set_size() rebuilds: the new actor lists replace the old ones."""
    display, renderer = datum
    display.set_visible("axes", False)
    display.set_size(80.0)
    display.set_size(40.0)
    assert len(display.all_actors()) == 10
    assert len(_renderer_actors(renderer)) == 10
    for kind, count in (("origin", 1), ("axes", 3), ("planes", 6)):
        group = display.group_actors(kind)
        assert len(group) == count
        for actor in group:
            assert actor.GetVisibility() == (kind != "axes")
    # Only live actors are in the renderer.
    for actor in _renderer_actors(renderer):
        assert any(actor is live for live in display.all_actors())
    # The new geometry really is the new size (axes reach 1.25 * 40 = 50).
    axes_end = display.group_actors("axes")[0].GetMapper().GetInput().GetPoints().GetPoint(1)
    assert max(axes_end) == pytest.approx(1.25 * 40.0)


def test_default_half_extent():
    assert DEFAULT_HALF_EXTENT == 50.0


# ---------------------------------------------------------------------------
# Scene integration
# ---------------------------------------------------------------------------


def test_scene_model_bounds_empty_is_none():
    scene = Scene()
    assert scene.model_bounds() is None
    assert scene.datum.half_extent == 50.0


def test_scene_model_bounds_after_box():
    scene = Scene()
    scene.show_shape(make_box(100, 60, 40))
    assert scene.model_bounds() == (0.0, 100.0, 0.0, 60.0, 0.0, 40.0)
    assert scene.datum.half_extent == pytest.approx(110.0)


def test_scene_clear_restores_default_datum_size():
    scene = Scene()
    scene.show_shape(make_box(100, 60, 40))
    scene.clear()
    assert scene.model_bounds() is None
    assert scene.datum.half_extent == 50.0
    scene.show_shape(make_box(5, 5, 5))
    assert scene.datum.half_extent == pytest.approx(10.0)


def test_zero_extent_shape_does_not_raise():
    """A degenerate shape has an all-zero bounds; set_size must clamp to the
    lower bound instead of feeding 0 into the VTK scale and raising."""
    scene = Scene()
    import vtk

    poly = vtk.vtkPolyData()
    points = vtk.vtkPoints()
    for point in ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)):
        points.InsertNextPoint(*point)
    poly.SetPoints(points)

    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(poly)
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    scene.renderer.AddActor(actor)
    scene._actors.append(actor)

    scene.update_datum_size()
    assert scene.datum.half_extent == pytest.approx(10.0)


def test_scene_clear_removes_only_model_actors():
    scene = Scene()
    scene.show_shape(make_box(100, 60, 40))
    scene.clear()
    remaining = _renderer_actors(scene.renderer)
    datum_actors = {id(actor) for actor in scene.datum.all_actors()}
    assert len(remaining) == 10
    assert all(id(actor) in datum_actors for actor in remaining)


@pytest.mark.parametrize("view", ["iso", "top"])
def test_datum_actors_do_not_affect_camera_fit(view):
    hidden = Scene()
    visible = Scene()
    for scene in (hidden, visible):
        scene.show_shape(make_box(20, 15, 10))
    for kind in KINDS:
        hidden.datum.set_visible(kind, False)
    hidden.set_view(view)
    visible.set_view(view)
    camera_hidden = hidden.renderer.GetActiveCamera()
    camera_visible = visible.renderer.GetActiveCamera()
    assert camera_hidden.GetPosition() == camera_visible.GetPosition()
    assert camera_hidden.GetFocalPoint() == camera_visible.GetFocalPoint()
    assert camera_hidden.GetParallelScale() == camera_visible.GetParallelScale()
    hidden.fit()
    visible.fit()
    assert camera_hidden.GetPosition() == camera_visible.GetPosition()
    assert camera_hidden.GetFocalPoint() == camera_visible.GetFocalPoint()
    assert camera_hidden.GetParallelScale() == camera_visible.GetParallelScale()


# ---------------------------------------------------------------------------
# Pixel tests
# ---------------------------------------------------------------------------


def _top_camera(scene: Scene, scale: float) -> None:
    camera = scene.renderer.GetActiveCamera()
    camera.ParallelProjectionOn()
    camera.SetPosition(0.0, 0.0, 250.0)
    camera.SetFocalPoint(0.0, 0.0, 0.0)
    camera.SetViewUp(0.0, 1.0, 0.0)
    camera.SetParallelScale(scale)
    camera.SetClippingRange(200.0, 300.0)


def _box_behind_camera(scene: Scene) -> None:
    camera = scene.renderer.GetActiveCamera()
    camera.ParallelProjectionOn()
    camera.SetPosition(15.0, -160.0, 10.0)
    camera.SetFocalPoint(15.0, 0.0, 10.0)
    camera.SetViewUp(0.0, 0.0, 1.0)
    camera.SetParallelScale(25.0)
    camera.SetClippingRange(100.0, 400.0)


def _render_pixels(scene: Scene, tmp_path, name: str):
    path = tmp_path / f"{name}.png"
    scene.render_to_png(path, size=(800, 600))
    _, pixels = _load_png(path)
    return pixels


def _load_png(path):
    import vtk

    reader = vtk.vtkPNGReader()
    reader.SetFileName(str(path))
    reader.Update()
    data = reader.GetOutput()
    dims = data.GetDimensions()
    arr = np.frombuffer(data.GetPointData().GetScalars(), dtype=np.uint8)
    return dims, arr.reshape(dims[1], dims[0], -1)


def test_planes_toggle_changes_top_view_pixels(tmp_path):
    scene = Scene()
    scene.show_shape(make_box(10, 10, 10))
    _top_camera(scene, scale=60.0)
    on = _render_pixels(scene, tmp_path, "planes_on")
    scene.datum.set_visible("planes", False)
    off = _render_pixels(scene, tmp_path, "planes_off")

    # Empirical top-view mapping: origin at (row 300, col 400), 5 px/unit.
    # The top plane fill (y 0..12) spans rows 239..300, cols 340..460;
    # (250, 440) lies inside the fill and off the model box, (250, 60) is
    # pure background on the same row.
    assert (np.abs(on[250, 440, :3].astype(int) - off[250, 440, :3].astype(int)) >= 5).any()
    # Background varies horizontally by at most 1 unit of dithering.
    assert np.abs(off[250, 440, :3].astype(int) - off[250, 60, :3].astype(int)).max() <= 1
    assert np.abs(on[250, 60, :3].astype(int) - off[250, 60, :3].astype(int)).max() <= 1
    diff = np.any(on[:, :, :3] != off[:, :, :3], axis=2)
    assert diff.mean() > 0.02


def test_origin_toggle_changes_pixels(tmp_path):
    scene = Scene()
    scene.show_shape(make_box(10, 10, 10))
    _top_camera(scene, scale=60.0)
    scene.datum.set_visible("planes", False)
    scene.datum.set_visible("axes", False)
    on = _render_pixels(scene, tmp_path, "origin_on")
    scene.datum.set_visible("origin", False)
    off = _render_pixels(scene, tmp_path, "origin_off")
    # absolute difference: under the light kit the sphere is darker than the box in some pixels and lighter in others
    diff = np.abs(on[:, :, :3].astype(int) - off[:, :, :3].astype(int))
    assert diff.sum() > 120
    assert diff[295:306, 395:406].sum() >= 60


def test_axes_toggle_changes_pixels(tmp_path):
    scene = Scene()
    scene.show_shape(make_box(10, 10, 10))
    _top_camera(scene, scale=60.0)
    scene.datum.set_visible("planes", False)
    scene.datum.set_visible("origin", False)
    on = _render_pixels(scene, tmp_path, "axes_on")
    scene.datum.set_visible("axes", False)
    off = _render_pixels(scene, tmp_path, "axes_off")
    diff = (on[:, :, :3].astype(int) - off[:, :, :3].astype(int)).astype(int)
    # Axes lines are darker than the background: the signed sum is negative.
    assert np.abs(diff).sum() > 350


def test_plane_in_front_of_translated_box(tmp_path):
    scene = Scene()
    scene.show_shape(make_box(30, 20, 20).translate((0.0, 60.0, 0.0)))
    _box_behind_camera(scene)
    on = _render_pixels(scene, tmp_path, "plane_on")
    scene.datum.set_visible("planes", False)
    off = _render_pixels(scene, tmp_path, "plane_off")

    # Empirical box-behind mapping: col=400+(x-15)*12, row=300+(z-10)*12.
    # The front plane (y=60) sits between camera and box and must tint the
    # box pixels at (300, 400), while (450, 100) shows pure plane tint.
    box_center_on = on[300, 400, :3].astype(int)
    box_center_off = off[300, 400, :3].astype(int)
    delta = np.abs(box_center_on - box_center_off)
    assert (delta > 2).any(), f"plane did not tint box pixels: {box_center_on} vs {box_center_off}"
    assert (delta <= 30).all(), f"plane tint too strong: {delta}"

    plane_only_on = on[450, 100, :3].astype(int)
    plane_only_off = off[450, 100, :3].astype(int)
    assert (np.abs(plane_only_on - plane_only_off) > 2).any()

    tint = np.abs(box_center_on - plane_only_on)
    assert (tint >= 15).any(), f"box tint vs plane only insufficient: {tint}"
