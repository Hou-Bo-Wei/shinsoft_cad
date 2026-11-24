"""Primitive solid creation for the kernel layer."""

from __future__ import annotations

import math

import cadquery

from shincad.kernel.errors import KernelError

_MIN_SIZE = 1e-6
_MAX_SIZE = 1e6
_MAX_COORD = 1e6


def _check_finite_positive(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必須是有限的正數，目前為 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} 必須是有限數值，目前為 {value!r}")
    if number <= 0:
        raise ValueError(f"{name} 必須是正數，目前為 {value!r}")
    return number


def _check_finite(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必須是有限的數值，目前為 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} 必須是有限數值，目前為 {value!r}")
    return number


def _check_size(name: str, value: object) -> float:
    number = _check_finite_positive(name, value)
    if not (_MIN_SIZE <= number <= _MAX_SIZE):
        raise ValueError(
            f"{name} 必須在 [{_MIN_SIZE:g}, {_MAX_SIZE:g}] mm 範圍內，目前為 {value!r}"
        )
    return number


def _check_center(
    center: tuple[float, float, float] | list[float] | tuple[float, ...],
) -> tuple[float, float, float]:
    if not isinstance(center, (tuple, list)) or len(center) != 3:
        raise ValueError("center 必須是 (x, y, z) 三個數值的序列")
    points = tuple(_check_finite(axis, value) for axis, value in zip(("x", "y", "z"), center))
    for axis, value in zip(("x", "y", "z"), points):
        if abs(value) > _MAX_COORD:
            raise ValueError(
                f"{axis} 必須在 ±{_MAX_COORD:g} mm 範圍內，目前為 {value!r}"
            )
    return (points[0], points[1], points[2])


def _check_axis(axis: object) -> str:
    if not isinstance(axis, str) or axis not in ("x", "y", "z"):
        raise ValueError(f"axis 必須是 'x'、'y' 或 'z'，目前為 {axis!r}")
    return axis


def _wrap_occ_error(op_name: str, exc: Exception) -> KernelError:
    return KernelError(f"{op_name} 在幾何核心執行失敗：{exc}")


def make_box(dx: float, dy: float, dz: float) -> cadquery.Solid:
    """Create a solid box spanning (0..dx, 0..dy, 0..dz)."""
    dxf = _check_size("dx", dx)
    dyf = _check_size("dy", dy)
    dzf = _check_size("dz", dz)
    try:
        solid = cadquery.Solid.makeBox(dxf, dyf, dzf)
    except Exception as exc:  # OCC raises native Standard_* exceptions
        raise _wrap_occ_error("make_box", exc) from exc
    if not solid.isValid():
        raise KernelError(
            f"make_box 產生無效的實體（dx={dx!r}, dy={dy!r}, dz={dz!r}）"
        )
    return solid


def make_cylinder(
    radius: float,
    height: float,
    center: tuple[float, float, float] = (0.0, 0.0, 0.0),
    axis: str = "z",
) -> cadquery.Solid:
    """Create a solid cylinder from ``center`` growing ``height`` along ``axis``."""
    radius_f = _check_size("radius", radius)
    height_f = _check_size("height", height)
    cx, cy, cz = _check_center(center)
    axis = _check_axis(axis)
    direction = cadquery.Vector(
        (1.0, 0.0, 0.0) if axis == "x" else (0.0, 1.0, 0.0) if axis == "y" else (0.0, 0.0, 1.0)
    )
    base = cadquery.Vector((cx, cy, cz))
    try:
        solid = cadquery.Solid.makeCylinder(radius_f, height_f, base, direction)
    except Exception as exc:  # OCC raises native Standard_* exceptions
        raise _wrap_occ_error("make_cylinder", exc) from exc
    if not solid.isValid():
        raise KernelError(f"make_cylinder 產生無效的實體（radius={radius!r}, height={height!r}）")
    return solid


def make_sphere(radius: float, center: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> cadquery.Solid:
    """Create a solid sphere of ``radius`` centered at ``center``."""
    radius_f = _check_size("radius", radius)
    cx, cy, cz = _check_center(center)
    try:
        solid = cadquery.Solid.makeSphere(
            radius_f,
            cadquery.Vector((cx, cy, cz)),
            cadquery.Vector((0.0, 0.0, 1.0)),
            angleDegrees1=-90,
            angleDegrees2=90,
        )
    except Exception as exc:  # OCC raises native Standard_* exceptions
        raise _wrap_occ_error("make_sphere", exc) from exc
    if not solid.isValid():
        raise KernelError(f"make_sphere 產生無效的實體（radius={radius!r}）")
    return solid
