import math

import pytest

from shincad.kernel.primitives import make_box, make_cylinder, make_sphere


class TestCylinder:
    def test_z_axis_volume_and_bbox(self):
        cyl = make_cylinder(2.0, 10.0)
        assert math.isclose(cyl.Volume(), math.pi * 4 * 10, rel_tol=1e-6)
        bb = cyl.BoundingBox()
        assert math.isclose(bb.xmin, -2.0, abs_tol=1e-6)
        assert math.isclose(bb.xmax, 2.0, abs_tol=1e-6)
        assert math.isclose(bb.ymin, -2.0, abs_tol=1e-6)
        assert math.isclose(bb.ymax, 2.0, abs_tol=1e-6)
        assert math.isclose(bb.zmin, 0.0, abs_tol=1e-6)
        assert math.isclose(bb.zmax, 10.0, abs_tol=1e-6)

    def test_x_axis_bbox(self):
        cyl = make_cylinder(2.0, 10.0, axis="x")
        assert math.isclose(cyl.Volume(), math.pi * 4 * 10, rel_tol=1e-6)
        bb = cyl.BoundingBox()
        assert math.isclose(bb.xmin, 0.0, abs_tol=1e-6)
        assert math.isclose(bb.xmax, 10.0, abs_tol=1e-6)
        assert math.isclose(bb.zmin, -2.0, abs_tol=1e-6)
        assert math.isclose(bb.zmax, 2.0, abs_tol=1e-6)

    def test_y_axis_bbox(self):
        cyl = make_cylinder(2.0, 10.0, axis="y")
        assert math.isclose(cyl.Volume(), math.pi * 4 * 10, rel_tol=1e-6)
        bb = cyl.BoundingBox()
        assert math.isclose(bb.ymin, 0.0, abs_tol=1e-6)
        assert math.isclose(bb.ymax, 10.0, abs_tol=1e-6)
        assert math.isclose(bb.xmin, -2.0, abs_tol=1e-6)
        assert math.isclose(bb.xmax, 2.0, abs_tol=1e-6)

    def test_center_translation(self):
        cyl = make_cylinder(1.0, 5.0, center=(3.0, -2.0, 7.0), axis="z")
        bb = cyl.BoundingBox()
        assert math.isclose(bb.xmin, 2.0, abs_tol=1e-6)
        assert math.isclose(bb.xmax, 4.0, abs_tol=1e-6)
        assert math.isclose(bb.ymin, -3.0, abs_tol=1e-6)
        assert math.isclose(bb.ymax, -1.0, abs_tol=1e-6)
        assert math.isclose(bb.zmin, 7.0, abs_tol=1e-6)
        assert math.isclose(bb.zmax, 12.0, abs_tol=1e-6)

    @pytest.mark.parametrize(
        "args, kwargs",
        [
            ((0, 10.0), {}),
            ((-1.0, 10.0), {}),
            ((2.0, 0), {}),
            ((2.0, -1.0), {}),
            (("2", 10.0), {}),
            ((2.0, None), {}),
            ((2.0, 10.0), {"axis": "w"}),
            ((2.0, 10.0), {"axis": ""}),
            ((2.0, 10.0), {"axis": 3}),
            ((2.0, 10.0), {"center": (1.0, 2.0)}),
            ((2.0, 10.0), {"center": (1.0, 2.0, 3.0, 4.0)}),
            ((2.0, 10.0), {"center": (1.0, 2.0, "a")}),
        ],
    )
    def test_invalid_params_raise(self, args, kwargs):
        with pytest.raises(ValueError):
            make_cylinder(*args, **kwargs)

    def test_nan_inf_raise(self):
        with pytest.raises(ValueError):
            make_cylinder(float("nan"), 10.0)
        with pytest.raises(ValueError):
            make_cylinder(2.0, float("inf"))
        with pytest.raises(ValueError):
            make_cylinder(2.0, 10.0, center=(float("nan"), 0.0, 0.0))

    def test_out_of_range_sizes_raise(self):
        with pytest.raises(ValueError, match="1e-06"):
            make_cylinder(1e-7, 10.0)
        with pytest.raises(ValueError, match="1e-06"):
            make_cylinder(2.0, 1e-7)
        with pytest.raises(ValueError, match=r"1e\+06|1000000"):
            make_cylinder(1e7, 10.0)
        with pytest.raises(ValueError, match=r"1e\+06|1000000"):
            make_cylinder(2.0, 1e300)


class TestSphere:
    def test_volume(self):
        sphere = make_sphere(2.0)
        assert math.isclose(sphere.Volume(), 4.0 / 3.0 * math.pi * 8.0, rel_tol=1e-6)

    def test_center_translation(self):
        sphere = make_sphere(1.0, center=(5.0, 6.0, 7.0))
        bb = sphere.BoundingBox()
        assert math.isclose(bb.xmin, 4.0, abs_tol=1e-6)
        assert math.isclose(bb.xmax, 6.0, abs_tol=1e-6)
        assert math.isclose(bb.ymin, 5.0, abs_tol=1e-6)
        assert math.isclose(bb.ymax, 7.0, abs_tol=1e-6)
        assert math.isclose(bb.zmin, 6.0, abs_tol=1e-6)
        assert math.isclose(bb.zmax, 8.0, abs_tol=1e-6)

    @pytest.mark.parametrize("radius", [0, -1.0, "1", None, float("nan"), float("inf")])
    def test_invalid_radius_raise(self, radius):
        with pytest.raises(ValueError):
            make_sphere(radius)

    def test_out_of_range_radius_raise(self):
        with pytest.raises(ValueError, match="1e-06"):
            make_sphere(1e-7)
        with pytest.raises(ValueError, match=r"1e\+06|1000000"):
            make_sphere(1e7)


def test_box_nan_inf_rejected():
    with pytest.raises(ValueError):
        make_box(float("nan"), 1.0, 1.0)
    with pytest.raises(ValueError):
        make_box(1.0, float("-inf"), 1.0)
    with pytest.raises(ValueError):
        make_box(1.0, 1.0, float("inf"))
