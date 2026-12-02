"""Hidden-line removal (OpenCASCADE HLR) of a shape seen from a direction: the source of drawing views.

The result is a set of 2D curves in *view coordinates*: x to the right, y up, origin at ``origin`` (a
3D point of the model, usually the centre of its bounding box). Curve tuples:

* ``("line", (x, y), (x, y))``
* ``("circle", (cx, cy), r)``
* ``("arc", (cx, cy), r, a0, a1)`` counterclockwise, degrees
* ``("poly", ((x, y), ...))`` for ellipses and splines
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cadquery

from shincad.kernel.errors import KernelError

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
Curve = tuple

__all__ = ["Curve", "Frame", "HlrResult", "frame_for", "hlr_project"]

_EPS = 1e-9


@dataclass(frozen=True)
class Frame:
    """A view frame: ``eye`` points from the model towards the viewer, ``right`` and ``up`` span the screen."""

    eye: Vec3
    right: Vec3
    up: Vec3

    def to_view(self, point: Vec3, origin: Vec3) -> Vec2:
        d = (point[0] - origin[0], point[1] - origin[1], point[2] - origin[2])
        return (
            d[0] * self.right[0] + d[1] * self.right[1] + d[2] * self.right[2],
            d[0] * self.up[0] + d[1] * self.up[1] + d[2] * self.up[2],
        )

    def to_world(self, point: Vec2, origin: Vec3) -> Vec3:
        return (
            origin[0] + point[0] * self.right[0] + point[1] * self.up[0],
            origin[1] + point[0] * self.right[1] + point[1] * self.up[1],
            origin[2] + point[0] * self.right[2] + point[1] * self.up[2],
        )

    def direction_to_world(self, vec: Vec2) -> Vec3:
        return (
            vec[0] * self.right[0] + vec[1] * self.up[0],
            vec[0] * self.right[1] + vec[1] * self.up[1],
            vec[0] * self.right[2] + vec[1] * self.up[2],
        )


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    if n < _EPS:
        raise KernelError("視線方向不可為零向量")
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def frame_for(eye: Vec3, up: Vec3 = (0.0, 0.0, 1.0)) -> Frame:
    """The frame looking at the model from ``eye`` with ``up`` as the preferred screen-up direction."""
    e = _unit(eye)
    u = _unit(up)
    if abs(_dot(e, u)) > 1.0 - 1e-6:  # looking along "up": any perpendicular direction will do
        u = (0.0, 1.0, 0.0) if abs(e[1]) < 0.9 else (1.0, 0.0, 0.0)
    r = _unit(_cross(u, e))
    u = _unit(_cross(e, r))
    return Frame(e, r, u)


@dataclass
class HlrResult:
    """The curves of one projection, split by visibility and by smooth (tangent) edges."""

    visible: list[Curve] = field(default_factory=list)
    hidden: list[Curve] = field(default_factory=list)
    tangent_visible: list[Curve] = field(default_factory=list)
    tangent_hidden: list[Curve] = field(default_factory=list)


def _edge_curve(edge: cadquery.Edge, deflection: float) -> list[Curve]:
    """One projected edge (it lies in the z = 0 plane of the HLR frame) as drawing curves."""
    kind = edge.geomType()
    s, e = edge.startPoint(), edge.endPoint()
    start, end = (s.x, s.y), (e.x, e.y)
    if kind == "LINE":
        return [("line", start, end)] if math.dist(start, end) > 1e-7 else []
    if kind == "CIRCLE":
        try:
            c = edge.arcCenter()
            radius = float(edge.radius())
        except Exception:  # noqa: BLE001  (degenerate circles fall through to sampling)
            c = None
        if c is not None and radius > 1e-9:
            centre = (c.x, c.y)
            if edge.IsClosed() or math.dist(start, end) <= 1e-7:
                return [("circle", centre, radius)]
            m = edge.positionAt(0.5)
            cross = (start[0] - centre[0]) * (m.y - centre[1]) - (start[1] - centre[1]) * (m.x - centre[0])
            a, b = (start, end) if cross > 0.0 else (end, start)
            a0 = math.degrees(math.atan2(a[1] - centre[1], a[0] - centre[0])) % 360.0
            a1 = math.degrees(math.atan2(b[1] - centre[1], b[0] - centre[0])) % 360.0
            return [("arc", centre, radius, a0, a1)]
    length = max(float(edge.Length()), 1e-9)
    count = int(min(240, max(12, length / max(deflection * 8.0, 1e-6))))
    pts = []
    for k in range(count + 1):
        p = edge.positionAt(k / count)
        pts.append((p.x, p.y))
    pts = [p for i, p in enumerate(pts) if i == 0 or math.dist(p, pts[i - 1]) > 1e-9]
    return [("poly", tuple(pts))] if len(pts) >= 2 else []


def _compound_curves(compound, deflection: float) -> list[Curve]:  # type: ignore[no-untyped-def]
    if compound is None or compound.IsNull():
        return []
    curves: list[Curve] = []
    for edge in cadquery.Shape.cast(compound).Edges():
        curves.extend(_edge_curve(edge, deflection))
    return curves


def hlr_project(shape: cadquery.Shape, frame: Frame, origin: Vec3, deflection: float = 0.02) -> HlrResult:
    """Project ``shape`` along ``frame``; raises :class:`KernelError` when OpenCASCADE fails."""
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape

    if shape is None:
        raise KernelError("沒有可投影的實體")
    try:
        axes = gp_Ax2(gp_Pnt(*origin), gp_Dir(*frame.eye), gp_Dir(*frame.right))
        algo = HLRBRep_Algo()
        algo.Add(shape.wrapped)
        algo.Projector(HLRAlgo_Projector(axes))
        algo.Update()
        algo.Hide()
        conv = HLRBRep_HLRToShape(algo)
        result = HlrResult(
            visible=_compound_curves(conv.VCompound(), deflection) + _compound_curves(conv.OutLineVCompound(), deflection),
            hidden=_compound_curves(conv.HCompound(), deflection) + _compound_curves(conv.OutLineHCompound(), deflection),
            tangent_visible=_compound_curves(conv.Rg1LineVCompound(), deflection),
            tangent_hidden=_compound_curves(conv.Rg1LineHCompound(), deflection),
        )
    except KernelError:
        raise
    except Exception as exc:  # noqa: BLE001  (OCC raises assorted Standard_* failures)
        raise KernelError(f"隱藏線運算失敗：{exc}") from exc
    return result
