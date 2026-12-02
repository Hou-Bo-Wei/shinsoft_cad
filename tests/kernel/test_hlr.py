"""Hidden-line removal: view frames, visible / hidden classification, circles and arcs stay circles and arcs."""

import cadquery
import pytest

from shincad.kernel.hlr import frame_for, hlr_project


def _plate():
    plate = cadquery.Workplane("XY").box(100, 60, 10, centered=False).faces(">Z").workplane(centerOption="CenterOfBoundBox")
    return plate.pushPoints([(-25, 0), (25, 0)]).hole(10).val()


def _kinds(curves):
    out = {}
    for curve in curves:
        out[curve[0]] = out.get(curve[0], 0) + 1
    return out


def test_frame_axes_for_the_named_views():
    front = frame_for((0, -1, 0), (0, 0, 1))
    assert front.right == pytest.approx((1, 0, 0)) and front.up == pytest.approx((0, 0, 1))
    top = frame_for((0, 0, 1), (0, 1, 0))
    assert top.right == pytest.approx((1, 0, 0)) and top.up == pytest.approx((0, 1, 0))
    assert front.to_view((60, 0, 7), (50, 0, 5)) == pytest.approx((10, 2))
    assert front.to_world((10, 2), (50, 0, 5)) == pytest.approx((60, 0, 7))


def test_top_view_has_holes_as_circles_and_no_hidden_lines():
    shape = _plate()
    centre = (50.0, 30.0, 5.0)
    result = hlr_project(shape, frame_for((0, 0, 1), (0, 1, 0)), centre)
    kinds = _kinds(result.visible)
    assert kinds["circle"] == 2 and kinds["line"] == 4  # the two bore rims and the four plate edges
    xs = [p[0] for c in result.visible if c[0] == "line" for p in c[1:3]]
    assert min(xs) == pytest.approx(-50) and max(xs) == pytest.approx(50)  # centred on the model


def test_front_view_hides_the_bore_and_the_back_edges():
    result = hlr_project(_plate(), frame_for((0, -1, 0), (0, 0, 1)), (50.0, 30.0, 5.0))
    assert result.hidden, "the bores are seen through the plate"
    ys = [p[1] for c in result.visible if c[0] == "line" for p in c[1:3]]
    assert min(ys) == pytest.approx(-5) and max(ys) == pytest.approx(5)


def test_iso_ellipses_become_polylines():
    result = hlr_project(_plate(), frame_for((1, -1, 1), (0, 0, 1)), (50.0, 30.0, 5.0))
    assert _kinds(result.visible).get("poly", 0) >= 2
