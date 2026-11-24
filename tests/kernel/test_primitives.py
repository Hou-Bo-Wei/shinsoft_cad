import math

import pytest

from shincad.kernel.primitives import make_box


def test_box_volume_and_bounds():
    box = make_box(10.0, 20.0, 30.0)
    assert math.isclose(box.Volume(), 6000.0, rel_tol=1e-6)
    bb = box.BoundingBox()
    assert math.isclose(bb.xmin, 0.0, abs_tol=1e-6)
    assert math.isclose(bb.xmax, 10.0, abs_tol=1e-6)
    assert math.isclose(bb.ymin, 0.0, abs_tol=1e-6)
    assert math.isclose(bb.ymax, 20.0, abs_tol=1e-6)
    assert math.isclose(bb.zmin, 0.0, abs_tol=1e-6)
    assert math.isclose(bb.zmax, 30.0, abs_tol=1e-6)


def test_box_is_solid():
    box = make_box(10.0, 20.0, 30.0)
    assert isinstance(box, __import__("cadquery").Solid)


@pytest.mark.parametrize("dims", [(0, 10, 10), (10, -1, 10), (10, 10, 0)])
def test_invalid_dimensions_raise(dims):
    with pytest.raises(ValueError):
        make_box(*dims)
