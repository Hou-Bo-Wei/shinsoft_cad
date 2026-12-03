"""Draws the components of an assembly: one pair of actors per component, moved by a 4x4 matrix."""

from __future__ import annotations

import logging
from collections.abc import Callable

import cadquery
import numpy as np
from shincad.assembly.explode import exploded_poses
from shincad.gui import vtk_api as vtk

from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

#: Colours handed out to the components in order (soft, distinguishable greys and blues).
PALETTE = (
    (0.62, 0.74, 0.88),
    (0.90, 0.78, 0.55),
    (0.62, 0.84, 0.66),
    (0.86, 0.66,  0.70),
    (0.74, 0.70, 0.88),
    (0.70, 0.82, 0.84),
)
OVERLAP_COLOR = (0.90, 0.15, 0.15)
EXPLODE_LINE_COLOR = (0.30, 0.30, 0.35)


def to_vtk_matrix(pose: np.ndarray) -> vtk.vtkMatrix4x4:
    matrix = vtk.vtkMatrix4x4()
    for row in range(4):
        for col in range(4):
            matrix.SetElement(row, col, float(pose[row, col]))
    return matrix


class AssemblyDisplay:
    """Keeps the viewport in step with the assembly: shapes only change when the part changes,
    poses are cheap (a matrix per actor), so dragging and animating never re-tessellate."""

    def __init__(self, viewport: ViewportWidget) -> None:
        self.viewport = viewport
        self.scene = viewport.scene
        self._items: dict[str, tuple[object, vtk.vtkActor, vtk.vtkActor]] = {}
        self._colors: dict[str, tuple[float, float, float]] = {}
        self._poses: dict[str, np.ndarray] = {}
        self._overlaps: list[tuple[vtk.vtkActor, vtk.vtkActor]] = []
        #: Wave AQ: components tinted to point something out (MateXpert), and line / point marks (clearance, holes).
        self._highlighted: set[str] = set()
        self._marks: list[vtk.vtkActor] = []
        self.placed_shapes: dict[str, cadquery.Shape] = {}
        #: Exploded view: per-component translation (mm) and how far along it the parts are shown (0..1).
        self.explode_offsets: dict[str, np.ndarray] = {}
        self.explode_scale = 0.0
        self.explode_lines = False
        self._line_actor: vtk.vtkActor | None = None
        #: Called with the poses actually drawn (explosion included) after every ``set_poses``.
        self.pose_listeners: list[Callable[[dict[str, np.ndarray]], None]] = []

    # -- content -----------------------------------------------------------------------------

    def sync(
        self, shapes: dict[str, cadquery.Shape | None], poses: dict[str, np.ndarray],
        meshes: "dict[str, tuple[np.ndarray, np.ndarray] | None] | None" = None,
    ) -> bool:
        """Show exactly the components in ``shapes`` (``None`` = nothing to draw) at ``poses``.

        ``meshes`` (輕量化) are cached triangles drawn for the components that have no shape loaded; a component with
        a shape is drawn from the shape. Returns True when the set of drawn components or one of their shapes changed.
        """
        changed = False
        wanted: dict[str, object] = {cid: m for cid, m in (meshes or {}).items() if m is not None}
        wanted.update({cid: shape for cid, shape in shapes.items() if shape is not None})
        for cid in list(self._items):
            token = wanted.get(cid)
            if token is None or self._items[cid][0] is not token:
                _, surface, edges = self._items.pop(cid)
                self.scene.remove_shape_actors(surface, edges)
                changed = True
        for cid, token in wanted.items():
            if cid in self._items:
                continue
            try:
                if isinstance(token, tuple):
                    surface, edges = self._show_mesh(token, self._color_of(cid))
                else:
                    surface, edges = self.scene.show_shape(token, color=self._color_of(cid))
            except Exception:  # noqa: BLE001  (one bad part must not blank the whole assembly)
                _logger.exception("could not display component %s", cid)
                continue
            self._items[cid] = (token, surface, edges)
            changed = True
        self.set_poses(poses, render=False)
        self.scene.update_datum_size()
        return changed

    def _show_mesh(self, mesh: "tuple[np.ndarray, np.ndarray]", color: tuple[float, float, float]):  # type: ignore[no-untyped-def]
        """A component drawn from cached triangles (輕量化): the same surface and outline actors as a shape."""
        from shincad.gui.scene import to_polydata

        vertices, triangles = mesh
        actor, normals = self.scene._add_surface(to_polydata(np.asarray(vertices, dtype=float), np.asarray(triangles, dtype=np.int64)), color, 0.4, 40)
        edge_actor = self.scene._add_edges(normals, 1.2)
        self.scene._apply_appearance()
        self.scene.update_datum_size()
        return actor, edge_actor

    def is_mesh(self, cid: str) -> bool:
        """True when ``cid`` is drawn from cached triangles (not loaded in full)."""
        item = self._items.get(cid)
        return item is not None and isinstance(item[0], tuple)

    def set_looks(self, looks: dict[str, dict]) -> None:
        """顯示狀態: per component ``{"hidden": bool, "color": "#RRGGBB" | None, "opacity": float | None}``."""
        for cid, (_, surface, edges) in self._items.items():
            look = looks.get(cid, {})
            color = look.get("color")
            if color:
                self.scene.set_shape_color(surface, tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5)))  # type: ignore[arg-type]
            else:
                self.scene.set_shape_color(surface, self._color_of(cid))
            opacity = look.get("opacity")
            self.scene._extra_looks[id(surface)] = (1.0 if opacity is None else float(opacity), None, None)
        self.scene._apply_appearance()
        for cid, (_, surface, edges) in self._items.items():
            hidden = bool(looks.get(cid, {}).get("hidden"))
            surface.SetVisibility(not hidden)
            edges.SetVisibility(not hidden)
        self._looks = {cid: dict(look) for cid, look in looks.items()}
        self._apply_fade()

    # -- fading the components that are not the point (干涉檢查) ----------------------------------------

    def fade_except(self, keep: "set[str] | list[str]", opacity: float = 0.2) -> None:
        """Draw every component except those in ``keep`` translucent (``clear_fade`` undoes it)."""
        self._faded = (set(keep), float(opacity))
        self._apply_fade()
        self.viewport.render()

    def clear_fade(self) -> None:
        if getattr(self, "_faded", None) is None:
            return
        self._faded = None
        for cid, (_, surface, edges) in self._items.items():
            opacity = getattr(self, "_looks", {}).get(cid, {}).get("opacity")
            self.scene._extra_looks[id(surface)] = (1.0 if opacity is None else float(opacity), None, None)
        self.scene._apply_appearance()
        self.viewport.render()

    @property
    def faded(self) -> bool:
        return getattr(self, "_faded", None) is not None

    def _apply_fade(self) -> None:
        faded = getattr(self, "_faded", None)
        if faded is None:
            return
        keep, opacity = faded
        for cid, (_, surface, edges) in self._items.items():
            if cid in keep:
                continue
            base = getattr(self, "_looks", {}).get(cid, {}).get("opacity")
            self.scene._extra_looks[id(surface)] = (opacity * (1.0 if base is None else float(base)), None, None)
        self.scene._apply_appearance()
        for cid, (_, surface, edges) in self._items.items():
            if cid not in keep:
                edges.GetProperty().SetOpacity(opacity)

    def hidden_ids(self) -> set[str]:
        return {cid for cid, look in getattr(self, "_looks", {}).items() if look.get("hidden")}

    def _color_of(self, cid: str) -> tuple[float, float, float]:
        if cid not in self._colors:
            self._colors[cid] = PALETTE[len(self._colors) % len(PALETTE)]
        return self._colors[cid]

    def set_poses(self, poses: dict[str, np.ndarray], *, render: bool = True) -> None:
        """Move the drawn components (no re-tessellation). ``poses`` are the solved ones; the explosion is added here."""
        self._poses = {cid: np.array(p) for cid, p in poses.items()}
        shown = self.shown_poses()
        for cid, (_, surface, edges) in self._items.items():
            pose = shown.get(cid)
            if pose is None:
                continue
            matrix = to_vtk_matrix(pose)
            surface.SetUserMatrix(matrix)
            edges.SetUserMatrix(matrix)
        self._update_explode_lines()
        for listener in self.pose_listeners:
            listener(shown)
        if render:
            self.viewport.render()

    def poses(self) -> dict[str, np.ndarray]:
        """The solved poses (what the document stores)."""
        return {cid: p.copy() for cid, p in self._poses.items()}

    def shown_poses(self) -> dict[str, np.ndarray]:
        """The poses as drawn: the solved ones moved by the explosion."""
        if not self.explode_offsets or self.explode_scale == 0.0:
            return {cid: p.copy() for cid, p in self._poses.items()}
        return exploded_poses(self._poses, self.explode_offsets, self.explode_scale)

    def set_explode(self, offsets: dict[str, np.ndarray], scale: float, *, render: bool = True) -> None:
        """Show the assembly exploded by ``scale`` (0 = together, 1 = fully) times ``offsets``."""
        self.explode_offsets = {cid: np.array(v, dtype=float) for cid, v in offsets.items()}
        self.explode_scale = float(scale)
        self.set_poses(self._poses, render=render)

    def set_explode_lines(self, visible: bool) -> None:
        """爆炸直線: dashed lines from where each exploded component really is to where it is drawn."""
        self.explode_lines = bool(visible)
        self._update_explode_lines()
        self.viewport.render()

    def _center_of(self, cid: str) -> np.ndarray:
        shape = self._items[cid][0]
        if isinstance(shape, tuple):  # cached triangles
            vertices = np.asarray(shape[0], dtype=float)
            return (vertices.min(axis=0) + vertices.max(axis=0)) / 2.0
        box = shape.BoundingBox()  # type: ignore[attr-defined]
        return np.array([box.center.x, box.center.y, box.center.z])

    def _update_explode_lines(self) -> None:
        renderer = self.scene.renderer
        if self._line_actor is not None:
            renderer.RemoveActor(self._line_actor)
            self._line_actor = None
        if not self.explode_lines or self.explode_scale == 0.0:
            return
        points, cells = vtk.vtkPoints(), vtk.vtkCellArray()
        for cid, offset in self.explode_offsets.items():
            pose = self._poses.get(cid)
            if pose is None or cid not in self._items or float(np.linalg.norm(offset)) < 1e-9:
                continue
            start = pose[:3, :3] @ self._center_of(cid) + pose[:3, 3]
            end = start + self.explode_scale * offset
            # dashes are built by hand: the stipple pattern property is not reliable in VTK 9
            for i in range(12):
                a, b = start + (end - start) * (i / 12), start + (end - start) * ((i + 0.55) / 12)
                first = points.GetNumberOfPoints()
                points.InsertNextPoint(*[float(c) for c in a])
                points.InsertNextPoint(*[float(c) for c in b])
                cells.InsertNextCell(2)
                cells.InsertCellPoint(first)
                cells.InsertCellPoint(first + 1)
        if points.GetNumberOfPoints() == 0:
            return
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(cells)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*EXPLODE_LINE_COLOR)
        props.SetLighting(False)
        props.SetLineWidth(1.5)
        actor.SetUseBounds(0)
        actor.SetPickable(False)
        renderer.AddActor(actor)
        self._line_actor = actor

    def drawn(self) -> list[str]:
        return list(self._items)

    def clear(self) -> None:
        for _, surface, edges in self._items.values():
            self.scene.remove_shape_actors(surface, edges)
        self._items.clear()
        self.clear_overlaps()
        self.clear_marks()
        self._highlighted.clear()

    # -- interference marks ----------------------------------------------------------------------

    def show_overlaps(self, shapes: list[cadquery.Shape]) -> None:
        """Mark the shared regions of interfering components in red."""
        self.clear_overlaps()
        for shape in shapes:
            try:
                self._overlaps.append(self.scene.show_shape(shape, color=OVERLAP_COLOR, specular=0.0))
            except Exception:  # noqa: BLE001
                _logger.exception("could not display an interference")
        self.viewport.render()

    def clear_overlaps(self) -> None:
        for surface, edges in self._overlaps:
            self.scene.remove_shape_actors(surface, edges)
        self._overlaps.clear()

    @property
    def overlap_count(self) -> int:
        return len(self._overlaps)

    # -- pointing things out (結合診斷, 間隙驗證, 孔對正) ------------------------------------------------

    def highlight(self, ids: "list[str] | set[str]", color: tuple[float, float, float] = OVERLAP_COLOR) -> int:
        """Tint the drawn components among ``ids``; returns how many were tinted."""
        self.clear_highlight(render=False)
        for cid in ids:
            item = self._items.get(cid)
            if item is not None:
                self.scene.set_shape_color(item[1], color)
                self._highlighted.add(cid)
        self.viewport.render()
        return len(self._highlighted)

    def clear_highlight(self, *, render: bool = True) -> None:
        for cid in self._highlighted:
            item = self._items.get(cid)
            if item is None:
                continue
            look = getattr(self, "_looks", {}).get(cid, {})
            color = look.get("color")
            self.scene.set_shape_color(
                item[1], tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5)) if color else self._color_of(cid)  # type: ignore[arg-type]
            )
        self._highlighted.clear()
        if render:
            self.viewport.render()

    @property
    def highlighted(self) -> set[str]:
        return set(self._highlighted)

    def show_marks(
        self, segments: "list[tuple[tuple[float, float, float], tuple[float, float, float]]]",
        color: tuple[float, float, float] = OVERLAP_COLOR, width: float = 3.5,
    ) -> None:
        """Draw line segments (world coordinates) with a dot at each end, on top of the model."""
        self.clear_marks()
        points, cells = vtk.vtkPoints(), vtk.vtkCellArray()
        for a, b in segments:
            first = points.GetNumberOfPoints()
            points.InsertNextPoint(*[float(c) for c in a])
            points.InsertNextPoint(*[float(c) for c in b])
            cells.InsertNextCell(2)
            cells.InsertCellPoint(first)
            cells.InsertCellPoint(first + 1)
        if points.GetNumberOfPoints() == 0:
            return
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(cells)
        verts = vtk.vtkCellArray()
        for i in range(points.GetNumberOfPoints()):
            verts.InsertNextCell(1)
            verts.InsertCellPoint(i)
        poly.SetVerts(verts)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-1.0, -66000.0)  # in front of the surfaces they lie on
        mapper.SetRelativeCoincidentTopologyPointOffsetParameter(-66000.0)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*color)
        props.SetLighting(False)
        props.SetLineWidth(width)
        props.SetPointSize(width * 3.0)
        props.SetRenderPointsAsSpheres(True)
        actor.SetUseBounds(0)
        actor.SetPickable(False)
        self.scene.renderer.AddActor(actor)
        self._marks.append(actor)
        self.viewport.render()

    def clear_marks(self) -> None:
        for actor in self._marks:
            self.scene.renderer.RemoveActor(actor)
        self._marks.clear()

    @property
    def mark_count(self) -> int:
        return len(self._marks)
