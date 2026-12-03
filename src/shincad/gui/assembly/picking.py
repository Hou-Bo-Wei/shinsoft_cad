"""Picking of faces, edges and vertices across all components of an assembly.

Each part is tessellated once (``LocalMesh``, in the part's own coordinates); the combined pick
scene transforms those arrays to world coordinates and numbers faces, edges and vertices
globally, remembering which component and local index each number stands for. Picks handed to
the rest of the GUI are always ``Pick(kind, index=<local index>, key=<component id>)``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from shincad.gui.assembly.datums import DatumItem
from shincad.gui.pick_scene import (
    MESH_ANGULAR_TOLERANCE,
    MESH_TOLERANCE,
    ORIGIN_TOL_PX,
    Geometry,
    PickScene,
    View,
    _Lines,
)
from shincad.gui.selection import Pick
from shincad.kernel.mesh import discretize_edges, tessellate_faces

__all__ = ["AssemblyPickScene", "LocalMesh", "coarse_mesh", "local_mesh"]


@dataclass
class LocalMesh:
    tri: np.ndarray  # (K, 3, 3)
    tri_face: np.ndarray  # (K,) local face index per triangle
    edges: list[tuple[int, np.ndarray]]  # (local edge index, polyline points)
    vertices: np.ndarray  # (V, 3)


_CACHE: dict[int, tuple[object, LocalMesh]] = {}


def local_mesh(shape) -> LocalMesh:  # type: ignore[no-untyped-def]
    """Pick geometry of ``shape`` (cached for as long as the shape object is alive)."""
    cached = _CACHE.get(id(shape))
    if cached is not None and cached[0] is shape:
        return cached[1]
    tris, owners = [], []
    for mesh in tessellate_faces(shape, MESH_TOLERANCE, MESH_ANGULAR_TOLERANCE):
        if len(mesh.triangles):
            tris.append(mesh.vertices[mesh.triangles])
            owners.append(np.full(len(mesh.triangles), mesh.index, dtype=int))
    edges = [(p.index, np.asarray(p.points, dtype=float)) for p in discretize_edges(shape, MESH_TOLERANCE)]
    vertices = np.array([[v.X, v.Y, v.Z] for v in shape.Vertices()], dtype=float).reshape(-1, 3)
    result = LocalMesh(
        np.concatenate(tris) if tris else np.zeros((0, 3, 3)),
        np.concatenate(owners) if owners else np.zeros(0, dtype=int),
        edges,
        vertices,
    )
    if len(_CACHE) > 64:
        _CACHE.clear()
    _CACHE[id(shape)] = (shape, result)
    return result


def coarse_mesh(vertices: np.ndarray, triangles: np.ndarray) -> LocalMesh:
    """Pick geometry of a 輕量化 component: its cached triangles as one face (no edges, no vertices to pick)."""
    tri = np.asarray(vertices, dtype=float)[np.asarray(triangles, dtype=int)] if len(triangles) else np.zeros((0, 3, 3))
    return LocalMesh(tri, np.zeros(len(tri), dtype=int), [], np.zeros((0, 3)))


class AssemblyPickScene(PickScene):
    """``PickScene`` over several placed components."""

    def __init__(self) -> None:
        super().__init__()
        self._face_owner: list[tuple[str, int]] = []
        self._edge_owner: list[tuple[str, int]] = []
        self._vertex_owner: list[tuple[str, int]] = []
        self._global: dict[tuple[str, str, int], int] = {}
        self._component_faces: dict[str, list[int]] = {}
        # reference geometry (assembly and components): everything can be highlighted, only what is shown can be clicked
        self._d_planes: dict[Pick, np.ndarray] = {}
        self._d_axes: dict[Pick, np.ndarray] = {}
        self._d_origins: dict[Pick, np.ndarray] = {}
        self._shown_origins: list[Pick] = []
        #: the assembly's own 3D curves (Pick("curve", key=id)); highlightable, chosen in the tree
        self._d_curves: dict[Pick, np.ndarray] = {}

    def set_curves(self, curves: dict[Pick, np.ndarray]) -> None:
        self._d_curves = dict(curves)

    def set_components(self, items: list[tuple[str, LocalMesh, np.ndarray]]) -> None:
        """Load ``(component id, mesh, 4x4 pose)`` for every visible component."""
        tris, tri_face = [], []
        edge_items: list[tuple[Pick, list[np.ndarray]]] = []
        self._edge_polylines = []
        vertices = []
        self._face_owner, self._edge_owner, self._vertex_owner = [], [], []
        self._global = {}
        self._component_faces = {}
        for cid, mesh, pose in items:
            rot, shift = pose[:3, :3], pose[:3, 3]
            local_faces = sorted({int(f) for f in mesh.tri_face}) if len(mesh.tri_face) else []
            face_base = {}
            for local in local_faces:
                face_base[local] = len(self._face_owner)
                self._face_owner.append((cid, local))
                self._global[(cid, "face", local)] = face_base[local]
            self._component_faces[cid] = list(face_base.values())
            if len(mesh.tri):
                tris.append(mesh.tri @ rot.T + shift)
                tri_face.append(np.array([face_base[int(f)] for f in mesh.tri_face], dtype=int))
            for local, points in mesh.edges:
                number = len(self._edge_owner)
                self._edge_owner.append((cid, local))
                self._global[(cid, "edge", local)] = number
                world = points @ rot.T + shift
                self._edge_polylines.append(world)
                edge_items.append((Pick("edge", number), [world]))
            for local, point in enumerate(mesh.vertices):
                self._global[(cid, "vertex", local)] = len(self._vertex_owner)
                self._vertex_owner.append((cid, local))
                vertices.append(rot @ point + shift)
        self._tri = np.concatenate(tris) if tris else np.zeros((0, 3, 3))
        self._tri_face = np.concatenate(tri_face) if tri_face else np.zeros(0, dtype=int)
        self._edge_lines = _Lines.build(edge_items)
        self._vertices = np.array(vertices, dtype=float).reshape(-1, 3)

    def set_datum_items(self, items: list[DatumItem], shown: set[Pick]) -> None:
        """Load reference geometry in world coordinates; items in ``shown`` can be picked in the view."""
        self._d_planes = {i.pick: i.corners for i in items if i.shape == "plane" and i.corners is not None}
        self._d_axes = {i.pick: i.segment for i in items if i.shape == "axis" and i.segment is not None}
        self._d_origins = {i.pick: i.point for i in items if i.shape == "origin" and i.point is not None}
        self.set_planes({p: c for p, c in self._d_planes.items() if p in shown})
        self.set_axes({p: s for p, s in self._d_axes.items() if p in shown})
        self._shown_origins = [p for p in self._d_origins if p in shown]

    def has_datum(self, pick: Pick) -> bool:
        return pick in self._d_planes or pick in self._d_axes or pick in self._d_origins or pick in self._d_curves

    def pick(self, view: View, x: float, y: float) -> Pick | None:
        found = super().pick(view, x, y)
        if (found is not None and found.kind != "face") or not self._shown_origins:
            return found
        cursor = np.array([x, y], dtype=float)
        points = np.array([self._d_origins[p] for p in self._shown_origins])
        xy, depth = view.project(points)
        dist = np.linalg.norm(xy - cursor, axis=1)
        dist[depth <= 1e-6] = np.inf
        origin, direction = view.ray(x, y)
        face = self._face_hit(view, origin, direction)
        for i in np.argsort(dist):
            if dist[i] > ORIGIN_TOL_PX:
                break
            if face is None or depth[i] <= face[1] + 4.0 * ORIGIN_TOL_PX * view.pixel_size(face[1]) + 1e-3:
                return self._shown_origins[int(i)]
        return found

    # -- translating between global numbers and component picks ---------------------------------

    def to_component_pick(self, pick: Pick | None) -> Pick | None:
        if pick is None or pick.kind not in ("face", "edge", "vertex"):
            return pick
        owners = {"face": self._face_owner, "edge": self._edge_owner, "vertex": self._vertex_owner}[pick.kind]
        if not 0 <= pick.index < len(owners):
            return None
        cid, local = owners[pick.index]
        return Pick(pick.kind, local, cid)

    def to_global_pick(self, pick: Pick) -> Pick | None:
        if pick.kind not in ("face", "edge", "vertex"):
            return pick
        number = self._global.get((pick.key, pick.kind, pick.index))
        return None if number is None else Pick(pick.kind, number)

    def pick_component(self, view: View, x: float, y: float) -> Pick | None:
        return self.to_component_pick(self.pick(view, x, y))

    def geometry_of(self, pick: Pick) -> Geometry:
        """Highlight geometry of a component pick (a whole component highlights all its faces)."""
        if pick.kind in ("datum_plane", "ref_plane"):
            corners = self._d_planes.get(pick)
            if corners is None:
                return Geometry()
            triangles = np.array([[corners[0], corners[1], corners[2]], [corners[0], corners[2], corners[3]]])
            return Geometry(triangles=triangles, lines=[np.vstack([corners, corners[:1]])])
        if pick.kind == "ref_axis":
            segment = self._d_axes.get(pick)
            return Geometry(lines=[segment]) if segment is not None else Geometry()
        if pick.kind == "origin":
            point = self._d_origins.get(pick)
            return Geometry(points=point[None, :]) if point is not None else Geometry()
        if pick.kind == "curve":
            polyline = self._d_curves.get(pick)
            return Geometry(lines=[polyline]) if polyline is not None else Geometry()
        if pick.kind == "component":
            faces = self._component_faces.get(pick.key, [])
            if not faces:
                return Geometry()
            mask = np.isin(self._tri_face, faces)
            return Geometry(triangles=self._tri[mask]) if mask.any() else Geometry()
        mapped = self.to_global_pick(pick)
        return self.geometry(mapped) if mapped is not None else Geometry()

    def face_point_of(self, view: View, x: float, y: float) -> tuple[str, tuple[float, float, float]] | None:
        """(component id, world point) of the face under the pixel."""
        hit = self.face_point(view, x, y)
        if hit is None:
            return None
        cid, _ = self._face_owner[hit[0]]
        return cid, hit[1]
