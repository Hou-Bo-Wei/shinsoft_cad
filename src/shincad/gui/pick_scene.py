"""Screen-space picking of the model and of datum items (numpy only, no GL needed).

``PickScene`` holds triangles (with their face index), edge polylines, vertices,
sketch wires, datum/reference planes and axes. ``pick`` returns the item under
a pixel: vertices beat edges, edges beat thin items (axes, plane borders,
sketch wires, the origin), and those beat faces. Planes are picked by their
border only: their translucent fill covers most of the view and would swallow
every click on empty space. Items behind a face are not picked.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from shincad.gui import vtk_api as vtk

from shincad.gui.selection import Pick
from shincad.kernel.bodies import face_body_indices
from shincad.kernel.mesh import discretize_edges, tessellate_faces
from shincad.kernel.surfaces import has_surface_bodies, surface_face_owners

VERTEX_TOL_PX = 8.0
EDGE_TOL_PX = 6.0
THIN_TOL_PX = 6.0
ORIGIN_TOL_PX = 9.0
MESH_TOLERANCE = 0.1
MESH_ANGULAR_TOLERANCE = 0.1


class View:
    """World <-> display mapping of a vtkRenderer (display y counted from the bottom)."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        camera = renderer.GetActiveCamera()
        width, height = renderer.GetSize()
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        matrix = camera.GetCompositeProjectionTransformMatrix(self.width / self.height, -1.0, 1.0)
        self.matrix = np.array([[matrix.GetElement(r, c) for c in range(4)] for r in range(4)])
        self.inverse = np.linalg.inv(self.matrix)
        self.position = np.array(camera.GetPosition(), dtype=float)
        focal = np.array(camera.GetFocalPoint(), dtype=float)
        direction = focal - self.position
        self.direction = direction / np.linalg.norm(direction)
        self.parallel = bool(camera.GetParallelProjection())
        self.parallel_scale = camera.GetParallelScale()
        self.view_angle = camera.GetViewAngle()

    def project(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Display xy (N,2) and view depth (N,) of world ``points`` (N,3)."""
        count = len(points)
        homogeneous = np.hstack([points, np.ones((count, 1))])
        clip = homogeneous @ self.matrix.T
        w = clip[:, 3].copy()
        w[np.abs(w) < 1e-12] = 1e-12
        ndc = clip[:, :3] / w[:, None]
        xy = np.column_stack(
            [(ndc[:, 0] * 0.5 + 0.5) * self.width, (ndc[:, 1] * 0.5 + 0.5) * self.height]
        )
        depth = (points - self.position) @ self.direction
        return xy, depth

    def ray(self, x: float, y: float) -> tuple[np.ndarray, np.ndarray]:
        """Ray origin (on the near plane) and unit direction through display (x, y)."""
        nx = 2.0 * x / self.width - 1.0
        ny = 2.0 * y / self.height - 1.0
        near = self.inverse @ np.array([nx, ny, -1.0, 1.0])
        far = self.inverse @ np.array([nx, ny, 1.0, 1.0])
        near = near[:3] / near[3]
        far = far[:3] / far[3]
        direction = far - near
        return near, direction / np.linalg.norm(direction)

    def pixel_size(self, depth: float) -> float:
        """World size of one pixel at ``depth`` in front of the camera."""
        if self.parallel:
            return 2.0 * self.parallel_scale / self.height
        return 2.0 * max(depth, 1e-6) * math.tan(math.radians(self.view_angle) / 2.0) / self.height


@dataclass
class Geometry:
    """What to draw for a highlighted pick."""

    triangles: np.ndarray | None = None  # (K, 3, 3)
    lines: list[np.ndarray] = field(default_factory=list)  # polylines (n, 3)
    points: np.ndarray | None = None  # (n, 3)


def _segment_distances(
    xy: np.ndarray, depth: np.ndarray, seg: np.ndarray, cursor: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Screen distance from ``cursor`` to each segment and the view depth at the nearest point."""
    a, b = xy[seg[:, 0]], xy[seg[:, 1]]
    ab = b - a
    length2 = np.einsum("ij,ij->i", ab, ab)
    length2[length2 < 1e-12] = 1e-12
    t = np.clip(np.einsum("ij,ij->i", cursor - a, ab) / length2, 0.0, 1.0)
    nearest = a + ab * t[:, None]
    dist = np.linalg.norm(nearest - cursor, axis=1)
    seg_depth = depth[seg[:, 0]] + t * (depth[seg[:, 1]] - depth[seg[:, 0]])
    # a segment with an end behind the camera cannot be projected sensibly
    behind = (depth[seg[:, 0]] <= 1e-6) | (depth[seg[:, 1]] <= 1e-6)
    dist[behind] = np.inf
    return dist, seg_depth


class _Lines:
    """A set of polylines flattened for vectorised screen-space tests."""

    def __init__(self) -> None:
        self.points = np.zeros((0, 3))
        self.seg = np.zeros((0, 2), dtype=int)
        self.owner = np.zeros(0, dtype=int)
        self.owners: list[Pick] = []

    @classmethod
    def build(cls, items: list[tuple[Pick, list[np.ndarray]]]) -> "_Lines":
        lines = cls()
        points: list[np.ndarray] = []
        segs: list[tuple[int, int]] = []
        owner: list[int] = []
        count = 0
        for pick, polylines in items:
            lines.owners.append(pick)
            for polyline in polylines:
                poly = np.asarray(polyline, dtype=float).reshape(-1, 3)
                if len(poly) < 2:
                    continue
                points.append(poly)
                for i in range(len(poly) - 1):
                    segs.append((count + i, count + i + 1))
                    owner.append(len(lines.owners) - 1)
                count += len(poly)
        if points:
            lines.points = np.vstack(points)
            lines.seg = np.array(segs, dtype=int)
            lines.owner = np.array(owner, dtype=int)
        return lines

    def nearest(
        self, view: View, cursor: np.ndarray, tol: float, hidden=None, cut=()  # type: ignore[no-untyped-def]
    ) -> tuple[Pick, float, float] | None:
        """(owner, screen distance, depth) of the best owner within ``tol`` pixels.

        Closest first (differences below half a pixel count as equal, then the
        nearer one to the camera wins); ``hidden(depth)`` skips occluded ones.
        """
        if not len(self.seg):
            return None
        xy, depth = view.project(self.points)
        dist, seg_depth = _segment_distances(xy, depth, self.seg, cursor)
        if cut:  # a segment whose middle a section view cuts away cannot be hit
            dist[cut_away((self.points[self.seg[:, 0]] + self.points[self.seg[:, 1]]) / 2.0, cut)] = np.inf
        near = np.flatnonzero(dist <= tol)
        if not len(near):
            return None
        order = near[np.lexsort((seg_depth[near], np.round(dist[near] * 2.0)))]
        for i in order:
            if hidden is None or not hidden(float(seg_depth[i])):
                return self.owners[int(self.owner[i])], float(dist[i]), float(seg_depth[i])
        return None


#: A point this far (mm) inside a section plane's cut-away side still counts as kept (rounding of the cut edge).
CUT_TOLERANCE = 1e-6


def cut_away(points: np.ndarray, planes) -> np.ndarray:  # type: ignore[no-untyped-def]
    """Mask of the ``(n, 3)`` ``points`` a 剖面視角 cuts away; ``planes`` are ``(point, normal)`` pairs, the side the normal
    points to is cut away. Nothing is cut away without planes."""
    mask = np.zeros(len(points), dtype=bool)
    for origin, normal in planes:
        mask |= (points - origin) @ normal > CUT_TOLERANCE
    return mask


def section_cut_planes(viewport) -> list[tuple[np.ndarray, np.ndarray]]:  # type: ignore[no-untyped-def]
    """``(point, normal)`` of the section planes (剖面視角) of a viewport, empty without a section view."""
    view = getattr(viewport, "section_view", None)
    planes = getattr(view, "planes", None) or []
    return [(np.asarray(p.point(), dtype=float), np.asarray(p.normal(), dtype=float)) for p in planes]


def _ray_triangles(
    origin: np.ndarray, direction: np.ndarray, v0: np.ndarray, e1: np.ndarray, e2: np.ndarray
) -> np.ndarray:
    """Hit distance along ``direction`` for each triangle (inf where the ray misses)."""
    pvec = np.cross(direction, e2)
    det = np.einsum("ij,ij->i", e1, pvec)
    safe = np.where(np.abs(det) > 1e-14, det, np.inf)
    inv = 1.0 / safe
    tvec = origin - v0
    u = np.einsum("ij,ij->i", tvec, pvec) * inv
    qvec = np.cross(tvec, e1)
    v = (qvec @ direction) * inv
    t = np.einsum("ij,ij->i", e2, qvec) * inv
    hit = (u >= 0.0) & (v >= 0.0) & (u + v <= 1.0) & (t > 0.0)
    return np.where(hit, t, np.inf)


class PickScene:
    """Everything that can be picked, in world coordinates."""

    def __init__(self) -> None:
        self._tri = np.zeros((0, 3, 3))
        self._tri_face = np.zeros(0, dtype=int)
        self._face_body = np.zeros(0, dtype=int)  # body index of every face (only filled for multibody parts)
        self._face_surface = np.zeros(0, dtype=int)  # surface body index of every face (-1: a solid's face)
        self._edge_lines = _Lines()
        self._edge_polylines: list[np.ndarray] = []
        self._vertices = np.zeros((0, 3))
        self._wires: dict[str, list[np.ndarray]] = {}
        self._wire_lines = _Lines()
        self._planes: dict[Pick, np.ndarray] = {}
        self._plane_borders = _Lines()
        self._axes: dict[Pick, np.ndarray] = {}
        self._axis_lines = _Lines()
        self._origin: np.ndarray | None = None
        #: Returns the ``(point, normal)`` of every active section plane (the side the normal points to is cut away);
        #: what a 剖面視角 hides cannot be picked. Set by the picker that owns this scene.
        self.cut_provider = None

    def _cut_planes(self) -> list:
        return list(self.cut_provider()) if self.cut_provider is not None else []

    # -- content -----------------------------------------------------------------------

    def set_model(self, shape) -> None:  # type: ignore[no-untyped-def]
        """Load the faces, edges and vertices of ``shape`` (None clears)."""
        tris: list[np.ndarray] = []
        owners: list[np.ndarray] = []
        edge_items: list[tuple[Pick, list[np.ndarray]]] = []
        self._edge_polylines = []
        self._vertices = np.zeros((0, 3))
        if shape is not None:
            for mesh in tessellate_faces(shape, MESH_TOLERANCE, MESH_ANGULAR_TOLERANCE):
                if len(mesh.triangles):
                    tris.append(mesh.vertices[mesh.triangles])
                    owners.append(np.full(len(mesh.triangles), mesh.index, dtype=int))
            for polyline in discretize_edges(shape, MESH_TOLERANCE):
                self._edge_polylines.append(polyline.points)
                edge_items.append((Pick("edge", polyline.index), [polyline.points]))
            vertices = shape.Vertices()
            if vertices:
                self._vertices = np.array([[v.X, v.Y, v.Z] for v in vertices], dtype=float)
        owners_of_faces = face_body_indices(shape) if shape is not None and len(shape.Solids()) > 1 else []
        self._face_body = np.array(owners_of_faces, dtype=int)
        self._face_surface = np.array(surface_face_owners(shape) if has_surface_bodies(shape) else [], dtype=int)
        self._tri = np.concatenate(tris) if tris else np.zeros((0, 3, 3))
        self._tri_face = np.concatenate(owners) if owners else np.zeros(0, dtype=int)
        self._edge_lines = _Lines.build(edge_items)

    def set_wires(self, wires: dict[str, list[np.ndarray]]) -> None:
        self._wires = {key: [np.asarray(p, dtype=float) for p in polys] for key, polys in wires.items()}
        self._wire_lines = _Lines.build([(Pick("sketch", key=k), p) for k, p in self._wires.items()])

    def set_planes(self, planes: dict[Pick, list]) -> None:
        self._planes = {pick: np.asarray(c, dtype=float) for pick, c in planes.items()}
        items = [(pick, [np.vstack([c, c[:1]])]) for pick, c in self._planes.items()]
        self._plane_borders = _Lines.build(items)

    def set_axes(self, axes: dict[Pick, tuple]) -> None:
        self._axes = {pick: np.asarray(seg, dtype=float) for pick, seg in axes.items()}
        self._axis_lines = _Lines.build([(pick, [seg]) for pick, seg in self._axes.items()])

    def set_origin(self, point: tuple[float, float, float] | None) -> None:
        self._origin = None if point is None else np.asarray(point, dtype=float)

    @property
    def face_count(self) -> int:
        return int(self._tri_face.max()) + 1 if len(self._tri_face) else 0

    # -- picking -----------------------------------------------------------------------

    def _ray_hits(self, origin: np.ndarray, direction: np.ndarray) -> np.ndarray:
        """Hit distance of the ray with every triangle; inf for a miss and for a hit the section view has cut away."""
        v0 = self._tri[:, 0]
        t = _ray_triangles(origin, direction, v0, self._tri[:, 1] - v0, self._tri[:, 2] - v0)
        planes = self._cut_planes()
        if planes:
            hit = np.isfinite(t)
            points = origin[None, :] + direction[None, :] * np.where(hit, t, 0.0)[:, None]
            t = np.where(hit & cut_away(points, planes), np.inf, t)
        return t

    def _face_hit(self, view: View, origin: np.ndarray, direction: np.ndarray) -> tuple[int, float] | None:
        """(face index, view depth) of the nearest face under the ray."""
        if not len(self._tri):
            return None
        t = self._ray_hits(origin, direction)
        i = int(np.argmin(t))
        if not np.isfinite(t[i]):
            return None
        point = origin + direction * t[i]
        return int(self._tri_face[i]), float((point - view.position) @ view.direction)

    def face_point(self, view: View, x: float, y: float) -> tuple[int, tuple[float, float, float]] | None:
        """(face index, world point) of the nearest face under display pixel (x, y)."""
        if not len(self._tri):
            return None
        origin, direction = view.ray(x, y)
        t = self._ray_hits(origin, direction)
        i = int(np.argmin(t))
        if not np.isfinite(t[i]):
            return None
        point = origin + direction * t[i]
        return int(self._tri_face[i]), (float(point[0]), float(point[1]), float(point[2]))

    def pick_plane_or_face(self, view: View, x: float, y: float) -> Pick | None:
        """The model face under display pixel (x, y), else the datum plane (anywhere inside it), nearest first.

        Used while a sketch plane is being chosen: only surfaces count, never edges or vertices. A face wins
        over the planes drawn in front of it (the big standard planes would otherwise cover the whole block).
        """
        origin, direction = view.ray(x, y)
        face = self._face_hit(view, origin, direction)
        if face is not None:
            return Pick("face", face[0])
        best: tuple[float, Pick] | None = None
        for pick, corners in self._planes.items():
            if len(corners) < 4:
                continue
            v0 = np.array([corners[0], corners[0]])
            e1 = np.array([corners[1] - corners[0], corners[2] - corners[0]])
            e2 = np.array([corners[2] - corners[0], corners[3] - corners[0]])
            t = float(np.min(_ray_triangles(origin, direction, v0, e1, e2)))
            if np.isfinite(t) and (best is None or t < best[0]):
                best = (t, pick)
        return best[1] if best is not None else None

    def pick(self, view: View, x: float, y: float) -> Pick | None:
        """The item under display pixel (x, y); ``None`` over empty space."""
        cursor = np.array([x, y], dtype=float)
        origin, direction = view.ray(x, y)
        face = self._face_hit(view, origin, direction)

        def hidden(depth: float, tol_px: float) -> bool:
            if face is None:
                return False
            return face[1] < depth - (4.0 * tol_px * view.pixel_size(face[1]) + 1e-3)

        # 1. vertices
        if len(self._vertices):
            xy, depth = view.project(self._vertices)
            dist = np.linalg.norm(xy - cursor, axis=1)
            dist[depth <= 1e-6] = np.inf
            planes = self._cut_planes()
            if planes:
                dist[cut_away(self._vertices, planes)] = np.inf
            for i in np.argsort(dist):
                if dist[i] > VERTEX_TOL_PX:
                    break
                if not hidden(float(depth[i]), VERTEX_TOL_PX):
                    return Pick("vertex", int(i))
        # 2. edges
        hit = self._edge_lines.nearest(
            view, cursor, EDGE_TOL_PX, lambda depth: hidden(depth, EDGE_TOL_PX), self._cut_planes()
        )
        if hit is not None:
            return hit[0]
        # 3. thin datum items and sketch wires
        thin: list[tuple[float, Pick]] = []
        for lines in (self._axis_lines, self._plane_borders, self._wire_lines):
            found = lines.nearest(view, cursor, THIN_TOL_PX)
            if found is not None:
                thin.append((found[1], found[0]))
        if self._origin is not None:
            xy, depth = view.project(self._origin[None, :])
            if depth[0] > 1e-6 and np.linalg.norm(xy[0] - cursor) <= ORIGIN_TOL_PX:
                thin.append((float(np.linalg.norm(xy[0] - cursor)), Pick("origin")))
        if thin:
            return min(thin, key=lambda item: item[0])[1]
        # 4. faces
        if face is not None:
            return Pick("face", face[0])
        return None

    # -- geometry of picks (for highlighting) --------------------------------------------

    def geometry(self, pick: Pick) -> Geometry:
        """Geometry to draw for ``pick`` (empty when the pick no longer exists)."""
        if pick.kind == "face":
            mask = self._tri_face == pick.index
            return Geometry(triangles=self._tri[mask]) if mask.any() else Geometry()
        if pick.kind == "body":
            wanted = np.flatnonzero(self._face_body == pick.index)
            mask = np.isin(self._tri_face, wanted)
            return Geometry(triangles=self._tri[mask]) if mask.any() else Geometry()
        if pick.kind == "surface":
            wanted = np.flatnonzero(self._face_surface == pick.index)
            mask = np.isin(self._tri_face, wanted)
            return Geometry(triangles=self._tri[mask]) if mask.any() else Geometry()
        if pick.kind == "edge":
            if 0 <= pick.index < len(self._edge_polylines):
                return Geometry(lines=[self._edge_polylines[pick.index]])
            return Geometry()
        if pick.kind == "vertex":
            if 0 <= pick.index < len(self._vertices):
                return Geometry(points=self._vertices[pick.index][None, :])
            return Geometry()
        if pick.kind == "sketch":
            return Geometry(lines=list(self._wires.get(pick.key, [])))
        if pick.kind == "origin":
            return Geometry(points=self._origin[None, :]) if self._origin is not None else Geometry()
        if pick.kind in ("datum_plane", "ref_plane"):
            corners = self._planes.get(pick)
            if corners is None:
                return Geometry()
            triangles = np.array([[corners[0], corners[1], corners[2]], [corners[0], corners[2], corners[3]]])
            return Geometry(triangles=triangles, lines=[np.vstack([corners, corners[:1]])])
        if pick.kind == "ref_axis":
            segment = self._axes.get(pick)
            return Geometry(lines=[segment]) if segment is not None else Geometry()
        return Geometry()

    def has(self, pick: Pick) -> bool:
        """True when ``pick`` still names something present in the scene."""
        geometry = self.geometry(pick)
        return (
            (geometry.triangles is not None and len(geometry.triangles) > 0)
            or bool(geometry.lines)
            or (geometry.points is not None and len(geometry.points) > 0)
        )
