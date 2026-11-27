"""Persistent references to faces, edges and vertices.

Face and edge indices change whenever the model is rebuilt, so saved feature
parameters never store them. Instead :func:`face_reference` /
:func:`edge_reference` turn a picked index into a ``selectors.py`` spec built
from a geometric signature (surface or curve type, plane normal or axis
direction, nearest centroid as tie-break). Resolving that spec against the
rebuilt shape returns the index of the same entity again, as long as the
entity still exists.

Every spec is verified before it is returned: if the signature alone would
resolve to a different entity of the same shape, stricter filters (radius,
area and finally the plain index) are added until the round trip is exact.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery

from shincad.kernel.errors import KernelError, SelectorError
from shincad.kernel.selectors import select_edges, select_faces
from shincad.kernel.topology import list_edges, list_faces

__all__ = [
    "PlaneFrame",
    "STANDARD_PLANE_NAMES",
    "edge_line",
    "face_axis_line",
    "offset_frame",
    "rotate_frame_about_line",
    "plane_frame",
    "plane_intersection_line",
    "standard_plane_frame",
    "StaleReferenceError",
    "edge_reference",
    "face_plane_frame",
    "face_reference",
    "resolve_edge_reference",
    "resolve_face_reference",
    "resolve_vertex_reference",
    "vertex_reference",
]

Vec3 = tuple[float, float, float]

_DIR_TOL_DEG = 1.0
_REL = 1e-6


class StaleReferenceError(KernelError):
    """A saved reference no longer resolves; the message is user-facing (zh-TW)."""


@dataclass(frozen=True)
class PlaneFrame:
    """Orthonormal frame of a planar face: ``normal = x_dir x y_dir``."""

    origin: Vec3
    x_dir: Vec3
    y_dir: Vec3

    @property
    def normal(self) -> Vec3:
        return _cross(self.x_dir, self.y_dir)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(_dot(v, v))
    return (v[0] / n, v[1] / n, v[2] / n)


def plane_frame(normal: Vec3, point: Vec3) -> PlaneFrame:
    """Frame of the plane through ``point`` with unit ``normal``.

    The origin is the projection of the world origin onto the plane (so it
    does not move when the face grows or shrinks). ``x_dir`` is a world axis
    when the plane is horizontal and otherwise the horizontal direction, so
    ``y_dir`` points up on vertical planes.
    """
    n = _unit(normal)
    offset = _dot(n, point)
    origin = (n[0] * offset, n[1] * offset, n[2] * offset)
    if abs(n[2]) > 0.999999:
        x_dir: Vec3 = (1.0, 0.0, 0.0)
    else:
        x_dir = _unit(_cross((0.0, 0.0, 1.0), n))
    y_dir = _cross(n, x_dir)
    # a +0.0 / -0.0 pair would only make the stored vectors look different
    clean = lambda v: tuple(0.0 if abs(c) < 1e-15 else c for c in v)  # noqa: E731
    return PlaneFrame(clean(origin), clean(x_dir), clean(y_dir))  # type: ignore[arg-type]


def face_plane_frame(shape: cadquery.Shape, face_index: int) -> PlaneFrame:
    """Sketch frame of a planar face, outward normal; ``StaleReferenceError`` if not planar."""
    faces = list_faces(shape)
    if not 0 <= face_index < len(faces):
        raise StaleReferenceError(f"面編號 {face_index} 超出範圍")
    info = faces[face_index]
    if info.surface_type != "plane" or info.normal is None:
        raise StaleReferenceError("所選的面不是平面")
    return plane_frame(info.normal, info.center)


# ---------------------------------------------------------------------------
# building references
# ---------------------------------------------------------------------------


def _point(p: Vec3) -> list[float]:
    return [float(p[0]), float(p[1]), float(p[2])]


def _range(value: float) -> dict:
    slack = _REL * max(1.0, abs(value))
    return {"min": max(0.0, value - slack), "max": value + slack}


def _spec(filters: list[dict], center: Vec3) -> dict:
    return {
        "filters": filters,
        "pick": {"nearest": _point(center)},
        "expect": {"min": 1, "max": 1},
    }


def face_reference(shape: cadquery.Shape, face_index: int) -> dict:
    """A selector spec that resolves back to ``face_index`` (see module docstring)."""
    faces = list_faces(shape)
    if not 0 <= face_index < len(faces):
        raise StaleReferenceError(f"面編號 {face_index} 超出範圍 [0, {len(faces) - 1}]")
    info = faces[face_index]
    filters: list[dict] = [{"type": info.surface_type}]
    if info.surface_type == "plane" and info.normal is not None:
        filters.append({"normal": {"dir": _point(info.normal), "angle_tol": _DIR_TOL_DEG}})
    elif info.axis is not None:
        filters.append({"axis_parallel": {"dir": _point(info.axis), "angle_tol": _DIR_TOL_DEG}})
    stricter: list[dict] = []
    if info.radius is not None:
        stricter.append({"radius": _range(info.radius)})
    stricter.append({"area": _range(info.area)})
    spec = _verified(lambda spec: select_faces(shape, spec), face_index, filters, stricter, info.center)
    assert spec is not None  # the index filter always round-trips
    return spec


def edge_reference(shape: cadquery.Shape, edge_index: int) -> dict:
    """A selector spec that resolves back to ``edge_index``.

    An edge between two faces is described by those faces (``between_faces``),
    which keeps it when a dimension moves it by more than the model is wide;
    other edges fall back on type, direction and the nearest centre.
    """
    edges = list_edges(shape)
    if not 0 <= edge_index < len(edges):
        raise StaleReferenceError(f"邊編號 {edge_index} 超出範圍 [0, {len(edges) - 1}]")
    info = edges[edge_index]
    filters: list[dict] = [{"type": info.curve_type}]
    if info.direction is not None:
        filters.append({"direction": {"dir": _point(info.direction), "angle_tol": _DIR_TOL_DEG}})
    stricter: list[dict] = []
    if info.radius is not None:
        stricter.append({"radius": _range(info.radius)})
    stricter.append({"length": _range(info.length)})

    def select(spec: dict) -> list[int]:
        return select_edges(shape, spec)

    if len(info.face_indices) == 2:
        pair = [face_reference(shape, face) for face in info.face_indices]
        spec = _verified(
            select, edge_index, [*filters, {"between_faces": pair}], stricter, info.center, last_resort=False
        )
        if spec is not None:
            return spec
    spec = _verified(select, edge_index, filters, stricter, info.center)
    assert spec is not None
    return spec


def _verified(
    select, index: int, filters: list[dict], stricter: list[dict], center: Vec3, *, last_resort: bool = True
) -> dict | None:
    """Add filters from ``stricter`` (finally the index itself) until the spec round-trips.

    ``None`` when nothing round-trips and ``last_resort`` (the index filter) is off.
    """
    added = list(filters)
    for extra in [None, *stricter, *([{"index": [index]}] if last_resort else [])]:
        if extra is not None:
            added.append(extra)
        spec = _spec(list(added), center)
        try:
            if select(spec) == [index]:
                return spec
        except SelectorError:
            pass
    return None


def vertex_reference(shape: cadquery.Shape, vertex_index: int) -> dict:
    """``{"near": [x, y, z]}``: the vertex closest to the stored position."""
    vertices = shape.Vertices()
    if not 0 <= vertex_index < len(vertices):
        raise StaleReferenceError(f"頂點編號 {vertex_index} 超出範圍")
    v = vertices[vertex_index]
    return {"near": [float(v.X), float(v.Y), float(v.Z)]}


# ---------------------------------------------------------------------------
# resolving references
# ---------------------------------------------------------------------------


def resolve_face_reference(shape: cadquery.Shape | None, spec: object) -> int:
    """Face index of ``spec`` on ``shape``; ``StaleReferenceError`` when it is gone."""
    if shape is None:
        raise StaleReferenceError("沒有可供參照的實體（面參照需要先有實體特徵）")
    try:
        found = select_faces(shape, spec)  # type: ignore[arg-type]
    except SelectorError as exc:
        raise StaleReferenceError(
            f"找不到先前選取的面（上游特徵的變更可能已移除它，請重新選取）：{exc}"
        ) from None
    return found[0]


def resolve_edge_reference(shape: cadquery.Shape | None, spec: object) -> int:
    """Edge index of ``spec`` on ``shape``; ``StaleReferenceError`` when it is gone."""
    if shape is None:
        raise StaleReferenceError("沒有可供參照的實體（邊參照需要先有實體特徵）")
    try:
        found = select_edges(shape, spec)  # type: ignore[arg-type]
    except SelectorError as exc:
        raise StaleReferenceError(
            f"找不到先前選取的邊（上游特徵的變更可能已移除它，請重新選取）：{exc}"
        ) from None
    return found[0]


def resolve_vertex_reference(shape: cadquery.Shape | None, spec: object) -> int:
    """Index of the vertex nearest to ``spec["near"]``."""
    if shape is None:
        raise StaleReferenceError("沒有可供參照的實體（頂點參照需要先有實體特徵）")
    near = spec.get("near") if isinstance(spec, dict) else None
    if (
        not isinstance(near, (list, tuple))
        or len(near) != 3
        or not all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in near)
    ):
        raise StaleReferenceError("頂點參照格式不正確，需要 {\"near\": [x, y, z]}")
    vertices = shape.Vertices()
    if not vertices:
        raise StaleReferenceError("找不到先前選取的頂點（實體已沒有任何頂點）")
    return min(
        range(len(vertices)),
        key=lambda i: math.dist((vertices[i].X, vertices[i].Y, vertices[i].Z), near),
    )


# ---------------------------------------------------------------------------
# datum geometry helpers
# ---------------------------------------------------------------------------

#: The three standard datum planes; identical to ``SketchPlane.named``.
STANDARD_PLANE_NAMES = ("top", "front", "right")
_STANDARD_FRAMES: dict[str, PlaneFrame] = {
    "top": PlaneFrame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "front": PlaneFrame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "right": PlaneFrame((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
}


def standard_plane_frame(name: str) -> PlaneFrame:
    """Frame of the standard datum plane ``name`` (top, front or right)."""
    try:
        return _STANDARD_FRAMES[name]
    except (KeyError, TypeError):
        raise StaleReferenceError(
            f"未知的標準基準面 {name!r}（可用：{'、'.join(STANDARD_PLANE_NAMES)}）"
        ) from None


def offset_frame(frame: PlaneFrame, distance: float) -> PlaneFrame:
    """``frame`` moved ``distance`` along its normal."""
    n = frame.normal
    o = frame.origin
    return PlaneFrame(
        (o[0] + n[0] * distance, o[1] + n[1] * distance, o[2] + n[2] * distance),
        frame.x_dir,
        frame.y_dir,
    )


def rotate_frame_about_line(
    frame: PlaneFrame, point: Vec3, direction: Vec3, angle_deg: float
) -> PlaneFrame:
    """The plane through the line (``point``, ``direction``) tilted ``angle_deg`` from ``frame``.

    The line has to lie in, or be parallel to, the base plane. At 0 degrees the
    result is the base plane moved onto the line; positive angles turn the
    normal right-handed about ``direction``.
    """
    d = _unit(direction)
    n = frame.normal
    if abs(_dot(d, n)) > 1e-6:
        raise StaleReferenceError("旋轉軸必須與基準平面平行（或位於基準平面上）")
    theta = math.radians(angle_deg)
    dn = _cross(d, n)
    rotated = tuple(n[i] * math.cos(theta) + dn[i] * math.sin(theta) for i in range(3))
    y_dir = _cross(rotated, d)  # keeps normal = x_dir x y_dir
    clean = lambda v: tuple(0.0 if abs(c) < 1e-15 else c for c in v)  # noqa: E731
    return PlaneFrame(tuple(point), clean(d), clean(y_dir))  # type: ignore[arg-type]


def edge_line(shape: cadquery.Shape, edge_index: int) -> tuple[Vec3, Vec3]:
    """(start point, unit direction) of a straight edge."""
    edges = list_edges(shape)
    if not 0 <= edge_index < len(edges):
        raise StaleReferenceError(f"邊編號 {edge_index} 超出範圍")
    info = edges[edge_index]
    if info.curve_type != "line" or info.direction is None:
        raise StaleReferenceError("所選的邊不是直線")
    return info.start, info.direction


def face_axis_line(shape: cadquery.Shape, face_index: int) -> tuple[Vec3, Vec3]:
    """(point on axis, unit direction) of a cylindrical or conical face."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    faces = shape.Faces()
    if not 0 <= face_index < len(faces):
        raise StaleReferenceError(f"面編號 {face_index} 超出範圍")
    adaptor = BRepAdaptor_Surface(faces[face_index].wrapped, True)
    kind = faces[face_index].geomType()
    if kind == "CYLINDER":
        axis = adaptor.Cylinder().Axis()
    elif kind == "CONE":
        axis = adaptor.Cone().Axis()
    else:
        raise StaleReferenceError("所選的面不是圓柱面或圓錐面，沒有軸線")
    loc, d = axis.Location(), axis.Direction()
    return (loc.X(), loc.Y(), loc.Z()), _unit((d.X(), d.Y(), d.Z()))


def plane_intersection_line(a: PlaneFrame, b: PlaneFrame) -> tuple[Vec3, Vec3]:
    """(point, unit direction) of the line where two planes meet."""
    n1, n2 = a.normal, b.normal
    u = _cross(n1, n2)
    uu = _dot(u, u)
    if uu < 1e-12:
        raise StaleReferenceError("兩個平面互相平行，沒有交線")
    d1, d2 = _dot(n1, a.origin), _dot(n2, b.origin)
    t1, t2 = _cross(n2, u), _cross(u, n1)
    point = tuple((d1 * t1[i] + d2 * t2[i]) / uu for i in range(3))
    return point, _unit(u)  # type: ignore[return-value]
