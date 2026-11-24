"""Primitive solid creation for the kernel layer."""

from __future__ import annotations

import cadquery


def make_box(dx: float, dy: float, dz: float) -> cadquery.Solid:
    """Create a solid box spanning (0..dx, 0..dy, 0..dz)."""
    for name, value in (("dx", dx), ("dy", dy), ("dz", dz)):
        if value <= 0:
            raise ValueError(f"{name} must be positive, got {value}")
    return cadquery.Solid.makeBox(dx, dy, dz)
