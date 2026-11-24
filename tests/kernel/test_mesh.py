import numpy as np
import pytest

from shincad.kernel.mesh import tessellate
from shincad.kernel.primitives import make_box


def test_tessellate_box():
    box = make_box(10.0, 20.0, 30.0)
    vertices, triangles = tessellate(box)
    assert vertices.dtype == np.float64 and vertices.shape[1] == 3
    assert triangles.dtype == np.int64 and triangles.shape[1] == 3
    assert len(triangles) >= 12
    assert np.isclose(vertices[:, 0].min(), 0.0, atol=1e-6)
    assert np.isclose(vertices[:, 0].max(), 10.0, atol=1e-6)
    assert np.isclose(vertices[:, 1].min(), 0.0, atol=1e-6)
    assert np.isclose(vertices[:, 1].max(), 20.0, atol=1e-6)
    assert np.isclose(vertices[:, 2].min(), 0.0, atol=1e-6)
    assert np.isclose(vertices[:, 2].max(), 30.0, atol=1e-6)
    assert triangles.min() >= 0
    assert triangles.max() < len(vertices)
