"""Mesh tessellation of kernel shapes."""

from __future__ import annotations

import numpy as np
import cadquery


def tessellate(
    shape: cadquery.Shape,
    tolerance: float = 0.1,
    angular_tolerance: float = 0.1,
) -> tuple[np.ndarray, np.ndarray]:
    """Tessellate a shape into (vertices (N,3) float64, triangles (M,3) int64)."""
    verts, triangles = shape.tessellate(tolerance, angular_tolerance)
    vertices = np.asarray([(v.x, v.y, v.z) for v in verts], dtype=np.float64)
    indices = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    return vertices, indices
