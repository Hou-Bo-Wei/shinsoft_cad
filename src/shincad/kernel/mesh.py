"""Mesh tessellation of kernel shapes.

Index conventions shared with :mod:`shincad.kernel.topology`:

- face index = position of the face in ``shape.Faces()`` order;
- edge index = position of the edge in ``shape.Edges()`` order;
- vertex index = position of the vertex in ``shape.Vertices()`` order.

For a given (unchanged) shape object these orders are stable across repeated
calls, so per-face/per-edge data produced here can be aligned with the
topology listings by index.
"""

from __future__ import annotations

from dataclasses import dataclass
import numbers

import numpy as np
import cadquery
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.GeomLProp import GeomLProp_SLProps
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.TopAbs import TopAbs_Orientation
from OCP.TopLoc import TopLoc_Location

from shincad.kernel.errors import KernelError

_REVERSED = TopAbs_Orientation.TopAbs_REVERSED

_MIN_TOLERANCE = 1e-6
_MAX_TOLERANCE = 1e6

_TOLERANCE_MESSAGE = (
    "{name} 必須是有限正數且在 [{min}, {max}] 範圍內，收到 {value!r}"
)


def _check_tolerance(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(_TOLERANCE_MESSAGE.format(name=name, min=_MIN_TOLERANCE, max=_MAX_TOLERANCE, value=value))
    number = float(value)
    if (
        not np.isfinite(number)
        or number < _MIN_TOLERANCE
        or number > _MAX_TOLERANCE
    ):
        raise ValueError(_TOLERANCE_MESSAGE.format(name=name, min=_MIN_TOLERANCE, max=_MAX_TOLERANCE, value=value))
    return number


def _check_shape(shape: object) -> cadquery.Shape:
    if not isinstance(shape, cadquery.Shape):
        raise KernelError("傳入的形狀不是有效的 cadquery.Shape")
    if not shape.Faces():
        raise KernelError("形狀為空（沒有任何面），無法建立網格")
    return shape


@dataclass(frozen=True)
class FaceMesh:
    """Tessellated mesh of a single face.

    ``vertices`` is (N,3) float64 and ``normals`` (N,3) float64 with unit
    length, pointing outward of the solid (into a void/cavity the normal
    points toward the cavity, i.e. away from the material). ``triangles`` is
    (M,3) int64 indexing into ``vertices`` (which only contain this face's
    vertices); each triangle is wound so that ``(v1-v0) x (v2-v0)`` matches
    the outward normal direction.
    """

    index: int
    vertices: np.ndarray
    normals: np.ndarray
    triangles: np.ndarray


@dataclass(frozen=True)
class EdgePolyline:
    """Discretized polyline of a single edge.

    ``points`` is (K,3) float64 with at least 2 points (first/last coincide
    for a closed edge such as a full circle).
    """

    index: int
    points: np.ndarray


_IDENTITY_3X4 = np.array(
    [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
)


def _tessellate_single_face(
    face_wrapped,
    index: int,
) -> FaceMesh:
    rev = face_wrapped.Orientation() == _REVERSED
    location = TopLoc_Location()
    triangulation = BRep_Tool.Triangulation_s(face_wrapped, location)
    if triangulation is None:
        return FaceMesh(
            index=index,
            vertices=np.zeros((0, 3), dtype=np.float64),
            normals=np.zeros((0, 3), dtype=np.float64),
            triangles=np.zeros((0, 3), dtype=np.int64),
        )
    transform = location.Transformation()
    adaptor = BRepAdaptor_Surface(face_wrapped, True)
    surface = adaptor.Surface().Surface()
    # The (u, v) of the nodes belong to the surface in its own frame, which can be placed differently from the
    # triangulation (a cylinder made along Z and turned: the face has no location but its surface has one),
    # so normals take the surface's transformation and the node coordinates keep the triangulation's.
    normal_transform = adaptor.Trsf()

    count = triangulation.NbNodes()
    node_get = triangulation.Node
    uv_get = triangulation.UVNode

    # Hot loop over nodes: Node(i) reads stay per-node (no bulk API), but
    # gp_Trsf applied per node is skipped when it is exactly the identity
    # (verified element-wise over all 12 matrix values).
    transform_values = np.array(
        [[transform.Value(r, c) for c in range(1, 5)] for r in range(1, 4)],
        dtype=np.float64,
    )
    exact_identity = bool(count) and np.array_equal(transform_values, _IDENTITY_3X4)

    if exact_identity:
        vertices = np.array([node_get(i).Coord() for i in range(1, count + 1)], dtype=np.float64)
    else:
        vertices = np.array(
            [node_get(i).Transformed(transform).Coord() for i in range(1, count + 1)],
            dtype=np.float64,
        )
    normals = np.zeros((count, 3), dtype=np.float64)
    node_defined = np.zeros(count, dtype=bool)

    # Plane faces have a UV-independent normal: one SLProps query serves the
    # whole face; every other surface needs the generic per-node loop.
    shared = None
    if count and surface.DynamicType().Name() == "Geom_Plane":
        uv0 = uv_get(1)
        shared = _single_normal(surface, normal_transform, uv0.X(), uv0.Y(), rev)
    if shared is not None:
        normals[:] = shared
        node_defined[:] = True
    elif count:
        reused = GeomLProp_SLProps(surface, 0.0, 0.0, 1, 1e-12)
        set_params = reused.SetParameters
        is_norm = reused.IsNormalDefined
        get_norm = reused.Normal
        normals_raw = np.zeros((count, 3), dtype=np.float64)
        defined_flag = np.zeros(count, dtype=bool)
        for i in range(1, count + 1):
            uv = uv_get(i)
            set_params(uv.X(), uv.Y())
            if not is_norm():
                continue
            # At sphere-pole UVs D1U x D1V degenerates to ~0, and the normal
            # isolated from that cross product is arbitrary (it flips); such
            # nodes must go to the triangle-mean repair instead.
            if reused.D1U().Crossed(reused.D1V()).Magnitude() < 1e-9:
                continue
            normal = get_norm().Transformed(normal_transform)
            normals_raw[i - 1, 0] = normal.X()
            normals_raw[i - 1, 1] = normal.Y()
            normals_raw[i - 1, 2] = normal.Z()
            defined_flag[i - 1] = True
        lengths = np.linalg.norm(normals_raw, axis=1)
        good = defined_flag & (lengths > 1e-12)
        if np.any(good):
            normals[good] = normals_raw[good] / lengths[good, None]
            if rev:
                np.negative(normals, out=normals, where=good[:, None])
            node_defined = good

    triangles_total = triangulation.NbTriangles()
    tri_get = triangulation.Triangle
    tris_raw = np.array(
        [tri_get(i).Get() for i in range(1, triangles_total + 1)], dtype=np.int64
    )
    tris_raw -= 1

    if triangles_total:
        va = vertices[tris_raw[:, 0]]
        vb = vertices[tris_raw[:, 1]]
        vc = vertices[tris_raw[:, 2]]
        cross = np.cross(vb - va, vc - va)
        areas = 0.5 * np.linalg.norm(cross, axis=1)
        keep = areas >= 1e-12
        kept = np.flatnonzero(keep)
        # Degenerate zero-area slivers: dropping them repairs the zero vector
        # normals their nodes would otherwise inherit.
        cross_kept = cross[kept]
        tri_dirs = cross_kept / (areas[kept] * 2.0)[:, None]
        if rev:
            # repair directions must follow face orientation, so on REVERSED
            # faces they point out of the material like the per-node normals;
            # cross_kept stays un-negated for the winding check below.
            tri_dirs = -tri_dirs
        tris_kept = tris_raw[kept]
    else:
        kept = np.zeros(0, dtype=np.int64)
        cross_kept = np.zeros((0, 3))
        tri_dirs = np.zeros((0, 3))
        tris_kept = np.zeros((0, 3), dtype=np.int64)

    if kept.size and not np.all(node_defined):
        _repair_undefined_normals(normals, node_defined, tri_dirs, tris_kept)

    tris = tris_kept
    if kept.size:
        axis_sum = normals[tris_kept[:, 0]] + normals[tris_kept[:, 1]] + normals[tris_kept[:, 2]]
        aligned = (
            cross_kept[:, 0] * axis_sum[:, 0]
            + cross_kept[:, 1] * axis_sum[:, 1]
            + cross_kept[:, 2] * axis_sum[:, 2]
        )
        swap = aligned < 0.0
        if np.any(swap):
            b_col = tris_kept[:, 1].copy()
            c_col = tris_kept[:, 2].copy()
            tris_kept[swap, 1] = c_col[swap]
            tris_kept[swap, 2] = b_col[swap]
        tris = tris_kept
    return FaceMesh(index=index, vertices=vertices, normals=normals, triangles=tris)


def _single_normal(surface, transform, u: float, v: float, rev: bool):
    """Shared outward unit normal at (u, v), or None when unusable."""
    props = GeomLProp_SLProps(surface, u, v, 1, 1e-12)
    if not props.IsNormalDefined():
        return None
    normal = props.Normal().Transformed(transform)
    vec = np.array([normal.X(), normal.Y(), normal.Z()])
    length = float(np.linalg.norm(vec))
    if length <= 1e-12:
        return None
    vec /= length
    if rev:
        vec = -vec
    return vec


def _repair_undefined_normals(
    normals: np.ndarray,
    node_defined: np.ndarray,
    tri_dirs: np.ndarray,
    tris_kept: np.ndarray,
) -> None:
    """Fill undefined node normals with three-level fallbacks.

    1. mean direction of adjacent kept triangles; 2. face-wide mean of kept
    triangle directions; 3. mean of already-defined node normals. Each level
    is only applied when its own average is a usable (non-zero) vector.
    """
    still = ~node_defined
    node_sums = np.zeros(normals.shape, dtype=np.float64)
    np.add.at(node_sums, tris_kept.ravel(), np.repeat(tri_dirs, 3, axis=0))
    for i in np.flatnonzero(still):
        length = float(np.linalg.norm(node_sums[i]))
        if length > 1e-12:
            normals[i] = node_sums[i] / length
            node_defined[i] = True
    still = ~node_defined
    if np.any(still):
        face_mean = tri_dirs.sum(axis=0)
        face_length = float(np.linalg.norm(face_mean))
        if face_length > 1e-12:
            for i in np.flatnonzero(still):
                normals[i] = face_mean / face_length
                node_defined[i] = True
    still = ~node_defined
    if np.any(still):
        defined = np.flatnonzero(node_defined)
        if defined.size:
            defined_mean = normals[defined].mean(axis=0)
            mean_length = float(np.linalg.norm(defined_mean))
            if mean_length > 1e-12:
                for i in np.flatnonzero(still):
                    normals[i] = defined_mean / mean_length
                    node_defined[i] = True


def tessellate_faces(
    shape: cadquery.Shape,
    tolerance: float = 0.1,
    angular_tolerance: float = 0.1,
) -> list[FaceMesh]:
    """Tessellate each face of ``shape`` into a separate :class:`FaceMesh`.

    The returned list is ordered by face index (``shape.Faces()`` order);
    faces without a triangulation get empty vertices/normals ((0,3)) and
    triangles ((0,3)).
    """
    tol = _check_tolerance("tolerance", tolerance)
    angular = _check_tolerance("angular_tolerance", angular_tolerance)
    checked = _check_shape(shape)

    # Reuse existing triangulation when valid: meshing an already-meshed
    # shape at a different tolerance would otherwise keep stale triangles.
    BRepTools.Clean_s(checked.wrapped)
    BRepMesh_IncrementalMesh(checked.wrapped, tol, False, angular, True)
    meshes: list[FaceMesh] = []
    for index, face in enumerate(checked.Faces()):
        meshes.append(_tessellate_single_face(face.wrapped, index))
    return meshes


def _discretize_single_edge(
    edge_wrapped,
    index: int,
    tolerance: float,
) -> EdgePolyline:
    curve = BRepAdaptor_Curve(edge_wrapped)
    deflection = GCPnts_QuasiUniformDeflection(curve, tolerance)
    if not deflection.IsDone() or deflection.NbPoints() < 1:
        raise KernelError(f"邊 {index} 的折線離散失敗")
    count = deflection.NbPoints()
    points = np.zeros((count, 3), dtype=np.float64)
    for i in range(1, count + 1):
        pnt = deflection.Value(i)
        points[i - 1] = (pnt.X(), pnt.Y(), pnt.Z())
    if edge_wrapped.Orientation() == _REVERSED:
        # QuasiUniformDeflection ignores edge orientation: for REVERSED
        # edges the sample order runs against the parametric direction, so
        # reverse it to match EdgeInfo.start/end convention.
        points = points[::-1].copy()
    if curve.IsClosed():
        first = points[0]
        last = points[-1]
        if np.linalg.norm(first - last) > tolerance:
            points = np.vstack([points, first])
    return EdgePolyline(index=index, points=points)


def discretize_edges(
    shape: cadquery.Shape,
    tolerance: float = 0.1,
) -> list[EdgePolyline]:
    """Discretize each edge of ``shape`` into a separate :class:`EdgePolyline`.

    Ordered by edge index (``shape.Edges()`` order). Straight edges yield
    2 points; curved edges are sampled so the chordal deflection stays within
    ``tolerance``; closed edges repeat the first point at the end.
    """
    tol = _check_tolerance("tolerance", tolerance)
    checked = _check_shape(shape)

    polylines: list[EdgePolyline] = []
    for index, edge in enumerate(checked.Edges()):
        polylines.append(_discretize_single_edge(edge.wrapped, index, tol))
    return polylines


def tessellate(
    shape: cadquery.Shape,
    tolerance: float = 0.1,
    angular_tolerance: float = 0.1,
) -> tuple[np.ndarray, np.ndarray]:
    """Tessellate a shape into (vertices (N,3) float64, triangles (M,3) int64)."""
    verts, triangles = shape.tessellate(tolerance, angular_tolerance)
    vertices = np.asarray([(v.x, v.y, v.z) for v in verts], dtype=np.float64)
    indices = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    return vertices, indices
