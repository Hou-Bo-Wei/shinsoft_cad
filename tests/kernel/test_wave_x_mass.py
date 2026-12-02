"""Wave X: mass, inertia tensor and principal moments compared with analytic values."""

from __future__ import annotations

import math

import numpy as np
import pytest

from shincad.kernel.errors import KernelError
from shincad.kernel.measure import mass_properties
from shincad.kernel.primitives import make_box, make_cylinder


def _box_inertia(m: float, a: float, b: float, c: float) -> np.ndarray:
    return np.diag([m * (b * b + c * c) / 12.0, m * (a * a + c * c) / 12.0, m * (a * a + b * b) / 12.0])


def test_box_inertia_about_the_center_of_mass_is_analytic_and_independent_of_the_position():
    box = make_box(4, 6, 10).translate((10, 20, 30))
    props = mass_properties(box, density=2700.0)
    mass = 4 * 6 * 10 * 2700e-6  # g
    assert props.mass == pytest.approx(mass)
    assert props.center == pytest.approx((12.0, 23.0, 35.0))
    assert np.array(props.inertia_center) == pytest.approx(_box_inertia(mass, 4, 6, 10), rel=1e-9)
    assert props.principal_moments == pytest.approx(sorted(np.diag(_box_inertia(mass, 4, 6, 10))), rel=1e-9)


def test_inertia_about_the_origin_follows_the_parallel_axis_theorem():
    box = make_box(4, 6, 10).translate((10, 20, 30))
    props = mass_properties(box, density=1e6)  # 1 g/mm3 so mass = volume
    mass = 240.0
    d = np.array([12.0, 23.0, 35.0])
    expected = _box_inertia(mass, 4, 6, 10) + mass * (d @ d * np.eye(3) - np.outer(d, d))
    assert np.array(props.inertia_origin) == pytest.approx(expected, rel=1e-9)


def test_cylinder_inertia():
    props = mass_properties(make_cylinder(5, 20), density=1e6)
    mass = math.pi * 25 * 20
    tensor = np.array(props.inertia_center)
    assert tensor[2, 2] == pytest.approx(mass * 25 / 2, rel=1e-6)
    assert tensor[0, 0] == pytest.approx(mass * (3 * 25 + 400) / 12, rel=1e-6)
    assert props.volume == pytest.approx(mass)
    assert props.principal_moments[0] == pytest.approx(mass * 25 / 2, rel=1e-6)  # the smallest is about the axis


def test_an_l_shape_has_products_of_inertia_and_rotated_principal_axes():
    a = make_box(10, 2, 2)
    b = make_box(2, 8, 2).translate((0, 2, 0))
    props = mass_properties(a.fuse(b), density=1e6)
    tensor = np.array(props.inertia_center)
    # exact value by parallel axes of the two boxes (the sign convention is I = sum m (r^2 - r r^T))
    m1, m2 = 40.0, 32.0
    c1, c2 = np.array([5.0, 1.0, 1.0]), np.array([1.0, 6.0, 1.0])
    com = (m1 * c1 + m2 * c2) / (m1 + m2)
    expected = np.zeros((3, 3))
    for m, c, size in ((m1, c1, (10, 2, 2)), (m2, c2, (2, 8, 2))):
        d = c - com
        expected += _box_inertia(m, *size) + m * (d @ d * np.eye(3) - np.outer(d, d))
    assert tensor == pytest.approx(expected, rel=1e-9, abs=1e-9)
    assert abs(tensor[0, 1]) > 100.0
    values, vectors = np.array(props.principal_moments), np.array(props.principal_axes)
    assert list(values) == sorted(values)
    assert np.linalg.det(vectors) == pytest.approx(1.0)  # right-handed
    for value, axis in zip(values, vectors):  # each axis is an eigenvector of the tensor
        assert tensor @ axis == pytest.approx(value * axis, rel=1e-9, abs=1e-6)


def test_without_a_density_the_inertia_is_per_unit_density_and_mass_is_none():
    props = mass_properties(make_box(2, 2, 2))
    assert props.mass is None and props.density is None
    assert np.array(props.inertia_center)[0, 0] == pytest.approx(8 * (4 + 4) / 12.0)


def test_no_shape_is_refused():
    with pytest.raises(KernelError):
        mass_properties(None)
