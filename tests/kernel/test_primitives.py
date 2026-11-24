import math

import cadquery
import pytest

from shincad.kernel.errors import KernelError
from shincad.kernel.primitives import make_box, make_cylinder, make_sphere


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


@pytest.mark.parametrize(
    "dims",
    [
        (float("nan"), 10.0, 10.0),
        (10.0, float("nan"), 10.0),
        (10.0, 10.0, float("nan")),
        (float("inf"), 10.0, 10.0),
        (10.0, float("inf"), 10.0),
        (10.0, 10.0, float("inf")),
        (float("-inf"), 10.0, 10.0),
    ],
)
def test_nonfinite_dimensions_raise(dims):
    with pytest.raises(ValueError):
        make_box(*dims)


@pytest.mark.parametrize("dims", [(1e-7, 1.0, 1.0), (1.0, 1e-7, 1.0), (1.0, 1.0, 1e-7)])
def test_too_small_dimensions_raise(dims):
    # below 1e-6 mm OCC raises Standard_DomainError; we must raise ValueError
    with pytest.raises(ValueError, match="1e-06"):
        make_box(*dims)


@pytest.mark.parametrize("dims", [(1e7, 1.0, 1.0), (1.0, 1e300, 1.0), (1.0, 1.0, 1e7)])
def test_too_large_dimensions_raise(dims):
    with pytest.raises(ValueError, match=r"1e\+06|1000000"):
        make_box(*dims)


def test_size_bounds_are_accepted():
    for size in (1e-6, 1.0, 1e6):
        box = make_box(size, size, size)
        assert box.isValid()


def test_make_box_invalid_result_raises(monkeypatch):
    real_makeBox = cadquery.Solid.makeBox

    def fake_makeBox(dx, dy, dz, p1=None, dir=None):
        real_makeBox(dx, dy, dz)

        class Invalid:
            def isValid(self):
                return False

        return Invalid()

    monkeypatch.setattr(cadquery.Solid, "makeBox", fake_makeBox)
    with pytest.raises(KernelError, match="make_box"):
        make_box(10.0, 10.0, 10.0)


@pytest.mark.parametrize(
    "position",
    [-1e300, 1e300, 1e30, 1e7, -1e7, 1.0000001e6, -1.0000001e6],
)
def test_cylinder_center_out_of_range_raises(position):
    # the kernel position guard applies to all centers (box has no center
    # parameter; cylinder/sphere carry the same limit, feature layer mirrors it)
    with pytest.raises(ValueError, match="x"):
        make_cylinder(1.0, 5.0, center=(position, 0.0, 0.0))


def test_cylinder_center_boundary_positions_accepted():
    cyl = make_cylinder(1.0, 5.0, center=(1e6, -1e6, 1e6))
    assert cyl.isValid()
    bb = cyl.BoundingBox()
    assert math.isclose(bb.xmin, 1e6 - 1.0, rel_tol=1e-9)


@pytest.mark.parametrize(
    "center",
    [(-1e300, 0.0, 0.0), (1e300, 0.0, 0.0), (0.0, 1e30, 0.0), (0.0, 0.0, 1e7)],
)
def test_sphere_center_out_of_range_raises(center):
    with pytest.raises(ValueError, match="mm"):
        make_sphere(1.0, center=center)


def test_cylinder_invalid_result_raises(monkeypatch):
    real_makeCylinder = cadquery.Solid.makeCylinder
    state: dict = {}

    def fake_makeCylinder(radius, height, pnt=None, dirv=None, angleDegrees1=0, angleDegrees2=360):
        state["wrapped"] = real_makeCylinder(radius, height)

        class Invalid:
            def isValid(self):
                return False

            def __getattr__(self, name):
                return getattr(state["wrapped"], name)

        return Invalid()

    monkeypatch.setattr(cadquery.Solid, "makeCylinder", fake_makeCylinder)
    with pytest.raises(KernelError, match="make_cylinder"):
        make_cylinder(2.0, 10.0)


def test_sphere_invalid_result_raises(monkeypatch):
    real_makeSphere = cadquery.Solid.makeSphere
    state: dict = {}

    def fake_makeSphere(radius, pnt=None, dirv=None, angleDegrees1=0, angleDegrees2=360):
        state["wrapped"] = real_makeSphere(radius)

        class Invalid:
            def isValid(self):
                return False

            def __getattr__(self, name):
                return getattr(state["wrapped"], name)

        return Invalid()

    monkeypatch.setattr(cadquery.Solid, "makeSphere", fake_makeSphere)
    with pytest.raises(KernelError, match="make_sphere"):
        make_sphere(2.0)


def test_make_box_occ_exception_raises_kernel_error(monkeypatch):
    def fake_makeBox(dx, dy, dz, p1=None, dir=None):
        raise RuntimeError("OCC blew up")

    monkeypatch.setattr(cadquery.Solid, "makeBox", fake_makeBox)
    with pytest.raises(KernelError, match="make_box") as exc_info:
        make_box(10.0, 10.0, 10.0)
    assert "OCC blew up" in str(exc_info.value)


def test_make_cylinder_occ_exception_raises_kernel_error(monkeypatch):
    def fake_makeCylinder(*args, **kwargs):
        raise RuntimeError("OCC blew up")

    monkeypatch.setattr(cadquery.Solid, "makeCylinder", fake_makeCylinder)
    with pytest.raises(KernelError, match="make_cylinder") as exc_info:
        make_cylinder(2.0, 10.0)
    assert "OCC blew up" in str(exc_info.value)


def test_make_sphere_occ_exception_raises_kernel_error(monkeypatch):
    def fake_makeSphere(*args, **kwargs):
        raise RuntimeError("OCC blew up")

    monkeypatch.setattr(cadquery.Solid, "makeSphere", fake_makeSphere)
    with pytest.raises(KernelError, match="make_sphere") as exc_info:
        make_sphere(2.0)
    assert "OCC blew up" in str(exc_info.value)
