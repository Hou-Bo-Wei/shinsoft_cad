"""Sketch plane: a named or free orthonormal 2D coordinate system in 3D space."""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass
from typing import Any

from .errors import SketchError

_VEC3_LEN = 3
_ORTHO_TOL = 1e-9

_SHORT_REPR_LIMIT = 60


def _short_repr(value: object) -> str:
    """Truncated repr for error messages; tolerant of repr() failing (huge ints etc.)."""
    try:
        text = repr(value)
    except Exception:
        try:
            text = f"<{type(value).__name__} 無法顯示>"
        except Exception:
            return "<無法顯示>"
    if len(text) > _SHORT_REPR_LIMIT:
        return text[:_SHORT_REPR_LIMIT - 3] + "..."
    return text


_NAMED_DIRS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
    "top": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "front": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "right": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
}


def _check_finite_vec3(value: Any, name: str) -> tuple[float, float, float]:
    if not isinstance(value, (tuple, list)) or len(value) != _VEC3_LEN:
        raise SketchError(
            f"{name} 必須是 3 個數字的序列，收到：{_short_repr(value)}"
        )
    components: list[float] = []
    for index, component in enumerate(value):
        if isinstance(component, bool) or not isinstance(component, numbers.Real):
            raise SketchError(f"{name} 第 {index + 1} 個分量不是數字：{_short_repr(component)}")
        try:
            component_f = float(component)
        except (OverflowError, ValueError, TypeError) as exc:
            raise SketchError(f"{name} 第 {index + 1} 個分量不是有限數值：{_short_repr(component)}") from exc
        if not math.isfinite(component_f):
            raise SketchError(f"{name} 第 {index + 1} 個分量不是有限數值：{_short_repr(component)}")
        components.append(component_f)
    return (components[0], components[1], components[2])


def _norm(v: tuple[float, float, float]) -> float:
    return math.hypot(v[0], v[1], v[2])


def _unit(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = _norm(v)
    if n == 0.0:
        raise SketchError("方向向量不可為零向量")
    return (v[0] / n, v[1] / n, v[2] / n)


def _dot(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


_KEPT_NORM_TOL = 1e-12


def _normalize_kept(v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Keep the vector as-is when it is already unit-length within tolerance."""
    if abs(_norm(v) - 1.0) <= _KEPT_NORM_TOL:
        return v
    return _unit(v)


def _cross(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


@dataclass(frozen=True)
class SketchPlane:
    """Orthonormal 2D plane in 3D space; all sketch geometry lives on it."""

    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    x_dir: tuple[float, float, float] = (1.0, 0.0, 0.0)
    y_dir: tuple[float, float, float] = (0.0, 1.0, 0.0)

    def __post_init__(self) -> None:
        origin = _check_finite_vec3(self.origin, "origin")
        x_dir = _check_finite_vec3(self.x_dir, "x_dir")
        y_dir = _check_finite_vec3(self.y_dir, "y_dir")
        if _norm(x_dir) < _ORTHO_TOL:
            raise SketchError("x_dir 不可為零向量")
        if _norm(y_dir) < _ORTHO_TOL:
            raise SketchError("y_dir 不可為零向量")
        x_unit = _unit(x_dir)
        y_unit = _unit(y_dir)
        if abs(_dot(x_unit, y_unit)) > _ORTHO_TOL:
            raise SketchError("x_dir 與 y_dir 必須彼此正交")
        object.__setattr__(self, "origin", origin)
        object.__setattr__(self, "x_dir", _normalize_kept(x_dir))
        object.__setattr__(self, "y_dir", _normalize_kept(y_dir))

    @property
    def normal(self) -> tuple[float, float, float]:
        """Unit normal vector = x_dir × y_dir."""
        return _cross(self.x_dir, self.y_dir)

    def to_3d(self, x: float, y: float) -> tuple[float, float, float]:
        """Map a 2D sketch coordinate to a 3D point on the plane."""
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, numbers.Real) or not isinstance(y, numbers.Real):
            raise SketchError(f"to_3d 座標必須是數字，收到 x={_short_repr(x)}, y={_short_repr(y)}")
        try:
            xf, yf = float(x), float(y)
        except (OverflowError, ValueError, TypeError) as exc:
            raise SketchError(f"to_3d 座標必須是有限數值，收到 x={_short_repr(x)}, y={_short_repr(y)}") from exc
        if not math.isfinite(xf) or not math.isfinite(yf):
            raise SketchError(f"to_3d 座標必須是有限數值，收到 x={_short_repr(x)}, y={_short_repr(y)}")
        o, xd, yd = self.origin, self.x_dir, self.y_dir
        px = o[0] + xf * xd[0] + yf * yd[0]
        py = o[1] + xf * xd[1] + yf * yd[1]
        pz = o[2] + xf * xd[2] + yf * yd[2]
        if not (math.isfinite(px) and math.isfinite(py) and math.isfinite(pz)):
            raise SketchError(f"to_3d 結果不是有限數值，收到 x={_short_repr(x)}, y={_short_repr(y)}")
        return (px, py, pz)

    def to_2d(self, point3: Any) -> tuple[float, float]:
        """Project a 3D point onto the plane, discarding the normal component."""
        p = _check_finite_vec3(point3, "point3")
        rel = (p[0] - self.origin[0], p[1] - self.origin[1], p[2] - self.origin[2])
        if not all(math.isfinite(c) for c in rel):
            raise SketchError(f"point3 與平面原點差距過大：{_short_repr(point3)}")
        xu = _dot(rel, self.x_dir)
        yu = _dot(rel, self.y_dir)
        if not (math.isfinite(xu) and math.isfinite(yu)):
            raise SketchError(f"to_2d 結果不是有限數值：{_short_repr(point3)}")
        return (xu, yu)

    @classmethod
    def named(cls, name: str) -> "SketchPlane":
        """Standard plane: top (normal +Z), front (normal −Y), right (normal +X)."""
        if not isinstance(name, str):
            raise SketchError(f"平面名稱必須是字串，收到：{_short_repr(name)}")
        key = name.lower()
        if key not in _NAMED_DIRS:
            available = "、".join(_NAMED_DIRS)
            raise SketchError(f"未知的標準平面名稱「{name}」，可用：{available}")
        x_dir, y_dir = _NAMED_DIRS[key]
        return cls(origin=(0.0, 0.0, 0.0), x_dir=x_dir, y_dir=y_dir)

    def _matched_name(self) -> str | None:
        for name, (x_dir, y_dir) in _NAMED_DIRS.items():
            if self.origin == (0.0, 0.0, 0.0) and self.x_dir == x_dir and self.y_dir == y_dir:
                return name
        return None

    def to_dict(self) -> dict[str, Any]:
        """JSON-compatible representation; carries full trio plus name when known."""
        data: dict[str, Any] = {
            "origin": list(self.origin),
            "x_dir": list(self.x_dir),
            "y_dir": list(self.y_dir),
        }
        name = self._matched_name()
        if name is not None:
            data["name"] = name
        return data

    @classmethod
    def from_dict(cls, data: Any) -> "SketchPlane":
        """Accept {"name": ...}, explicit trio, or name + trio (consistency-checked)."""
        if not isinstance(data, dict):
            raise SketchError(f"平面資料必須是物件，收到：{_short_repr(data)}")
        name = data.get("name")
        if name is not None and not isinstance(name, str):
            raise SketchError(f"平面名稱必須是字串，收到：{_short_repr(name)}")
        has_trio = "origin" in data or "x_dir" in data or "y_dir" in data
        if name is not None and not has_trio:
            extra = set(data) - {"name"}
            if extra:
                raise SketchError(f"平面資料有未知鍵：{sorted(map(str, extra))}")
            return cls.named(name)
        required = {"origin", "x_dir", "y_dir"}
        missing = required - set(data)
        if missing:
            raise SketchError(f"平面資料缺少鍵：{sorted(map(str, missing))}")
        unknown = set(data) - required - ({"name"} if name is not None else set())
        if unknown:
            raise SketchError(f"平面資料有未知鍵：{sorted(map(str, unknown))}")
        try:
            plane = cls(
                origin=_check_finite_vec3(data["origin"], "origin"),
                x_dir=_check_finite_vec3(data["x_dir"], "x_dir"),
                y_dir=_check_finite_vec3(data["y_dir"], "y_dir"),
            )
        except SketchError as exc:
            raise SketchError(f"平面資料無效：{exc}") from exc
        if name is not None:
            try:
                canonical = cls.named(name)
            except SketchError as exc:
                raise SketchError(f"平面資料無效：{exc}") from exc
            if plane.origin != canonical.origin or plane.x_dir != canonical.x_dir or plane.y_dir != canonical.y_dir:
                raise SketchError(
                    f"平面資料不一致：name「{name}」與 origin/x_dir/y_dir 不相符"
                )
        return plane
