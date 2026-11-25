"""Face/edge topology listing for kernel shapes.

Index conventions (must stay aligned with :mod:`shincad.kernel.mesh`):

- face index = position of the face in ``shape.Faces()`` order;
- edge index = position of the edge in ``shape.Edges()`` order;
- vertex index = position of the vertex in ``shape.Vertices()`` order.

For a given (unchanged) shape object these orders are stable across repeated
calls within the same process.
"""

from __future__ import annotations

import math
import operator
from dataclasses import dataclass

import cadquery
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_Orientation
from OCP.TopoDS import TopoDS

from shincad.kernel.errors import KernelError

_REVERSED = TopAbs_Orientation.TopAbs_REVERSED

_SURFACE_TYPES = {
    "PLANE": "plane",
    "CYLINDER": "cylinder",
    "CONE": "cone",
    "SPHERE": "sphere",
    "TORUS": "torus",
    "BEZIER": "bspline",
    "BSPLINE": "bspline",
}

_CURVE_TYPES = {
    "LINE": "line",
    "CIRCLE": "circle",
    "ELLIPSE": "ellipse",
    "BEZIER": "bspline",
    "BSPLINE": "bspline",
}


@dataclass(frozen=True)
class FaceInfo:
    """Description of one face of a shape.

    ``normal`` is only set for planar faces (outward unit vector); ``radius``
    for cylinder/sphere/cone/torus faces when the adaptor exposes a radius;
    ``axis`` for cylinder/cone faces (axis unit vector). All fields are
    JSON-friendly (tuples only, no numpy/OCC objects).
    """

    index: int
    surface_type: str
    area: float
    center: tuple[float, float, float]
    normal: tuple[float, float, float] | None
    bbox: tuple[tuple[float, float, float], tuple[float, float, float]]
    radius: float | None
    axis: tuple[float, float, float] | None


@dataclass(frozen=True)
class EdgeInfo:
    """Description of one edge of a shape.

    ``center`` is the geometric midpoint at half the edge arc length;
    ``radius``/``direction`` only apply to circle/line curves respectively;
    ``face_indices`` lists (sorted) indices of the faces sharing the edge.
    """

    index: int
    curve_type: str
    length: float
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    center: tuple[float, float, float]
    radius: float | None
    direction: tuple[float, float, float] | None
    face_indices: tuple[int, ...]


def _check_shape(shape: object) -> cadquery.Shape:
    if not isinstance(shape, cadquery.Shape):
        raise KernelError("傳入的形狀不是有效的 cadquery.Shape")
    if not shape.Faces():
        raise KernelError("形狀為空（沒有任何面或邊），無法列出拓撲資訊")
    return shape


def _point_tuple(gp_pnt) -> tuple[float, float, float]:
    return (float(gp_pnt.X()), float(gp_pnt.Y()), float(gp_pnt.Z()))


def _vector_tuple(gp_dir) -> tuple[float, float, float]:
    vec = (float(gp_dir.X()), float(gp_dir.Y()), float(gp_dir.Z()))
    length = math.sqrt(vec[0] ** 2 + vec[1] ** 2 + vec[2] ** 2)
    if length > 1e-12:
        vec = (vec[0] / length, vec[1] / length, vec[2] / length)
    return vec


def _face_bbox(face: cadquery.Face) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    bb = face.BoundingBox()
    return (
        (float(bb.xmin), float(bb.ymin), float(bb.zmin)),
        (float(bb.xmax), float(bb.ymax), float(bb.zmax)),
    )


def _face_info(index: int, face: cadquery.Face) -> FaceInfo:
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    surface_type = _SURFACE_TYPES.get(face.geomType(), "other")
    center = face.Center()
    normal: tuple[float, float, float] | None = None
    radius: float | None = None
    axis: tuple[float, float, float] | None = None
    if surface_type == "plane":
        plane = adaptor.Plane()
        # Axis().Direction() alone is unreliable for faces inside shapes with
        # non-identity locations; the local XAxis/YAxis cross product tracks
        # the surface parametrization and is transformed per-face instead.
        x_dir = plane.XAxis().Direction()
        y_dir = plane.YAxis().Direction()
        cx = x_dir.Y() * y_dir.Z() - x_dir.Z() * y_dir.Y()
        cy = x_dir.Z() * y_dir.X() - x_dir.X() * y_dir.Z()
        cz = x_dir.X() * y_dir.Y() - x_dir.Y() * y_dir.X()
        length = math.sqrt(cx * cx + cy * cy + cz * cz)
        plane_normal = (cx / length, cy / length, cz / length)
        if face.wrapped.Orientation() == _REVERSED:
            plane_normal = (-plane_normal[0], -plane_normal[1], -plane_normal[2])
        normal = plane_normal
    elif surface_type == "cylinder":
        cylinder = adaptor.Cylinder()
        radius = float(cylinder.Radius())
        axis = _vector_tuple(cylinder.Axis().Direction())
    elif surface_type == "sphere":
        sphere = adaptor.Sphere()
        radius = float(sphere.Radius())
    elif surface_type == "cone":
        cone = adaptor.Cone()
        radius = float(cone.RefRadius())
        axis = _vector_tuple(cone.Axis().Direction())
    elif surface_type == "torus":
        torus = adaptor.Torus()
        radius = float(torus.MinorRadius())
    return FaceInfo(
        index=index,
        surface_type=surface_type,
        area=float(face.Area()),
        center=(float(center.x), float(center.y), float(center.z)),
        normal=normal,
        bbox=_face_bbox(face),
        radius=radius,
        axis=axis,
    )


def _edge_info(
    index: int,
    edge: cadquery.Edge,
    face_indices: tuple[int, ...],
) -> EdgeInfo:
    curve_type = _CURVE_TYPES.get(edge.geomType(), "other")
    start = _point_tuple(edge.startPoint().toPnt())
    end = _point_tuple(edge.endPoint().toPnt())
    mid = edge.positionAt(0.5)
    center = (float(mid.x), float(mid.y), float(mid.z))
    radius: float | None = None
    direction: tuple[float, float, float] | None = None
    if curve_type == "circle":
        radius = float(edge.radius())
    elif curve_type == "line":
        delta = (
            end[0] - start[0],
            end[1] - start[1],
            end[2] - start[2],
        )
        length = edge.Length()
        if length > 1e-12:
            direction = (delta[0] / length, delta[1] / length, delta[2] / length)
    return EdgeInfo(
        index=index,
        curve_type=curve_type,
        length=float(edge.Length()),
        start=start,
        end=end,
        center=center,
        radius=radius,
        direction=direction,
        face_indices=face_indices,
    )


def _edge_to_face_indices(shape: cadquery.Shape) -> dict[int, tuple[int, ...]]:
    """Map edge index -> sorted tuple of face indices sharing that edge."""
    ancestor_map = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, ancestor_map)
    face_map = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape.wrapped, TopAbs_FACE, face_map)
    edge_faces: dict[int, tuple[int, ...]] = {}
    for edge_index, edge in enumerate(shape.Edges()):
        ancestors = ancestor_map.FindFromKey(edge.wrapped)
        indices: list[int] = []
        # Stepping by Size() avoids the StopIteration that ends a plain
        # ``for`` over an OCP list; that exception is costly (~0.4 s for 600 edges).
        iterator = iter(ancestors)
        for _ in range(ancestors.Size()):
            occ_face = next(iterator)
            face_ds = TopoDS.Face_s(occ_face)
            face_index = face_map.FindIndex(face_ds) - 1
            if face_index >= 0:
                indices.append(face_index)
                continue
            # Identity in the map can differ by location/tolerance context;
            # fall back to a linear IsSame scan over shape.Faces() order.
            for candidate_index, face in enumerate(shape.Faces()):
                if face.wrapped.IsSame(face_ds):
                    indices.append(candidate_index)
                    break
        edge_faces[edge_index] = tuple(sorted(set(indices)))
    return edge_faces


def list_faces(shape: cadquery.Shape) -> list[FaceInfo]:
    """Return one :class:`FaceInfo` per face, ordered by face index."""
    checked = _check_shape(shape)
    infos: list[FaceInfo] = []
    for index, face in enumerate(checked.Faces()):
        infos.append(_face_info(index, face))
    return infos


def list_edges(shape: cadquery.Shape) -> list[EdgeInfo]:
    """Return one :class:`EdgeInfo` per edge, ordered by edge index."""
    checked = _check_shape(shape)
    edge_faces = _edge_to_face_indices(checked)
    infos: list[EdgeInfo] = []
    for index, edge in enumerate(checked.Edges()):
        infos.append(_edge_info(index, edge, edge_faces.get(index, ())))
    return infos


def get_face(shape: cadquery.Shape, index: int) -> cadquery.Face:
    """Return the face at ``index`` (``shape.Faces()`` order); IndexError when out of range."""
    _check_shape(shape)
    faces = shape.Faces()
    raw = index
    try:
        index = operator.index(index)
    except TypeError:
        index = None
    if isinstance(raw, bool) or index is None:
        # echo the original value, not the failed operator.index placeholder
        raise IndexError(f"面索引必須是整數，收到 {raw!r}")
    if index < 0 or index >= len(faces):
        raise IndexError(f"面索引 {index} 超出範圍 [0, {len(faces) - 1}]")
    return faces[index]


def get_edge(shape: cadquery.Shape, index: int) -> cadquery.Edge:
    """Return the edge at ``index`` (``shape.Edges()`` order); IndexError when out of range."""
    _check_shape(shape)
    edges = shape.Edges()
    raw = index
    try:
        index = operator.index(index)
    except TypeError:
        index = None
    if isinstance(raw, bool) or index is None:
        # echo the original value, not the failed operator.index placeholder
        raise IndexError(f"邊索引必須是整數，收到 {raw!r}")
    if index < 0 or index >= len(edges):
        raise IndexError(f"邊索引 {index} 超出範圍 [0, {len(edges) - 1}]")
    return edges[index]


def face_index_of(shape: cadquery.Shape, face: cadquery.Face) -> int:
    """Return the index of ``face`` in ``shape.Faces()`` via topological identity.

    Raises ``ValueError`` when the face does not belong to ``shape``.
    """
    checked = _check_shape(shape)
    if not isinstance(face, cadquery.Face):
        raise TypeError(f"face 必須是 cadquery.Face，收到 {face!r}")
    target = face.wrapped
    for index, candidate in enumerate(checked.Faces()):
        if candidate.wrapped.IsSame(target):
            return index
    raise ValueError("此面不屬於該形狀（找不到對應的面索引）")


def edge_index_of(shape: cadquery.Shape, edge: cadquery.Edge) -> int:
    """Return the index of ``edge`` in ``shape.Edges()`` via topological identity.

    Raises ``ValueError`` when the edge does not belong to ``shape``.
    """
    checked = _check_shape(shape)
    if not isinstance(edge, cadquery.Edge):
        raise TypeError(f"edge 必須是 cadquery.Edge，收到 {edge!r}")
    target = edge.wrapped
    for index, candidate in enumerate(checked.Edges()):
        if candidate.wrapped.IsSame(target):
            return index
    raise ValueError("此邊不屬於該形狀（找不到對應的邊索引）")
