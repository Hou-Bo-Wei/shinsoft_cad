"""評估: mass properties of a solid and measurements between picked faces, edges and vertices."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from shincad.kernel.bodies import make_body_shape
from shincad.kernel.errors import KernelError
from shincad.kernel.surfaces import has_surface_bodies
from shincad.kernel.volume import volume as exact_volume


Matrix3 = tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]


@dataclass(frozen=True)
class MassProperties:
    """Volume (mm³), surface area (mm²) and center of mass (mm) of a solid.

    ``density`` (kg/m³) is None for a solid without a material; ``mass`` (g) is then None and the inertia values are
    per unit density (g/mm³ = 1, i.e. volume moments in mm⁵). With a material the inertia is in g·mm².
    ``inertia_center`` is the inertia tensor about the center of mass with the axes parallel to the world
    axes (I = ∫(r²·1 − r rᵀ) dm, so the off-diagonal terms are the negated products of inertia),
    ``inertia_origin`` the one about the world origin, ``principal_moments`` the eigenvalues of
    ``inertia_center`` in ascending order and ``principal_axes`` the matching unit vectors (right-handed).
    """

    volume: float
    area: float
    center: tuple[float, float, float]
    density: float | None = None
    mass: float | None = None
    inertia_center: Matrix3 = ((0.0,) * 3, (0.0,) * 3, (0.0,) * 3)
    inertia_origin: Matrix3 = ((0.0,) * 3, (0.0,) * 3, (0.0,) * 3)
    principal_moments: tuple[float, float, float] = (0.0, 0.0, 0.0)
    principal_axes: Matrix3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def _tensor_lines(m: Matrix3) -> list[str]:
    names = "xyz"
    lines = []
    for i in range(3):
        cells = "   ".join(f"L{names[i]}{names[j]} = {m[i][j]:>16.3f}" for j in range(3))
        lines.append("  " + cells)
    return lines


def mass_report(props: MassProperties, material_name: str | None = None, part_name: str | None = None) -> str:
    """The 質量屬性 result as text (SolidWorks' layout): mass, volume, area, center of mass, inertia.

    ``material_name`` None means the part has no material and the density the properties were computed with is
    only a default.
    """
    cx, cy, cz = props.center
    lines: list[str] = []
    if part_name:
        lines.append(f"零件：{part_name}")
    density = props.density if props.density is not None else 0.0
    if material_name:
        lines.append(f"材質：{material_name}（密度 {density:g} kg/m³）")
    else:
        lines.append(f"材質：<未指定>（以預設密度 {density:g} kg/m³ 計算）")
    if props.mass is not None:
        lines.append(f"質量：{props.mass:.3f} g（{props.mass / 1000.0:.6f} kg）")
    lines += [
        f"體積：{props.volume:.3f} mm³",
        f"表面積：{props.area:.3f} mm²",
        f"質心：X {cx:.3f}  Y {cy:.3f}  Z {cz:.3f} mm",
        "",
        "主軸與主慣性矩（取自質心，單位 g·mm²）：",
    ]
    for label, value, axis in zip("123", props.principal_moments, props.principal_axes):
        lines.append(f"  P{label} = {value:>16.3f}   軸向 ({axis[0]:+.4f}, {axis[1]:+.4f}, {axis[2]:+.4f})")
    lines += ["", "慣性矩（取自質心，座標軸與世界座標平行，單位 g·mm²）：", *_tensor_lines(props.inertia_center)]
    lines += ["", "慣性矩（取自世界座標原點，單位 g·mm²）：", *_tensor_lines(props.inertia_origin)]
    return "\n".join(lines)


@dataclass(frozen=True)
class Measurement:
    """Result lines of a measurement: (label, text) pairs, the first is the headline."""

    lines: tuple[tuple[str, str], ...]

    def text(self) -> str:
        return "\n".join(f"{label}：{value}" for label, value in self.lines)


def _as_matrix(m: np.ndarray) -> Matrix3:
    return tuple(tuple(float(v) for v in row) for row in m)  # type: ignore[return-value]


def mass_properties(shape: cadquery.Shape, density: float | None = None) -> MassProperties:
    """Volume, surface area, center of mass and inertia of ``shape``.

    ``density`` is in kg/m³ (the material's); with it the mass (g) and the inertia in g·mm² are given, without it
    the inertia is per unit density (volume moments, mm⁵) and ``mass`` is None.
    """
    if shape is None:
        raise KernelError("沒有實體可計算質量屬性")
    area = float(shape.Area())  # surface bodies (曲面) count for the area only: no volume, mass or inertia
    if has_surface_bodies(shape):
        solids = shape.Solids()
        if not solids:
            c = shape.Center()
            return MassProperties(
                volume=0.0, area=area, center=(c.x, c.y, c.z), density=density, mass=0.0 if density is not None else None
            )
        shape = make_body_shape(solids)
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props)
    com = props.CentreOfMass()
    center = (com.X(), com.Y(), com.Z())
    volume = float(exact_volume(shape))
    # OCC integrates the volume only approximately for free-form surfaces; keep the moments consistent with the
    # exact volume the rest of the app reports
    raw_volume = props.Mass()
    scale = volume / raw_volume if raw_volume > 0.0 else 1.0
    m = props.MatrixOfInertia()
    about_center = np.array([[m.Value(i + 1, j + 1) for j in range(3)] for i in range(3)]) * scale
    unit = (density * 1e-6) if density is not None else 1.0  # g/mm³
    about_center = about_center * unit
    mass = volume * unit if density is not None else None
    c = np.array(center)
    eff_mass = volume * unit
    about_origin = about_center + eff_mass * ((c @ c) * np.eye(3) - np.outer(c, c))
    values, vectors = np.linalg.eigh(about_center)
    order = np.argsort(values)
    values, vectors = values[order], vectors[:, order]
    if np.linalg.det(vectors) < 0.0:
        vectors[:, 2] = -vectors[:, 2]
    return MassProperties(
        volume=volume,
        area=area,
        center=center,
        density=density,
        mass=mass,
        inertia_center=_as_matrix(about_center),
        inertia_origin=_as_matrix(about_origin),
        principal_moments=tuple(float(v) for v in values),  # type: ignore[arg-type]
        principal_axes=_as_matrix(vectors.T),
    )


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
            c = shape.arcCenter()
            lines += [("半徑", f"{radius:.3f} mm"), ("直徑", f"{2 * radius:.3f} mm"), ("圓心", f"X {c.x:.3f}  Y {c.y:.3f}  Z {c.z:.3f} mm")]
        return lines
    if isinstance(shape, cadquery.Face):
        lines = [("面積", f"{shape.Area():.3f} mm²")]
        radius = _surface_radius(shape)
        if radius:
            lines += [("半徑", f"{radius:.3f} mm"), ("直徑", f"{2 * radius:.3f} mm")]
        from shincad.kernel.analysis_measure import circle_center

        center = circle_center(shape)
        if center is not None:
            lines.append(("球心", f"X {center[0]:.3f}  Y {center[1]:.3f}  Z {center[2]:.3f} mm"))
        return lines
    raise KernelError("不支援的量測對象（請選面、邊或頂點）")


def measure(shapes: list[cadquery.Shape], condition: str = "min") -> Measurement:
    """One item: its size; two items: the distance, its X/Y/Z parts, the two end points and the angle between them.

    ``condition`` is the arc condition of the distance (``min`` / ``center`` / ``max``, see ``analysis_measure``).
    """
    if not shapes:
        raise KernelError("請先選取要量測的面、邊或頂點")
    if len(shapes) == 1:
        return Measurement(tuple(_describe_one(shapes[0])))
    if len(shapes) > 2:
        raise KernelError("一次最多量測兩個項目")
    from shincad.kernel.analysis_measure import distance_lines

    a, b = shapes
    lines = distance_lines(a, b, condition)
    da, db = _direction(a), _direction(b)
    if da is not None and db is not None:
        lines.append(("角度", f"{_angle_between(da, db):.3f}°"))
    return Measurement(tuple(lines))
