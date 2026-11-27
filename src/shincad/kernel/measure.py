"""評估: mass properties of a solid and measurements between picked faces, edges and vertices."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepExtrema import BRepExtrema_DistShapeShape

from shincad.kernel.errors import KernelError
from shincad.kernel.volume import volume as exact_volume


@dataclass(frozen=True)
class MassProperties:
    """Volume (mm³), surface area (mm²) and center of mass (mm) of a solid."""

    volume: float
    area: float
    center: tuple[float, float, float]


@dataclass(frozen=True)
class Measurement:
    """Result lines of a measurement: (label, text) pairs, the first is the headline."""

    lines: tuple[tuple[str, str], ...]

    def text(self) -> str:
        return "\n".join(f"{label}：{value}" for label, value in self.lines)


def mass_properties(shape: cadquery.Shape) -> MassProperties:
    """Volume, surface area and center of mass of ``shape``."""
    if shape is None:
        raise KernelError("沒有實體可計算質量屬性")
    center = shape.Center()
    return MassProperties(float(exact_volume(shape)), float(shape.Area()), (center.x, center.y, center.z))


def _direction(shape: cadquery.Shape) -> tuple[float, float, float] | None:
    """Unit direction of a straight edge or the normal of a planar face (None for anything else)."""
    kind = shape.geomType()
    if isinstance(shape, cadquery.Edge) and kind == "LINE":
        vec = shape.tangentAt(0.5)
    elif isinstance(shape, cadquery.Face) and kind == "PLANE":
        vec = shape.normalAt(shape.Center())
    else:
        return None
    return (vec.x, vec.y, vec.z)


def _angle_between(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    dot = abs(sum(x * y for x, y in zip(a, b)))
    return math.degrees(math.acos(max(-1.0, min(1.0, dot))))


def _surface_radius(face: cadquery.Face) -> float | None:
    surface = BRepAdaptor_Surface(face.wrapped)
    kind = face.geomType()
    if kind == "CYLINDER":
        return surface.Cylinder().Radius()
    if kind == "SPHERE":
        return surface.Sphere().Radius()
    return None


def _describe_one(shape: cadquery.Shape) -> list[tuple[str, str]]:
    if isinstance(shape, cadquery.Vertex):
        return [("點座標", f"X {shape.X:.3f}  Y {shape.Y:.3f}  Z {shape.Z:.3f} mm")]
    if isinstance(shape, cadquery.Edge):
        lines = [("長度", f"{shape.Length():.3f} mm")]
        if shape.geomType() == "CIRCLE":
            radius = shape.radius()
            lines += [("半徑", f"{radius:.3f} mm"), ("直徑", f"{2 * radius:.3f} mm")]
        return lines
    if isinstance(shape, cadquery.Face):
        lines = [("面積", f"{shape.Area():.3f} mm²")]
        radius = _surface_radius(shape)
        if radius:
            lines += [("半徑", f"{radius:.3f} mm"), ("直徑", f"{2 * radius:.3f} mm")]
        return lines
    raise KernelError("不支援的量測對象（請選面、邊或頂點）")


def measure(shapes: list[cadquery.Shape]) -> Measurement:
    """One item: its size; two items: the shortest distance, its X/Y/Z parts and the angle between them."""
    if not shapes:
        raise KernelError("請先選取要量測的面、邊或頂點")
    if len(shapes) == 1:
        return Measurement(tuple(_describe_one(shapes[0])))
    if len(shapes) > 2:
        raise KernelError("一次最多量測兩個項目")
    a, b = shapes
    distance = BRepExtrema_DistShapeShape(a.wrapped, b.wrapped)
    if not distance.IsDone() or distance.NbSolution() < 1:
        raise KernelError("無法計算兩個項目之間的距離")
    p1, p2 = distance.PointOnShape1(1), distance.PointOnShape2(1)
    lines: list[tuple[str, str]] = [
        ("最短距離", f"{distance.Value():.3f} mm"),
        ("ΔX", f"{abs(p2.X() - p1.X()):.3f} mm"),
        ("ΔY", f"{abs(p2.Y() - p1.Y()):.3f} mm"),
        ("ΔZ", f"{abs(p2.Z() - p1.Z()):.3f} mm"),
    ]
    da, db = _direction(a), _direction(b)
    if da is not None and db is not None:
        lines.append(("角度", f"{_angle_between(da, db):.3f}°"))
    return Measurement(tuple(lines))
