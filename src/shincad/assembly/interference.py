"""Interference check: pairwise common volume of the components, moved to their poses."""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import cadquery

from shincad.assembly import poses as P
from shincad.assembly.model import Assembly
from shincad.assembly.problem import component_shapes, world_shape
from shincad.kernel import booleans

__all__ = ["Interference", "check_interference", "check_shapes"]

#: Overlaps below this volume (mm^3) count as touching, not interfering.
DEFAULT_TOLERANCE = 1e-3


@dataclass
class Interference:
    first: str
    second: str
    volume: float
    #: The shared region, in world coordinates (for highlighting).
    shape: cadquery.Shape | None = None


def check_shapes(
    shapes: dict[str, cadquery.Shape], tolerance: float = DEFAULT_TOLERANCE
) -> list[Interference]:
    """Interferences among world-space ``shapes`` (component id -> shape)."""
    found: list[Interference] = []
    boxes = {cid: shape.BoundingBox() for cid, shape in shapes.items()}
    for first, second in itertools.combinations(shapes, 2):
        a, b = boxes[first], boxes[second]
        if (
            a.xmax < b.xmin or b.xmax < a.xmin or a.ymax < b.ymin
            or b.ymax < a.ymin or a.zmax < b.zmin or b.zmax < a.zmin
        ):
            continue
        volume = booleans.common_volume(shapes[first], shapes[second]).value
        if volume > tolerance:
            overlap: cadquery.Shape | None
            try:
                overlap = booleans.common(shapes[first], shapes[second])
            except Exception:  # noqa: BLE001  (the volume is the result; the shape is only a highlight)
                overlap = None
            found.append(Interference(first, second, float(volume), overlap))
    return found


def check_interference(assembly: Assembly, tolerance: float = DEFAULT_TOLERANCE) -> list[Interference]:
    """Interferences between the (unsuppressed, loadable) components of ``assembly``."""
    shapes, _ = component_shapes(assembly)
    placed = {
        c.id: world_shape(shapes[c.id], P.from_list(c.transform))
        for c in assembly.components
        if not c.suppressed and shapes.get(c.id) is not None
    }
    return check_shapes(placed, tolerance)
