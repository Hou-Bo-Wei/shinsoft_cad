"""Interference check: pairwise common volume of the components, moved to their poses."""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import cadquery

from shincad.assembly.model import Assembly
from shincad.assembly.library import SPEEDPAK, library
from shincad.assembly.problem import component_shapes, world_shape
from shincad.kernel import booleans

__all__ = ["Interference", "check_interference", "check_shapes", "placed_shapes"]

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


def full_shape_of(component):  # type: ignore[no-untyped-def]
    """The real geometry of a component: a SpeedPak subassembly is only a shell, interference needs its volume."""
    return library.load(component.part_path, "" if component.config == SPEEDPAK else component.config)


def placed_shapes(assembly: Assembly, shapes: dict | None = None, poses: dict | None = None) -> dict[str, cadquery.Shape]:
    """World-space shape of every part: top-level components and, for flexible subassemblies, each part of them
    (a rigid subassembly is one block). Assembly features (組合件除料／孔) are cut out of the parts they list."""
    from shincad.assembly import asm_features, nested

    if shapes is None:
        shapes, _ = component_shapes(assembly, full_shape_of)
    if poses is None:
        poses = nested.stored_poses(assembly)
    suppressed = {c.id for c in assembly.components if c.suppressed}
    shapes = asm_features.effective_shapes(assembly, shapes, poses)
    return {
        cid: world_shape(shape, poses[cid])
        for cid, shape in shapes.items()
        if shape is not None and cid in poses and nested.top_id(cid) not in suppressed
    }


def check_interference(assembly: Assembly, tolerance: float = DEFAULT_TOLERANCE) -> list[Interference]:
    """Interferences between the (unsuppressed, loadable) parts of ``assembly``; the parts of a flexible subassembly
    are checked one by one, a rigid subassembly counts as one block."""
    return check_shapes(placed_shapes(assembly), tolerance)
