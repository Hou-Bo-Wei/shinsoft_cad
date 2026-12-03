"""剖面視角: clip the model live with up to three planes and cap the cut with a solid colour.

The clipping is done by the GPU (``vtkMapper`` clipping planes, so dragging a plane costs no tessellation);
the caps are the cross-sections of the model with each plane (``vtkCutter`` + ``vtkContourTriangulator``),
coloured like the component they close. Nothing here changes the model. One ``SectionView`` belongs to one
viewport (a part or an assembly window); callers tell it when the model was redrawn or moved with ``refresh``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QEvent, QObject, Qt
from vtkmodules.util import numpy_support

from shincad.gui import vtk_api as vtk
from shincad.gui.face_handle import closest_param_on_line
from shincad.kernel.analysis_section import MAX_SECTION_PLANES, SectionPlane, offset_range

Vec3 = tuple[float, float, float]

CAP_OUTLINE_COLOR = (0.12, 0.12, 0.14)
HANDLE_COLOR = (0.15, 0.55, 0.95)
HANDLE_HOT_COLOR = (1.0, 0.45, 0.0)
GRAB_PIXELS = 14.0
#: Minimum seconds between two cap rebuilds while a plane is dragged.
CAP_INTERVAL = 0.04


class SectionView(QObject):
    """The section planes of one viewport: clipping of the model actors, caps and the drag handle."""

    def __init__(self, viewport) -> None:  # type: ignore[no-untyped-def]
        super().__init__(viewport)
        self.viewport = viewport
        self.scene = viewport.scene
        self.planes: list[SectionPlane] = []
        self.caps_enabled = True
        #: Called with (plane index, new offset) when the handle is dragged.
        self.on_handle_offset: Callable[[int, float], None] | None = None
        self._vtk_planes: list[vtk.vtkPlane] = []
        self._cap_actors: list = []
        self._cap_owner: list[tuple[int, int]] = []  # parallel to _cap_actors: (plane index, id(source actor))
        self._cap_signature: tuple | None = None
        self._clip_dirty = False
        self.handle = SectionHandle(self)

    # -- state ---------------------------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return bool(self.planes)

    def snapshot(self) -> tuple[list[SectionPlane], bool]:
        return list(self.planes), self.caps_enabled

    def restore(self, state: tuple[list[SectionPlane], bool]) -> None:
        planes, caps = state
        self.set_planes(planes, caps=caps)

    def set_planes(self, planes: list[SectionPlane], *, caps: bool | None = None) -> None:
        """Replace all section planes (an empty list switches the section view off)."""
        if len(planes) > MAX_SECTION_PLANES:
            raise ValueError(f"最多只能有 {MAX_SECTION_PLANES} 個剖面")
        if caps is not None:
            self.caps_enabled = bool(caps)
        self.planes = list(planes)
        self._vtk_planes = [vtk.vtkPlane() for _ in self.planes]
        self._sync_vtk_planes()
        self._clip_dirty = True
        self.refresh()

    def clear(self) -> None:
        """Switch the section view off: the whole model is shown again."""
        self.handle.hide()
        self.set_planes([])

    def update_plane(self, index: int, plane: SectionPlane, *, rebuild_caps: bool = True) -> None:
        """Change one plane (offset, rotation, flip, reference) and redraw."""
        self.planes[index] = plane
        self._sync_vtk_planes()
        if rebuild_caps:
            self._build_caps([index])
            self._cap_signature = self._signature()
        self.handle.update()
        self.viewport.render()

    def _sync_vtk_planes(self) -> None:
        for vp, plane in zip(self._vtk_planes, self.planes):
            # VTK keeps the positive side of a clipping plane; a section plane cuts that side away
            vp.SetOrigin(*plane.point())
            vp.SetNormal(*(-c for c in plane.normal()))

    # -- clipping ------------------------------------------------------------------------------------

    def _clip_targets(self) -> list:
        scene = self.scene
        return [*scene.surface_actors, *scene.edge_actors, *scene.overlay_actors]

    def _signature(self) -> tuple:
        actors = []
        for actor in self.scene.surface_actors:
            m = actor.GetMatrix()
            actors.append((id(actor), tuple(m.GetElement(r, c) for r in range(3) for c in range(4))))
        return (tuple(self.planes), self.caps_enabled, tuple(actors))

    def refresh(self) -> None:
        """The model was redrawn or moved: clip the (new) actors and rebuild the caps when the model changed."""
        if not self.planes and not self._clip_dirty:
            return  # no section view and nothing of it left on the actors
        self._clip_dirty = False
        for actor in self._clip_targets():
            mapper = actor.GetMapper()
            mapper.RemoveAllClippingPlanes()
            for plane in self._vtk_planes:
                mapper.AddClippingPlane(plane)
        signature = self._signature()
        if signature == self._cap_signature and self._cap_actors:
            self.handle.update()
            return
        self._clear_caps()
        if self.planes and self.caps_enabled:
            self._build_caps(range(len(self.planes)))
        self._cap_signature = signature
        self.handle.update()

    # -- caps ----------------------------------------------------------------------------------------

    def _clear_caps(self) -> None:
        for actor in self._cap_actors:
            self.scene.renderer.RemoveActor(actor)
        self._cap_actors.clear()
        self._cap_owner.clear()
        self._cap_signature = None

    @staticmethod
    def _world_poly(actor):  # type: ignore[no-untyped-def]
        """The surface actor's polydata in world coordinates (None when it has none)."""
        mapper = actor.GetMapper()
        algorithm = mapper.GetInputAlgorithm()
        if algorithm is None:
            return None
        algorithm.Update()
        poly = algorithm.GetOutputDataObject(0)
        if poly is None or poly.GetNumberOfPoints() == 0 or poly.GetNumberOfPolys() == 0:
            return None
        matrix = actor.GetMatrix()
        m = np.array([[matrix.GetElement(r, c) for c in range(4)] for r in range(4)])
        if np.allclose(m, np.eye(4)):
            return poly
        points = numpy_support.vtk_to_numpy(poly.GetPoints().GetData())
        world = points @ m[:3, :3].T + m[:3, 3]
        out = vtk.vtkPolyData()
        out_points = vtk.vtkPoints()
        out_points.SetData(numpy_support.numpy_to_vtk(np.ascontiguousarray(world), deep=True, array_type=vtk.VTK_DOUBLE))
        out.SetPoints(out_points)
        out.SetPolys(poly.GetPolys())
        return out

    @staticmethod
    def cross_section(poly, origin: Vec3, normal: Vec3, tolerance: float):  # type: ignore[no-untyped-def]
        """(cap polygons, outline lines) of ``poly`` cut by a plane, or None when the plane misses it."""
        plane = vtk.vtkPlane()
        plane.SetOrigin(*origin)
        plane.SetNormal(*normal)
        cutter = vtk.vtkCutter()
        cutter.SetCutFunction(plane)
        cutter.SetInputData(poly)
        cutter.Update()
        if cutter.GetOutput().GetNumberOfLines() == 0:
            return None
        clean = vtk.vtkCleanPolyData()
        clean.SetInputConnection(cutter.GetOutputPort())
        clean.ToleranceIsAbsoluteOn()
        clean.SetAbsoluteTolerance(tolerance)
        clean.Update()
        strip = vtk.vtkStripper()
        strip.SetInputConnection(clean.GetOutputPort())
        strip.Update()
        lines_out = strip.GetOutput().GetLines()
        ids = numpy_support.vtk_to_numpy(lines_out.GetConnectivityArray())
        offsets = numpy_support.vtk_to_numpy(lines_out.GetOffsetsArray())
        if len(offsets) < 2 or any(ids[offsets[k]] != ids[offsets[k + 1] - 1] for k in range(len(offsets) - 1)):
            return None  # an open outline (a surface body 曲面, a broken mesh) has no inside to fill
        triangulate = vtk.vtkContourTriangulator()
        triangulate.SetInputConnection(strip.GetOutputPort())
        triangulate.Update()
        caps = vtk.vtkPolyData()
        caps.DeepCopy(triangulate.GetOutput())
        lines = vtk.vtkPolyData()
        lines.DeepCopy(strip.GetOutput())
        if caps.GetNumberOfPolys() == 0:
            return None
        return caps, lines

    def _build_caps(self, indices) -> None:  # type: ignore[no-untyped-def]
        wanted = set(indices)
        keep_actors, keep_owner = [], []
        for actor, owner in zip(self._cap_actors, self._cap_owner):
            if owner[0] in wanted:
                self.scene.renderer.RemoveActor(actor)
            else:
                keep_actors.append(actor)
                keep_owner.append(owner)
        self._cap_actors, self._cap_owner = keep_actors, keep_owner
        if not self.caps_enabled or not self.planes:
            return
        bounds = self.scene.model_bounds()
        diagonal = 1.0 if bounds is None else math.dist(bounds[0::2], bounds[1::2]) or 1.0
        for source in self.scene.surface_actors:
            poly = self._world_poly(source)
            if poly is None:
                continue
            color = source.GetProperty().GetColor()
            for index in wanted:
                plane = self.planes[index]
                section = self.cross_section(poly, plane.point(), plane.normal(), diagonal * 1e-6)
                if section is None:
                    continue
                self._add_cap(index, source, section, color)

    def _add_cap(self, index: int, source, section, color) -> None:  # type: ignore[no-untyped-def]
        caps, lines = section
        others = [vp for j, vp in enumerate(self._vtk_planes) if j != index]
        for poly, is_outline in ((caps, False), (lines, True)):
            mapper = vtk.vtkPolyDataMapper()
            mapper.SetInputData(poly)
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            for other in others:
                mapper.AddClippingPlane(other)
            actor = vtk.vtkActor()
            actor.SetMapper(mapper)
            props = actor.GetProperty()
            if is_outline:
                props.SetColor(*CAP_OUTLINE_COLOR)
                props.SetLineWidth(1.6)
                props.SetLighting(False)
            else:
                props.SetColor(*color)
                # a flat tone: the cap polygons carry no normals, so lit shading smears across the cut face
                props.SetAmbient(0.85)
                props.SetDiffuse(0.0)
                props.SetSpecular(0.0)
            actor.SetPickable(False)
            actor.SetUseBounds(0)
            self.scene.renderer.AddActor(actor)
            self._cap_actors.append(actor)
            self._cap_owner.append((index, id(source)))

    def export_actors(self) -> list:
        """The cap actors (what 另存影像 adds to the model: the clipped model alone would look hollow)."""
        return list(self._cap_actors)

    @property
    def cap_actor_count(self) -> int:
        """Number of drawn cap polygon sets (outlines not counted)."""
        return len(self._cap_actors) // 2

    def cap_colors(self) -> list[tuple[float, float, float]]:
        """Colour of every cap polygon set (the outline actors are skipped)."""
        return [tuple(a.GetProperty().GetColor()) for a in self._cap_actors[::2]]  # type: ignore[misc]

    def cap_areas(self, index: int | None = None) -> list[float]:
        """Area of every cap polygon set (of one plane when ``index`` is given)."""
        from vtkmodules.vtkFiltersCore import vtkTriangleFilter

        areas = []
        for actor, owner in zip(self._cap_actors[::2], self._cap_owner[::2]):
            if index is not None and owner[0] != index:
                continue
            poly = actor.GetMapper().GetInput()
            tri = vtkTriangleFilter()
            tri.SetInputData(poly)
            tri.Update()
            out = tri.GetOutput()
            pts = numpy_support.vtk_to_numpy(out.GetPoints().GetData())
            cells = numpy_support.vtk_to_numpy(out.GetPolys().GetConnectivityArray()).reshape(-1, 3)
            a, b, c = pts[cells[:, 0]], pts[cells[:, 1]], pts[cells[:, 2]]
            areas.append(float(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum()))
        return areas

    # -- queries -------------------------------------------------------------------------------------

    def model_bounds(self):  # type: ignore[no-untyped-def]
        return self.scene.model_bounds()

    def offset_limits(self, index: int) -> tuple[float, float]:
        """Offsets over which plane ``index`` crosses the model (a sensible slider range)."""
        bounds = self.scene.model_bounds()
        if bounds is None:
            return (-100.0, 100.0)
        low, high = offset_range(bounds, self.planes[index])
        pad = 0.05 * (high - low or 1.0)
        return (low - pad, high + pad)


class SectionHandle(QObject):
    """The plane outline and the arrow that is dragged along the plane's normal to move it."""

    def __init__(self, view: SectionView) -> None:
        super().__init__(view)
        self.view = view
        self.index: int | None = None
        self._actors: list = []
        self.dragging = False
        self._axis: tuple[Vec3, Vec3, float] | None = None
        self._grab = 0.0
        self._start_offset = 0.0
        self._last_cap = 0.0
        self._installed = False

    # -- show / hide -----------------------------------------------------------------------------

    @property
    def visible(self) -> bool:
        return bool(self._actors)

    def show_for(self, index: int | None) -> None:
        """Draw the handle of plane ``index`` (None hides it)."""
        self.index = index
        self.update()
        widget = self.view.viewport.input_widget
        if index is not None and not self._installed:
            widget.installEventFilter(self)
            self._installed = True
        elif index is None and self._installed:
            widget.removeEventFilter(self)
            self._installed = False

    def hide(self) -> None:
        self.show_for(None)

    def _remove(self) -> None:
        for actor in self._actors:
            self.view.scene.renderer.RemoveActor(actor)
        self._actors.clear()

    def geometry(self) -> tuple[Vec3, Vec3, float] | None:
        """(centre of the plane's rectangle, unit normal, arrow length) for the current plane."""
        view = self.view
        if self.index is None or self.index >= len(view.planes):
            return None
        bounds = view.scene.model_bounds()
        if bounds is None:
            return None
        plane = view.planes[self.index]
        n = np.asarray(plane.normal())
        center = np.array([(bounds[0] + bounds[1]) / 2, (bounds[2] + bounds[3]) / 2, (bounds[4] + bounds[5]) / 2])
        on_plane = center - n * plane.signed_distance(tuple(center))  # type: ignore[arg-type]
        diagonal = math.dist(bounds[0::2], bounds[1::2]) or 1.0
        return tuple(on_plane), tuple(n), diagonal * 0.3  # type: ignore[return-value]

    def update(self) -> None:
        self._remove()
        info = self.geometry()
        if info is None:
            self.view.viewport.render()
            return
        center, n, length = info
        bounds = self.view.scene.model_bounds()
        diagonal = math.dist(bounds[0::2], bounds[1::2]) or 1.0  # type: ignore[index]
        nv = np.asarray(n)
        helper = np.array([1.0, 0.0, 0.0]) if abs(nv[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        u = np.cross(nv, helper)
        u /= np.linalg.norm(u)
        v = np.cross(nv, u)
        half = diagonal * 0.55
        color = HANDLE_HOT_COLOR if self.dragging else HANDLE_COLOR
        c = np.asarray(center)
        corners = [c + half * (su * u + sv * v) for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        # the translucent plane
        points = vtk.vtkPoints()
        for p in corners:
            points.InsertNextPoint(*p)
        polys = vtk.vtkCellArray()
        polys.InsertNextCell(4)
        for k in range(4):
            polys.InsertCellPoint(k)
        lines = vtk.vtkCellArray()
        lines.InsertNextCell(5)
        for k in (0, 1, 2, 3, 0):
            lines.InsertCellPoint(k)
        quad = vtk.vtkPolyData()
        quad.SetPoints(points)
        quad.SetPolys(polys)
        quad.SetLines(lines)
        self._add(quad, color, opacity=0.18, lines=False)
        outline = vtk.vtkPolyData()
        outline.SetPoints(points)
        outline.SetLines(lines)
        self._add(outline, color, opacity=1.0, lines=True)
        # the arrow along the normal
        tip = c + nv * length
        neck = tip - nv * length * 0.28
        arrow_points = vtk.vtkPoints()
        arrow_points.InsertNextPoint(*c)
        arrow_points.InsertNextPoint(*neck)
        arrow_points.InsertNextPoint(*tip)
        ring = 12
        for k in range(ring):
            a = 2.0 * math.pi * k / ring
            arrow_points.InsertNextPoint(*(neck + length * 0.09 * (math.cos(a) * u + math.sin(a) * v)))
        arrow_lines = vtk.vtkCellArray()
        arrow_lines.InsertNextCell(2)
        arrow_lines.InsertCellPoint(0)
        arrow_lines.InsertCellPoint(1)
        arrow_polys = vtk.vtkCellArray()
        for k in range(ring):
            arrow_polys.InsertNextCell(3)
            arrow_polys.InsertCellPoint(2)
            arrow_polys.InsertCellPoint(3 + k)
            arrow_polys.InsertCellPoint(3 + (k + 1) % ring)
        arrow = vtk.vtkPolyData()
        arrow.SetPoints(arrow_points)
        arrow.SetLines(arrow_lines)
        arrow.SetPolys(arrow_polys)
        self._add(arrow, color, opacity=1.0, lines=True, width=4.0)
        self.view.viewport.render()

    def _add(self, poly, color, *, opacity: float, lines: bool, width: float = 1.5) -> None:  # type: ignore[no-untyped-def]
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*color)
        props.SetOpacity(opacity)
        props.SetLighting(False)
        props.SetLineWidth(width)
        actor.SetPickable(False)
        actor.SetUseBounds(0)
        self.view.scene.renderer.AddActor(actor)
        self._actors.append(actor)

    # -- projection (device pixels, y up, like VTK) ----------------------------------------------

    def _display(self, point: Vec3) -> tuple[float, float]:
        renderer = self.view.scene.renderer
        renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        return x, y

    def _ray(self, x: float, y: float) -> tuple[Vec3, Vec3]:
        renderer = self.view.scene.renderer
        points = []
        for z in (0.0, 1.0):
            renderer.SetDisplayPoint(x, y, z)
            renderer.DisplayToWorld()
            w = renderer.GetWorldPoint()
            points.append((w[0] / w[3], w[1] / w[3], w[2] / w[3]))
        return points[0], points[1]

    def arrow_ends(self) -> tuple[Vec3, Vec3] | None:
        info = self.geometry()
        if info is None:
            return None
        center, n, length = info
        return center, tuple(center[i] + n[i] * length for i in range(3))  # type: ignore[return-value]

    def distance_to_arrow(self, x: float, y: float) -> float:
        ends = self.arrow_ends()
        if ends is None:
            return math.inf
        ax, ay = self._display(ends[0])
        bx, by = self._display(ends[1])
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        t = 0.0 if length_sq < 1e-9 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length_sq))
        return math.hypot(x - (ax + t * dx), y - (ay + t * dy))

    def _param_at(self, x: float, y: float) -> float | None:
        """Position along the normal axis that the mouse points at; the axis is fixed while a drag runs."""
        axis = self._axis if self.dragging and self._axis is not None else self.geometry()
        if axis is None:
            return None
        center, n = axis[0], axis[1]
        ray_a, ray_b = self._ray(x, y)
        return closest_param_on_line(center, n, ray_a, ray_b)

    # -- dragging ----------------------------------------------------------------------------------

    def begin_drag(self, x: float, y: float) -> bool:
        if self.index is None or not self.visible or self.distance_to_arrow(x, y) > GRAB_PIXELS:
            return False
        axis = self.geometry()
        if axis is None:
            return False
        self._axis = axis  # the plane moves under the mouse; the measuring line must not
        self.dragging = True
        t = self._param_at(x, y)
        if t is None:
            self.dragging = False
            self._axis = None
            return False
        self._grab = t
        self._start_offset = self.view.planes[self.index].offset
        self.update()
        return True

    def drag_to(self, x: float, y: float, *, final: bool = False) -> None:
        if not self.dragging or self.index is None:
            return
        t = self._param_at(x, y)
        if t is None:
            return
        plane = self.view.planes[self.index]
        scale = float(np.dot(plane.base_normal(), plane.normal()))
        if abs(scale) < 0.05:
            return
        offset = self._start_offset + (t - self._grab) / scale
        now = time.monotonic()
        rebuild = final or now - self._last_cap >= CAP_INTERVAL
        if rebuild:
            self._last_cap = now
        self.set_offset(offset, rebuild_caps=rebuild)

    def set_offset(self, offset: float, *, rebuild_caps: bool = True) -> None:
        if self.index is None:
            return
        plane = self.view.planes[self.index]
        new = SectionPlane(
            plane.origin, plane.x_dir, plane.y_dir, float(offset), plane.rotation_x, plane.rotation_y, plane.flip, plane.name
        )
        self.view.update_plane(self.index, new, rebuild_caps=rebuild_caps)
        if self.view.on_handle_offset is not None:
            self.view.on_handle_offset(self.index, float(offset))

    def end_drag(self) -> None:
        if not self.dragging:
            return
        self.dragging = False
        self._axis = None
        if self.index is not None:
            self.view._build_caps([self.index])
        self.update()

    # -- Qt events (the VTK widget; the viewport's own box zoom has priority) ------------------------

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        viewport = self.view.viewport
        if obj is not viewport.input_widget or not self.visible or viewport.box_zoom_active:
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            x, y = viewport._device_point(event)
            return self.begin_drag(x, y)
        if kind == QEvent.Type.MouseMove:
            x, y = viewport._device_point(event)
            if self.dragging:
                self.drag_to(x, y)
                return True
            widget = viewport.input_widget
            if self.distance_to_arrow(x, y) <= GRAB_PIXELS:
                widget.setCursor(Qt.CursorShape.SizeAllCursor)
            elif widget.cursor().shape() == Qt.CursorShape.SizeAllCursor:
                widget.unsetCursor()
            return False
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton and self.dragging:
            x, y = viewport._device_point(event)
            self.drag_to(x, y, final=True)
            self.end_drag()
            return True
        return False
