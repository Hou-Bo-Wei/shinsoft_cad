"""Structural profile library of the weldments (熔接件): CNS / ISO style steel sections.

The built-in library covers 方管, 矩形管, 圓管, 角鋼 (L), C 型鋼 (槽鋼), H 型鋼 and I 型鋼 in a few common sizes.
It is editable: a JSON file next to the user's settings (``%APPDATA%\\shincad\\weld_profiles.json``, or the path in the
environment variable ``SHINCAD_WELD_PROFILES``) adds profile types or sizes and overrides built-in ones with the
same id / size. Format::

    {"types": [{"id": "square_tube", "label": "方管", "shape": "rect_tube",
                "sizes": {"40x40x3": {"w": 40, "h": 40, "t": 3}}}]}

Shapes: ``rect_tube`` (w, h, t), ``pipe`` (d, t), ``angle`` (w, h, t), ``channel`` (h, b, tw, tf), ``ibeam``
(h, b, tw, tf) and ``outline`` (a free polygon: ``outer`` = [[x, y], ...], optional ``holes``).

A profile is an outline in profile coordinates (u to the right, v up, mm): the outer loop first, then the holes.
Corner radii of real sections are left out (sharp corners).
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

import cadquery

from shincad.kernel.errors import KernelError

__all__ = [
    "ANCHORS",
    "ANCHOR_LABELS",
    "Loop",
    "ProfileSpec",
    "anchor_point",
    "default_library",
    "describe",
    "get_profile",
    "library",
    "outline",
    "profile_face",
    "profile_types",
    "reset_library_cache",
    "sizes_of",
    "user_library_path",
]

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]

#: Named pierce points (anchors) of the bounding box of the outer loop.
ANCHORS = ("center", "tl", "tm", "tr", "ml", "mr", "bl", "bm", "br")
ANCHOR_LABELS = {
    "center": "中心", "tl": "左上角", "tm": "上緣中點", "tr": "右上角", "ml": "左緣中點", "mr": "右緣中點",
    "bl": "左下角", "bm": "下緣中點", "br": "右下角",
}


@dataclass(frozen=True)
class Loop:
    """A closed loop of a profile: a polygon (``points``) or a circle (``center`` and ``radius``)."""

    points: tuple[Vec2, ...] = ()
    center: Vec2 = (0.0, 0.0)
    radius: float = 0.0

    @property
    def is_circle(self) -> bool:
        return self.radius > 0.0


@dataclass(frozen=True)
class ProfileSpec:
    type_id: str
    label: str
    shape: str
    size: str
    params: tuple[tuple[str, float], ...]

    def param(self, name: str) -> float:
        return dict(self.params)[name]


def _fmt(value: float) -> str:
    return f"{value:g}"


def _key(*values: float) -> str:
    return "x".join(_fmt(v) for v in values)


def _sizes(names: tuple[str, ...], rows: list[tuple[float, ...]]) -> dict[str, dict[str, float]]:
    return {_key(*row): dict(zip(names, row)) for row in rows}


def default_library() -> dict[str, dict]:
    """The built-in profile types by id (JSON-compatible)."""
    return {
        "square_tube": {
            "id": "square_tube", "label": "方管", "shape": "rect_tube",
            "sizes": _sizes(("w", "h", "t"), [(20, 20, 2), (25, 25, 2), (30, 30, 2), (40, 40, 3), (50, 50, 3), (60, 60, 4), (80, 80, 4), (100, 100, 5)]),
        },
        "rect_tube": {
            "id": "rect_tube", "label": "矩形管", "shape": "rect_tube",
            "sizes": _sizes(("w", "h", "t"), [(40, 20, 2), (50, 30, 3), (60, 40, 3), (80, 40, 3), (100, 50, 4), (120, 60, 4)]),
        },
        "pipe": {
            "id": "pipe", "label": "圓管", "shape": "pipe",
            "sizes": _sizes(("d", "t"), [(21.7, 2.8), (27.2, 2.8), (34, 3.2), (42.7, 3.5), (48.6, 3.5), (60.5, 3.8), (76.3, 4.2), (89.1, 4.2)]),
        },
        "angle": {
            "id": "angle", "label": "角鋼", "shape": "angle",
            "sizes": _sizes(("w", "h", "t"), [(25, 25, 3), (30, 30, 3), (40, 40, 5), (50, 50, 6), (65, 65, 6), (75, 75, 9)]),
        },
        "channel": {
            "id": "channel", "label": "C 型鋼", "shape": "channel",
            "sizes": _sizes(("h", "b", "tw", "tf"), [(75, 40, 5, 7), (100, 50, 5, 7.5), (125, 65, 6, 8), (150, 75, 6.5, 10), (200, 80, 7.5, 11)]),
        },
        "h_beam": {
            "id": "h_beam", "label": "H 型鋼", "shape": "ibeam",
            "sizes": _sizes(("h", "b", "tw", "tf"), [(100, 100, 6, 8), (150, 150, 7, 10), (200, 200, 8, 12), (250, 250, 9, 14), (300, 300, 10, 15)]),
        },
        "i_beam": {
            "id": "i_beam", "label": "I 型鋼", "shape": "ibeam",
            "sizes": _sizes(("h", "b", "tw", "tf"), [(100, 75, 5, 8), (150, 75, 5.5, 9.5), (200, 100, 7, 10), (250, 125, 7.5, 12.5)]),
        },
    }


def user_library_path() -> Path:
    env = os.environ.get("SHINCAD_WELD_PROFILES")
    if env:
        return Path(env)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "shincad" / "weld_profiles.json"


_CACHE: dict[str, dict] | None = None
_CACHE_KEY: tuple | None = None


def reset_library_cache() -> None:
    global _CACHE, _CACHE_KEY
    _CACHE, _CACHE_KEY = None, None


def _read_user_file(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        data = json.loads(text)
        types = data.get("types") if isinstance(data, dict) else data
        return [t for t in types if isinstance(t, dict) and isinstance(t.get("id"), str)] if isinstance(types, list) else []
    except (ValueError, AttributeError):
        return []


def library() -> dict[str, dict]:
    """Built-in types merged with the user's file (re-read whenever that file changes)."""
    global _CACHE, _CACHE_KEY
    path = user_library_path()
    try:
        stat = path.stat()
        key: tuple = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(path), None, None)
    if _CACHE is not None and _CACHE_KEY == key:
        return _CACHE
    merged = default_library()
    for item in _read_user_file(path):
        base = merged.get(item["id"], {})
        sizes = dict(base.get("sizes", {}))
        sizes.update(item.get("sizes", {}) if isinstance(item.get("sizes"), dict) else {})
        merged[item["id"]] = {**base, **item, "sizes": sizes}
    _CACHE, _CACHE_KEY = merged, key
    return merged


def profile_types() -> list[tuple[str, str]]:
    """``(id, label)`` of every profile type, built-in order first."""
    return [(tid, str(t.get("label", tid))) for tid, t in library().items()]


def sizes_of(type_id: str) -> list[str]:
    t = library().get(type_id)
    return list(t.get("sizes", {})) if t else []


def get_profile(type_id: str, size: str) -> ProfileSpec:
    t = library().get(type_id)
    if t is None:
        known = "、".join(i for i, _ in profile_types())
        raise KernelError(f"沒有 {type_id!r} 這種型材（可用：{known}）")
    sizes = t.get("sizes", {})
    if size not in sizes:
        raise KernelError(f"{t.get('label', type_id)}沒有 {size!r} 這個尺寸（可用：{'、'.join(sizes)}）")
    shape = str(t.get("shape", ""))
    params = sizes[size]
    if shape not in _BUILDERS:
        raise KernelError(f"不認得的型材形狀 {shape!r}")
    try:
        spec = ProfileSpec(type_id, str(t.get("label", type_id)), shape, size, tuple((str(k), v) for k, v in params.items()))
        outline(spec)  # validates the numbers
    except (KeyError, TypeError, ValueError) as exc:
        raise KernelError(f"型材 {type_id} {size} 的尺寸資料不正確：{exc}") from None
    return spec


def describe(spec: ProfileSpec) -> str:
    """Cut-list text such as ``方管 40x40x3``."""
    return f"{spec.label} {spec.size}"


# ---------------------------------------------------------------------------
# outlines
# ---------------------------------------------------------------------------


def _need(params: dict[str, float], *names: str) -> list[float]:
    values = [float(params[n]) for n in names]
    if not all(math.isfinite(v) and v > 0 for v in values):
        raise ValueError("尺寸必須是正數")
    return values


def _rect(x0: float, y0: float, x1: float, y1: float) -> tuple[Vec2, ...]:
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def _rect_tube(p: dict[str, float]) -> list[Loop]:
    w, h, t = _need(p, "w", "h", "t")
    if 2 * t >= min(w, h):
        raise ValueError("壁厚太大")
    return [Loop(_rect(-w / 2, -h / 2, w / 2, h / 2)), Loop(_rect(-w / 2 + t, -h / 2 + t, w / 2 - t, h / 2 - t))]


def _pipe(p: dict[str, float]) -> list[Loop]:
    d, t = _need(p, "d", "t")
    if 2 * t >= d:
        raise ValueError("壁厚太大")
    return [Loop(radius=d / 2), Loop(radius=d / 2 - t)]


def _angle(p: dict[str, float]) -> list[Loop]:
    w, h, t = _need(p, "w", "h", "t")
    if t >= min(w, h):
        raise ValueError("壁厚太大")
    return [Loop(((0, 0), (w, 0), (w, t), (t, t), (t, h), (0, h)))]


def _channel(p: dict[str, float]) -> list[Loop]:
    h, b, tw, tf = _need(p, "h", "b", "tw", "tf")
    if 2 * tf >= h or tw >= b:
        raise ValueError("壁厚太大")
    return [Loop(((0, 0), (b, 0), (b, tf), (tw, tf), (tw, h - tf), (b, h - tf), (b, h), (0, h)))]


def _ibeam(p: dict[str, float]) -> list[Loop]:
    h, b, tw, tf = _need(p, "h", "b", "tw", "tf")
    if 2 * tf >= h or tw >= b:
        raise ValueError("壁厚太大")
    hb, hw, hh = b / 2, tw / 2, h / 2
    return [Loop((
        (-hb, -hh), (hb, -hh), (hb, -hh + tf), (hw, -hh + tf), (hw, hh - tf), (hb, hh - tf),
        (hb, hh), (-hb, hh), (-hb, hh - tf), (-hw, hh - tf), (-hw, -hh + tf), (-hb, -hh + tf),
    ))]


def _free_outline(p: dict) -> list[Loop]:
    outer = [tuple(float(c) for c in pt) for pt in p["outer"]]
    loops = [Loop(tuple(outer))]  # type: ignore[arg-type]
    for hole in p.get("holes", []) or []:
        loops.append(Loop(tuple(tuple(float(c) for c in pt) for pt in hole)))  # type: ignore[arg-type]
    if len(outer) < 3:
        raise ValueError("外形至少三個點")
    return loops


_BUILDERS = {
    "rect_tube": _rect_tube, "pipe": _pipe, "angle": _angle, "channel": _channel, "ibeam": _ibeam,
    "outline": _free_outline,
}


def outline(spec: ProfileSpec) -> list[Loop]:
    """The loops of the profile in its own coordinates: outer first, then the holes."""
    return _BUILDERS[spec.shape](dict(spec.params))


def _bounds(loops: list[Loop]) -> tuple[float, float, float, float]:
    outer = loops[0]
    if outer.is_circle:
        cx, cy = outer.center
        r = outer.radius
        return (cx - r, cy - r, cx + r, cy + r)
    xs = [p[0] for p in outer.points]
    ys = [p[1] for p in outer.points]
    return (min(xs), min(ys), max(xs), max(ys))


def anchor_point(spec: ProfileSpec, name: str) -> Vec2:
    """The pierce point ``name`` (one of :data:`ANCHORS`) in profile coordinates."""
    if name not in ANCHORS:
        raise KernelError(f"不認得的貫穿點 {name!r}（可用：{'、'.join(ANCHORS)}）")
    x0, y0, x1, y1 = _bounds(outline(spec))
    cols = {"l": x0, "m": (x0 + x1) / 2, "r": x1}
    rows = {"b": y0, "m": (y0 + y1) / 2, "t": y1}
    if name == "center":
        return (cols["m"], rows["m"])
    return (cols[name[1]], rows[name[0]])  # names read row then column: tl, tm, tr, ml, mr, bl, bm, br


def profile_size(spec: ProfileSpec) -> tuple[float, float]:
    """Width and height of the outer bounding box."""
    x0, y0, x1, y1 = _bounds(outline(spec))
    return (x1 - x0, y1 - y0)


def profile_area(spec: ProfileSpec) -> float:
    """Cross-section area (mm²) of the profile."""
    total = 0.0
    for index, loop in enumerate(outline(spec)):
        if loop.is_circle:
            area = math.pi * loop.radius ** 2
        else:
            pts = loop.points
            area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))) / 2.0
        total += area if index == 0 else -area
    return total


# ---------------------------------------------------------------------------
# faces
# ---------------------------------------------------------------------------


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    if n < 1e-12:
        raise KernelError("方向向量不可為零")
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def member_frame(direction: Vec3) -> tuple[Vec3, Vec3, Vec3]:
    """``(x_axis, y_axis, z_axis)`` of a member running along ``direction``.

    ``y`` is the projection of the world Z axis (world Y for a vertical member), ``x = y × z`` so the profile's
    width runs sideways and its height upward.
    """
    z = _unit(direction)
    up = (0.0, 0.0, 1.0) if abs(z[2]) < 0.999 else (0.0, 1.0, 0.0)
    dot = up[0] * z[0] + up[1] * z[1] + up[2] * z[2]
    y = _unit((up[0] - dot * z[0], up[1] - dot * z[1], up[2] - dot * z[2]))
    x = _cross(y, z)
    return x, y, z


def transform_loops(
    loops: list[Loop], anchor: Vec2, rotation: float, mirror: bool
) -> list[Loop]:
    """Move the anchor to the origin, mirror (u -> -u) and rotate by ``rotation`` degrees (counter-clockwise)."""
    cos, sin = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))

    def move(pt: Vec2) -> Vec2:
        u, v = pt[0] - anchor[0], pt[1] - anchor[1]
        if mirror:
            u = -u
        return (u * cos - v * sin, u * sin + v * cos)

    result = []
    for loop in loops:
        if loop.is_circle:
            result.append(Loop(center=move(loop.center), radius=loop.radius))
        else:
            pts = [move(p) for p in loop.points]
            if mirror:
                pts.reverse()
            result.append(Loop(tuple(pts)))
    return result


def profile_face(
    spec: ProfileSpec,
    origin: Vec3,
    direction: Vec3,
    *,
    rotation: float = 0.0,
    mirror: bool = False,
    pierce: str = "center",
    x_hint: Vec3 | None = None,
) -> cadquery.Face:
    """The profile as a face at ``origin`` whose normal is ``direction`` (the member axis)."""
    x_axis, y_axis, z_axis = member_frame(direction)
    if x_hint is not None:  # members chained along one path keep the profile from rolling
        dot = sum(x_hint[i] * z_axis[i] for i in range(3))
        flat = (x_hint[0] - dot * z_axis[0], x_hint[1] - dot * z_axis[1], x_hint[2] - dot * z_axis[2])
        if sum(c * c for c in flat) > 1e-12:
            x_axis = _unit(flat)
            y_axis = _cross(z_axis, x_axis)
    loops = transform_loops(outline(spec), anchor_point(spec, pierce), rotation, mirror)

    def world(pt: Vec2) -> cadquery.Vector:
        return cadquery.Vector(
            origin[0] + pt[0] * x_axis[0] + pt[1] * y_axis[0],
            origin[1] + pt[0] * x_axis[1] + pt[1] * y_axis[1],
            origin[2] + pt[0] * x_axis[2] + pt[1] * y_axis[2],
        )

    wires = []
    normal = cadquery.Vector(*z_axis)
    for loop in loops:
        if loop.is_circle:
            wires.append(cadquery.Wire.makeCircle(loop.radius, world(loop.center), normal))
        else:
            wires.append(cadquery.Wire.makePolygon([world(p) for p in loop.points], close=True))
    try:
        face = cadquery.Face.makeFromWires(wires[0], wires[1:])
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"無法建立型材 {spec.label} {spec.size} 的斷面：{exc}") from None
    # the face normal must be the member direction so the extrusion goes forward
    nrm = face.normalAt()
    if nrm.x * z_axis[0] + nrm.y * z_axis[1] + nrm.z * z_axis[2] < 0:
        face = cadquery.Face(face.wrapped.Reversed())
    return face
