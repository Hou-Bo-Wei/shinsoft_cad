"""Picking in a view and the dimension / centre line the picks mean."""

from __future__ import annotations

import math

import pytest
from drawing_helpers import make_assembly_file, make_dimensioned_plate

from shincad.core.session import Session
from shincad.drawing.fileio import new_drawing_document
from shincad.drawing.picking import Pick, component_at, infer_centerline, infer_dimension, pick_in_view
from shincad.drawing.source import source_for
from shincad.drawing.views import compute_view


def point(x, y):
    return Pick("point", ((x, y),))


def line(a, b):
    return Pick("line", (a, b))


@pytest.fixture()
def top_view(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "plate.shcad")
    session = Session(new_drawing_document(str(plate)))
    ids = session.execute("view_standard_add", {}).data
    drawing = session.document.drawing_data
    view = next(v for v in drawing["views"] if v["id"] == ids["top"])
    source = source_for(drawing)
    return drawing, view, source, compute_view(drawing, view, source)


def test_pick_in_view_prefers_snap_points_then_curves(top_view):
    _drawing, _view, source, geometry = top_view
    cx, cy = source.center[0], source.center[1]
    # the plate is 100 x 60 on the top plane: its outline corners sit at +-50, +-30 around the centre
    corner = pick_in_view(geometry, (-50.0 + 0.2, -30.0 - 0.2), 1.0)
    assert corner is not None and corner.kind == "point"
    assert corner.pts[0] == pytest.approx((-50.0, -30.0), abs=1e-3)
    edge = pick_in_view(geometry, (0.0, -30.3), 0.5)
    assert edge is not None and edge.kind == "line"
    # a hole's centre snaps as a point, its rim as a circle
    centre = pick_in_view(geometry, (-25.0, 0.0), 0.5)
    assert centre is not None and centre.kind == "point"
    rim = pick_in_view(geometry, (-25.0 + 5.0, 0.0 + 0.05), 0.3)
    assert rim is not None and rim.kind in ("circle", "point")
    assert pick_in_view(geometry, (0.0, 0.0), 0.3) is None
    assert cx is not None and cy is not None


def test_a_circle_pick_is_a_diameter_dimension(top_view):
    _drawing, _view, _source, geometry = top_view
    rim = pick_in_view(geometry, (-25.0, 5.0), 0.3)
    assert rim is not None and rim.kind == "circle"
    dim = infer_dimension([rim], (0.0, 0.0))
    assert dim["type"] == "diameter" and dim["radius"] == pytest.approx(5.0)


def test_infer_dimension_from_lines_and_points():
    horizontal = line((0, 0), (10, 0))
    vertical = line((0, 0), (0, 7))
    assert infer_dimension([horizontal], (5, 5))["type"] == "horizontal"
    assert infer_dimension([vertical], (5, 5))["type"] == "vertical"
    assert infer_dimension([line((0, 0), (3, 4))], (5, 5))["type"] == "aligned"
    assert infer_dimension([], (0, 0)) is None
    assert infer_dimension([point(0, 0)], (0, 0)) is None
    a, b = point(0, 0), point(10, 5)
    assert infer_dimension([a, b], (5, 20))["type"] == "horizontal"  # placed above: measures along X
    assert infer_dimension([a, b], (20, 2))["type"] == "vertical"
    assert infer_dimension([a, b], (5, 2))["type"] == "aligned"
    assert infer_dimension([a, a], (5, 2)) is None


def test_infer_dimension_angle_distance_and_arc():
    angle = infer_dimension([line((0, 0), (10, 0)), line((0, 0), (0, 10))], (3, 3))
    assert angle["type"] == "angle"
    assert angle["pts"][0] == [0, 0] or angle["pts"][0] == pytest.approx([0, 0])
    parallel = infer_dimension([line((0, 0), (10, 0)), line((0, 6), (10, 6))], (3, 3))
    assert parallel["type"] == "vertical"
    assert math.dist(parallel["pts"][0], parallel["pts"][1]) == pytest.approx(6.0)
    to_line = infer_dimension([point(3, 8), line((0, 0), (10, 0))], (3, 3))
    assert to_line["type"] == "vertical" and to_line["pts"][1] == pytest.approx([3, 0])
    arc = infer_dimension([Pick("arc", ((1.0, 2.0),), 4.0)], (0, 0))
    assert arc["type"] == "radius" and arc["radius"] == 4.0


def test_infer_centerline():
    circle_a = Pick("circle", ((0.0, 0.0),), 3.0)
    circle_b = Pick("circle", ((20.0, 0.0),), 3.0)
    assert infer_centerline([circle_a, circle_b]) == ((0.0, 0.0), (20.0, 0.0))
    assert infer_centerline([circle_a]) is None
    assert infer_centerline([circle_a, circle_a]) is None
    mid = infer_centerline([line((0, 0), (10, 0)), line((0, 6), (10, 6))])
    assert mid is not None
    assert mid[0][1] == pytest.approx(3.0) and mid[1][1] == pytest.approx(3.0)
    assert sorted((mid[0][0], mid[1][0])) == pytest.approx([0.0, 10.0])
    assert infer_centerline([line((0, 0), (10, 0)), line((0, 0), (0, 10))]) is None  # not parallel


def test_component_at_picks_the_smallest_box_under_the_point(tmp_path):
    path = make_assembly_file(tmp_path)
    session = Session(new_drawing_document(str(path)))
    ids = session.execute("view_standard_add", {}).data
    drawing = session.document.drawing_data
    view = next(v for v in drawing["views"] if v["id"] == ids["top"])
    source = source_for(drawing)
    # pegs sit at (20, 20) and (60, 20) on an 80 x 40 plate; the view origin is the model centre (40, 20)
    peg = component_at(drawing, view, source, (20.0 - 40.0, 0.0))
    plate = component_at(drawing, view, source, (0.0, 0.0))
    assert peg is not None and plate is not None and peg is not plate
    assert component_at(drawing, view, source, (500.0, 500.0)) is None
