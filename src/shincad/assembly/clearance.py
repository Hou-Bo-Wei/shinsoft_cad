"""間隙驗證 (clearance verification) and 孔對正 (hole alignment).

* ``check_clearance``: the smallest distance between components (the selected ones against each other, or against a
  second set), compared with a minimum. A pair is ``interference`` (shared volume), ``contact`` (touching),
  ``too_close`` (closer than the minimum) or ``ok``; the two closest points are reported so the GUI can mark them.
* ``find_hole_alignment``: round holes of different components whose axes are (nearly) parallel and whose depths meet
  but whose axes do not coincide -- the usual "the screw does not go through" mistake. A pair is ``aligned`` (axes
  coincide), ``misaligned`` (offset up to the tolerance), ``tilted`` (axes not parallel).

No Qt. Everything is in world coordinates (the components' stored poses).
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import cadquery
import numpy as np

from shincad.assembly import nested
from shincad.assembly.interference import DEFAULT_TOLERANCE, full_shape_of, placed_shapes
from shincad.assembly.model import Assembly
from shincad.assembly.problem import component_shapes
from shincad.kernel import booleans

__all__ = ["ClearancePair", "Hole", "HolePair", "check_clearance", "find_hole_alignment", "find_holes"]

#: Distances below this (mm) are contact.
CONTACT_TOL = 1e-6


@dataclass
class ClearancePair:
    first: str
    second: str
    distance: float
    #: "interference" | "contact" | "too_close" | "ok"
    state: str
    #: The closest points on the two components (world coordinates).
    point_first: tuple[float, float, float] = (0.0, 0.0, 0.0)
    point_second: tuple[float, float, float] = (0.0, 0.0, 0.0)
    volume: float = 0.0

    @property
    def violation(self) -> bool:
        return self.state in ("interference", "too_close")


def _closest(a: cadquery.Shape, b: cadquery.Shape) -> tuple[float, tuple[float, float, float], tuple[float, float, float]]:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    probe = BRepExtrema_DistShapeShape(a.wrapped, b.wrapped)
    probe.Perform()
    if not probe.IsDone() or probe.NbSolution() < 1:
        return 0.0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    p, q = probe.PointOnShape1(1), probe.PointOnShape2(1)
    return float(probe.Value()), (p.X(), p.Y(), p.Z()), (q.X(), q.Y(), q.Z())


def check_clearance(
    assembly: Assembly,
    components: list[str] | None,
    minimum: float,
    against: list[str] | None = None,
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    shapes: dict[str, cadquery.Shape] | None = None,
) -> list[ClearancePair]:
    """Clearance between ``components`` (default: all); with ``against`` the selected ones are compared with that
    second set instead of with each other. Pairs further apart than ``minimum`` are ``ok`` and still listed (the
    smallest clearance is a useful number), the list is sorted from the tightest pair."""
    placed = shapes if shapes is not None else placed_shapes(assembly)
    first = [c for c in (components if components else list(placed)) if c in placed]
    if against:
        pairs = [(a, b) for a in first for b in against if b in placed and a != b]
    else:
        pairs = list(itertools.combinations(first, 2))
    seen: set[frozenset[str]] = set()
    found: list[ClearancePair] = []
    for a, b in pairs:
        key = frozenset((a, b))
        if key in seen:
            continue
        seen.add(key)
        distance, pa, pb = _closest(placed[a], placed[b])
        volume = 0.0
        if distance <= CONTACT_TOL:
            volume = float(booleans.common_volume(placed[a], placed[b]).value)
        if volume > tolerance:
            state = "interference"
        elif distance <= CONTACT_TOL:
            state = "contact"
        elif distance < minimum:
            state = "too_close"
        else:
            state = "ok"
        found.append(ClearancePair(a, b, distance, state, pa, pb, volume))
    found.sort(key=lambda p: p.distance)
    return found


# -- 孔對正 ------------------------------------------------------------------------------------------------


@dataclass
class Hole:
    component: str
    #: Face index in the component's shape.
    face: int
    radius: float
    #: A point on the axis, the unit direction, and the extent of the hole along it (world coordinates).
    point: np.ndarray
    direction: np.ndarray
    span: tuple[float, float]


@dataclass
class HolePair:
    first: Hole
    second: Hole
    #: "aligned" | "misaligned" | "tilted"
    state: str
    #: Distance between the axes (mm) and the angle between them (degrees).
    offset: float
    angle: float
    #: Where the axes are furthest apart is not interesting; the middle of the shared depth is where the arrow is drawn.
    point_first: tuple[float, float, float] = (0.0, 0.0, 0.0)
    point_second: tuple[float, float, float] = (0.0, 0.0, 0.0)

    @property
    def radius_difference(self) -> float:
        return abs(self.first.radius - self.second.radius)


def find_holes(shape: cadquery.Shape, component: str, pose: np.ndarray) -> list[Hole]:
    """Round holes (concave cylindrical faces) of a component's shape, in world coordinates."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.gp import gp_Pnt, gp_Vec

    holes: list[Hole] = []
    rot, move = pose[:3, :3], pose[:3, 3]
    for index, face in enumerate(shape.Faces()):
        surface = BRepAdaptor_Surface(face.wrapped, True)
        if surface.GetType() != GeomAbs_Cylinder:
            continue
        cylinder = surface.Cylinder()
        axis = cylinder.Axis()
        origin = np.array([axis.Location().X(), axis.Location().Y(), axis.Location().Z()])
        direction = np.array([axis.Direction().X(), axis.Direction().Y(), axis.Direction().Z()])
        u0, u1, v0, v1 = surface.FirstUParameter(), surface.LastUParameter(), surface.FirstVParameter(), surface.LastVParameter()
        u, v = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
        point, normal = gp_Pnt(), gp_Vec()
        BRepGProp_Face(face.wrapped).Normal(u, v, point, normal)
        surface_point = np.array([point.X(), point.Y(), point.Z()])
        radial = surface_point - origin
        radial -= direction * float(radial @ direction)
        if float(np.array([normal.X(), normal.Y(), normal.Z()]) @ radial) >= 0.0:
            continue  # a boss (the material is inside), not a hole
        box = face.BoundingBox()
        corners = np.array([[x, y, z] for x in (box.xmin, box.xmax) for y in (box.ymin, box.ymax) for z in (box.zmin, box.zmax)])
        t = (corners - origin) @ direction
        world_origin = rot @ origin + move
        world_dir = rot @ direction
        # measure the extent along the axis from the face's own box (a slight over-estimate for a tilted axis)
        holes.append(Hole(component, index, float(cylinder.Radius()), world_origin, world_dir, (float(t.min()), float(t.max()))))
    return _merge_halves(holes)


def _merge_halves(holes: list[Hole]) -> list[Hole]:
    """A hole split into two half faces is one hole."""
    merged: list[Hole] = []
    for hole in holes:
        twin = next(
            (
                m for m in merged
                if m.component == hole.component and abs(m.radius - hole.radius) < 1e-6
                and abs(float(np.dot(m.direction, hole.direction))) > 1 - 1e-9
                and np.linalg.norm(np.cross(m.direction, hole.point - m.point)) < 1e-6
            ),
            None,
        )
        if twin is None:
            merged.append(hole)
        else:
            lo = min(twin.span[0], hole.span[0])
            hi = max(twin.span[1], hole.span[1])
            twin.span = (lo, hi)
    return merged


def _axis_gap(a: Hole, b: Hole) -> tuple[float, float, np.ndarray, np.ndarray]:
    """(offset between the axes, gap between the depth ranges along the first axis, nearest point on each axis)."""
    d = a.direction / np.linalg.norm(a.direction)
    e = b.direction / (np.linalg.norm(b.direction) or 1.0)
    # the point of b's axis at the middle of its span, projected on a's axis
    mid_b = b.point + e * (0.5 * (b.span[0] + b.span[1]))
    along = float((mid_b - a.point) @ d)
    on_a = a.point + d * along
    offset = float(np.linalg.norm(np.cross(d, mid_b - a.point)))
    # depth ranges of both holes along a's axis (b's range is taken along its own axis, then projected)
    b_ends = [float((b.point + e * s - a.point) @ d) for s in b.span]
    a_lo, a_hi = a.span
    b_lo, b_hi = min(b_ends), max(b_ends)
    gap = max(a_lo - b_hi, b_lo - a_hi, 0.0)
    return offset, gap, on_a, mid_b


def find_hole_alignment(
    assembly: Assembly,
    components: list[str] | None = None,
    tolerance: float = 1.0,
    angle_tolerance: float = 3.0,
    *,
    include_aligned: bool = False,
    shapes: dict[str, cadquery.Shape | None] | None = None,
) -> list[HolePair]:
    """Holes of different (top-level) components that nearly line up. ``tolerance`` is the largest axis offset
    (mm) reported as ``misaligned``; ``angle_tolerance`` the largest tilt (degrees) between the axes."""
    if shapes is None:
        shapes, _ = component_shapes(assembly, full_shape_of)
    poses = nested.stored_poses(assembly)
    suppressed = {c.id for c in assembly.components if c.suppressed}
    wanted = set(components) if components else None
    holes: list[Hole] = []
    for cid, shape in shapes.items():
        if shape is None or cid not in poses or cid in suppressed or (wanted is not None and cid not in wanted):
            continue
        holes.extend(find_holes(shape, cid, poses[cid]))
    found: list[HolePair] = []
    sin_tol = math.sin(math.radians(angle_tolerance))
    for a, b in itertools.combinations(holes, 2):
        if a.component == b.component:
            continue
        cross = float(np.linalg.norm(np.cross(a.direction, b.direction)))
        if cross > sin_tol:
            continue
        offset, gap, point_a, point_b = _axis_gap(a, b)
        if gap > max(tolerance, 1.0):
            continue  # the depths do not meet: not holes of the same bolt line
        angle = math.degrees(math.asin(min(cross, 1.0)))
        if angle > 0.05 and offset <= max(tolerance, a.radius, b.radius):
            state = "tilted"
        elif offset <= 1e-4:
            state = "aligned"
        elif offset <= tolerance:
            state = "misaligned"
        else:
            continue
        if state == "aligned" and not include_aligned:
            continue
        found.append(HolePair(a, b, state, offset, angle, tuple(map(float, point_a)), tuple(map(float, point_b))))
    found.sort(key=lambda p: (-p.offset, p.first.component, p.second.component))
    return found
