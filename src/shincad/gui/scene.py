"""VTK scene: rendering of kernel shapes and offscreen PNG export."""

from __future__ import annotations

import math

import numpy as np
from shincad.gui import vtk_api as vtk
from vtkmodules.util import numpy_support

from shincad.core.appearance import Look, LookSet

from shincad.gui.camera import (
    MAX_PARALLEL_SCALE,
    MIN_CAMERA_DISTANCE,
    MIN_PARALLEL_SCALE,
    _camera_frame,
    apply_normal_view,
    apply_standard_view,
    reset_clipping_range,
)
from shincad.gui.datum import DEFAULT_HALF_EXTENT, DatumDisplay
from shincad.gui.reference_display import ReferenceDisplay
from shincad.kernel.mesh import tessellate, tessellate_faces
from shincad.kernel.surfaces import has_surface_bodies, join_bodies, split_surface_bodies

# Target fill of the window half-extent used when framing the model: the
# most extreme projected model point lands at exactly this NDC magnitude.
FRAMING_FILL = 0.80
# In parallel projection the camera distance does not change the framing; it
# is kept at least this multiple of the model's half depth so that no part of
# the model ends up behind the camera.
FRAMING_OUTSIDE_FACTOR = 1.05

#: Surface bodies (曲面) are drawn in this colour, slightly translucent.
SURFACE_COLOR = (0.96, 0.78, 0.28)
SURFACE_OPACITY = 0.8

#: Display styles of the model (顯示樣式): name -> menu text.
DISPLAY_STYLES = {
    "shaded_edges": "帶邊線塗彩",
    "shaded": "塗彩",
    "hidden_removed": "移除隱藏線",
    "hidden_visible": "顯示隱藏線",
    "wireframe": "線架構",
}


def _dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def to_polydata(vertices: np.ndarray, triangles: np.ndarray) -> vtk.vtkPolyData:
    """Build a vtkPolyData from tessellation arrays."""
    points = vtk.vtkPoints()
    points.SetData(numpy_support.numpy_to_vtk(vertices, deep=True, array_type=vtk.VTK_DOUBLE))

    cells = vtk.vtkCellArray()
    n_tri = triangles.shape[0]
    conn = np.empty((n_tri, 4), dtype=np.int64)
    conn[:, 0] = 3
    conn[:, 1:] = triangles
    # Int64 connectivity array is in VTK 9 legacy cell format (n, i0, i1, i2).
    cells.ImportLegacyFormat(numpy_support.numpy_to_vtkIdTypeArray(conn.ravel(), deep=True))

    poly = vtk.vtkPolyData()
    poly.SetPoints(points)
    poly.SetPolys(cells)
    return poly


#: Ambient light fraction of a surface; metals get more (see ``Scene._apply_appearance``).
BASE_AMBIENT = 0.08
METAL_AMBIENT = 0.32


def add_light_kit(renderer) -> vtk.vtkLightKit:  # type: ignore[no-untyped-def]
    """Key, fill, head and back light that follow the camera (``vtkLightKit``): shaded parts get a clear light-to-dark
    gradient and metals have something to reflect, where VTK's single head light gives a flat look and one hot spot."""
    kit = vtk.vtkLightKit()
    kit.SetKeyLightIntensity(0.85)
    kit.SetKeyToFillRatio(2.5)
    kit.SetKeyToHeadRatio(4.0)
    kit.SetKeyToBackRatio(5.0)
    kit.MaintainLuminanceOff()
    kit.AddLightsToRenderer(renderer)
    return kit


class Scene:
    """Holds one vtkRenderer with shaded actors plus feature edges."""

    def __init__(self) -> None:
        self.renderer = vtk.vtkRenderer()
        # With a gradient background, SetBackground is the bottom color and
        # SetBackground2 the top color; dark bottom, light top reads best.
        bottom, top = (0.26, 0.27, 0.30), (0.62, 0.64, 0.68)
        self.renderer.SetBackground(bottom)
        self.renderer.SetBackground2(top)
        self.renderer.GradientBackgroundOn()
        self._install_lights()
        self._actors: list = []
        #: The surface and edge actors among ``_actors`` (the display style treats them differently).
        self._surface_actors: list = []
        self._edge_actors: list = []
        self._base_looks: dict[int, tuple[tuple[float, float, float], float]] = {}
        #: per surface actor: (opacity factor, specular power, specular colour) of an 外觀
        self._extra_looks: dict[int, tuple[float, float, tuple[float, float, float]]] = {}
        self.display_style = "shaded_edges"
        self.datum = DatumDisplay(self.renderer)
        self.reference = ReferenceDisplay(self.renderer)
        self._dimmed = False
        self._dim_opacity = 0.22
        self._preview_actors: list = []
        self._preview_dimmed = False
        #: Wave AG: actors of an 評估 colour display (they stand in for the hidden surfaces and are clipped like them).
        self.overlay_actors: list = []
        self._surfaces_hidden = False

    @property
    def surface_actors(self) -> list:
        """The shaded surface actors of the model shapes (no edges, no overlays)."""
        return list(self._surface_actors)

    @property
    def edge_actors(self) -> list:
        return list(self._edge_actors)

    def set_surfaces_hidden(self, hidden: bool) -> None:
        """Hide the shaded surfaces while an 評估 colour display (``overlay_actors``) is drawn instead."""
        self._surfaces_hidden = bool(hidden)
        self._apply_appearance()

    def model_bounds(self) -> tuple[float, float, float, float, float, float] | None:
        """Bounds of the currently shown model actors (None when empty)."""
        if not self._actors:
            return None
        minimum = [math.inf] * 3
        maximum = [-math.inf] * 3
        for actor in self._actors:
            bounds = actor.GetBounds()
            if bounds is None:
                continue
            for axis in range(3):
                minimum[axis] = min(minimum[axis], bounds[2 * axis])
                maximum[axis] = max(maximum[axis], bounds[2 * axis + 1])
        if any(math.isinf(value) for value in minimum):
            return None
        return (minimum[0], maximum[0], minimum[1], maximum[1], minimum[2], maximum[2])

    def update_datum_size(self) -> None:
        """Size the datum display to the model bounds (default when empty)."""
        bounds = self.model_bounds()
        if bounds is None:
            self.datum.set_size(DEFAULT_HALF_EXTENT)
            # The datum may just have shrunk (e.g. after clear()) while the
            # range computed for the larger geometry is still set.
            self.refresh_clipping_range()
            return
        extent = max(abs(value) for value in bounds)
        largest_side = max(bounds[2 * axis + 1] - bounds[2 * axis] for axis in range(3))
        # The floor keeps the planes readable around tiny/degenerate models; an
        # all-zero extent would otherwise hand 0 to the VTK scale and raise.
        # The origin marker follows the model's own size instead: sized from
        # the floored planes it would swallow a sub-millimetre part.
        self.datum.set_size(
            max(10.0, 1.1 * extent),
            marker_extent=1.1 * largest_side if largest_side > 0.0 else None,
        )
        self.refresh_clipping_range()

    def _install_lights(self) -> None:
        self.light_kit = add_light_kit(self.renderer)

    def show_shape(
        self,
        shape,
        tolerance: float = 0.1,
        angular_tolerance: float = 0.1,
        color=(0.75, 0.80, 0.86),
        specular: float = 0.4,
        specular_power: int = 40,
        edge_line_width: float = 1.2,
        looks: LookSet | None = None,
        surfaces: bool = False,
    ) -> tuple[vtk.vtkActor, vtk.vtkActor]:
        """Add ``shape`` to the scene; returns its (surface, edge) actors (an assembly moves them).

        With ``surfaces`` the surface bodies (曲面) of the shape are drawn apart from its solids: two-sided and
        slightly translucent (the returned actors are the solids', or the surfaces' when there are no solids).

        ``looks`` (外觀) gives the part's finish and, per face, a different one; the shape is then drawn as one
        surface actor per distinct look (the first one is returned).
        """
        surface_pair = None
        if surfaces and has_surface_bodies(shape):
            solids, bodies = split_surface_bodies(shape)
            surface_pair = self._show_surfaces(join_bodies(None, bodies), tolerance, angular_tolerance, edge_line_width)
            if solids is None:
                return surface_pair
            shape = solids
        if looks is not None:
            base = looks.base
            color = base.color if base.color is not None else color
            specular, specular_power = base.specular, base.specular_power
        extra = (looks.base.opacity, specular_power, looks.base.specular_color) if looks is not None else None
        if looks is not None and looks.faces:
            return self._show_shape_looks(shape, looks, tolerance, angular_tolerance, tuple(color), edge_line_width)
        vertices, triangles = tessellate(shape, tolerance, angular_tolerance)
        actor, normals = self._add_surface(to_polydata(vertices, triangles), tuple(color), specular, specular_power, extra)
        edge_actor = self._add_edges(normals, edge_line_width)
        self._apply_appearance()
        self.update_datum_size()
        return actor, edge_actor

    def _show_surfaces(self, shape, tolerance, angular_tolerance, edge_line_width):  # type: ignore[no-untyped-def]
        """The surface bodies of a part: yellowish, 80% opaque, both sides lit."""
        vertices, triangles = tessellate(shape, tolerance, angular_tolerance)
        actor, normals = self._add_surface(
            to_polydata(vertices, triangles), SURFACE_COLOR, 0.3, 30, (SURFACE_OPACITY, 30, (1.0, 1.0, 1.0)), oriented=False
        )
        actor.GetProperty().SetBackfaceCulling(False)
        edge_actor = self._add_edges(normals, edge_line_width)
        edge_actor.GetProperty().SetLineWidth(max(edge_line_width, 1.6))
        self._apply_appearance()
        self.update_datum_size()
        return actor, edge_actor

    def _add_surface(self, poly, color, specular, specular_power, extra=None, oriented=True):  # type: ignore[no-untyped-def]
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(poly)
        normals.SetFeatureAngle(30.0)
        normals.SplittingOn()
        normals.ConsistencyOn()
        normals.SetAutoOrientNormals(oriented)  # an open surface has no outside to orient towards
        normals.Update()

        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        mapper.SetResolveCoincidentTopologyToPolygonOffset()

        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*color)
        props.SetSpecular(specular)
        props.SetSpecularPower(specular_power)
        props.SetSpecularColor(1.0, 1.0, 1.0)
        self.renderer.AddActor(actor)
        self._actors.append(actor)
        self._surface_actors.append(actor)
        self._base_looks[id(actor)] = (tuple(color), specular)
        if extra is not None:
            self._extra_looks[id(actor)] = extra
        return actor, normals

    def _add_edges(self, normals, edge_line_width: float):  # type: ignore[no-untyped-def]
        edges = vtk.vtkFeatureEdges()
        edges.SetInputConnection(normals.GetOutputPort())
        edges.BoundaryEdgesOn()
        edges.FeatureEdgesOn()
        edges.SetFeatureAngle(30.0)
        edges.ManifoldEdgesOff()
        edges.NonManifoldEdgesOn()
        edges.Update()
        edge_mapper = vtk.vtkPolyDataMapper()
        edge_mapper.SetInputConnection(edges.GetOutputPort())
        edge_mapper.SetResolveCoincidentTopologyToPolygonOffset()
        edge_actor = vtk.vtkActor()
        edge_actor.SetMapper(edge_mapper)
        edge_actor.GetProperty().SetColor(0.0, 0.0, 0.0)
        edge_actor.GetProperty().SetLineWidth(edge_line_width)
        self.renderer.AddActor(edge_actor)
        self._actors.append(edge_actor)
        self._edge_actors.append(edge_actor)
        return edge_actor

    def _show_shape_looks(self, shape, looks: LookSet, tolerance, angular_tolerance, color, edge_line_width):  # type: ignore[no-untyped-def]
        """Draw ``shape`` with per-face looks: one surface actor per distinct look, one edge actor for all."""
        groups: dict[Look, list] = {}
        for index, mesh in enumerate(tessellate_faces(shape, tolerance, angular_tolerance)):
            if len(mesh.triangles):
                groups.setdefault(looks.faces.get(index, looks.base), []).append(mesh)
        first = None
        every_vertex: list[np.ndarray] = []
        every_triangle: list[np.ndarray] = []
        total = 0
        for look, meshes in groups.items():
            vertices, triangles, offset = [], [], 0
            for mesh in meshes:
                vertices.append(mesh.vertices)
                triangles.append(mesh.triangles + offset)
                offset += len(mesh.vertices)
            group_vertices, group_triangles = np.concatenate(vertices), np.concatenate(triangles)
            every_vertex.append(group_vertices)
            every_triangle.append(group_triangles + total)
            total += len(group_vertices)
            actor, _ = self._add_surface(
                to_polydata(group_vertices, group_triangles),
                look.color if look.color is not None else color,
                look.specular,
                look.specular_power,
                (look.opacity, look.specular_power, look.specular_color),
            )
            first = first or actor
        # the outline edges come from all faces together (a boundary between two looks is still no edge)
        edge_poly = to_polydata(np.concatenate(every_vertex), np.concatenate(every_triangle))
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(edge_poly)
        normals.SetFeatureAngle(30.0)
        normals.SplittingOn()
        normals.ConsistencyOn()
        normals.AutoOrientNormalsOn()
        normals.Update()
        edge_actor = self._add_edges(normals, edge_line_width)
        self._apply_appearance()
        self.update_datum_size()
        return first, edge_actor

    def remove_shape_actors(self, surface_actor: vtk.vtkActor, edge_actor: vtk.vtkActor) -> None:
        """Take one shape added by ``show_shape`` out of the scene again."""
        for actor in (surface_actor, edge_actor):
            self.renderer.RemoveActor(actor)
            if actor in self._actors:
                self._actors.remove(actor)
        if surface_actor in self._surface_actors:
            self._surface_actors.remove(surface_actor)
        if edge_actor in self._edge_actors:
            self._edge_actors.remove(edge_actor)
        self._base_looks.pop(id(surface_actor), None)
        self._extra_looks.pop(id(surface_actor), None)

    def set_shape_color(self, surface_actor: vtk.vtkActor, color: tuple[float, float, float]) -> None:
        """Change the base colour of one shape (hover/selection of whole components, interference marks)."""
        _, specular = self._base_looks.get(id(surface_actor), (color, 0.4))
        self._base_looks[id(surface_actor)] = (tuple(color), specular)
        self._apply_appearance()

    def clear(self) -> None:
        for actor in list(self._actors):
            self.renderer.RemoveActor(actor)
        self._actors.clear()
        self._surface_actors.clear()
        self._edge_actors.clear()
        self._base_looks.clear()
        self._extra_looks.clear()
        self.update_datum_size()

    def set_preview(self, shape) -> None:  # type: ignore[no-untyped-def]
        """Show ``shape`` (the result of a feature being edited) as a translucent overlay.

        The model itself is faded while a preview is shown; ``None`` removes it again.
        """
        for actor in self._preview_actors:
            self.renderer.RemoveActor(actor)
        self._preview_actors.clear()
        if shape is None:
            if self._preview_dimmed:
                self._preview_dimmed = False
                self.set_dimmed(False)
            return
        vertices, triangles = tessellate(shape, 0.1, 0.1)
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(to_polydata(vertices, triangles))
        normals.SetFeatureAngle(30.0)
        normals.SplittingOn()
        normals.ConsistencyOn()
        normals.AutoOrientNormalsOn()
        normals.Update()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(0.35, 0.78, 0.50)
        actor.GetProperty().SetOpacity(0.7)
        actor.SetPickable(False)
        self.renderer.AddActor(actor)
        self._preview_actors.append(actor)
        if not self._dimmed:
            self._preview_dimmed = True
            self.set_dimmed(True, 0.2)

    def set_preview_actors(self, actors: list, dim_opacity: float | None = None) -> None:
        """Show ``actors`` (the overlay of ``feature_highlight``) as the feature preview; ``[]`` removes it.

        With ``dim_opacity`` the model is faded to that opacity while the preview is shown.
        """
        for actor in self._preview_actors:
            if actor not in actors:
                self.renderer.RemoveActor(actor)
        self._preview_actors = list(actors)
        for actor in self._preview_actors:
            self.renderer.AddActor(actor)
        if self._preview_actors and dim_opacity is not None:
            if not self._dimmed or self._preview_dimmed:
                self._preview_dimmed = True
                self.set_dimmed(True, dim_opacity)
        elif self._preview_dimmed:
            self._preview_dimmed = False
            self.set_dimmed(False)

    def has_preview(self) -> bool:
        return bool(self._preview_actors)

    def set_dimmed(self, dimmed: bool, opacity: float = 0.22) -> None:
        """Fade the model (sketch mode keeps it visible but out of the way)."""
        self._dimmed = dimmed
        self._dim_opacity = opacity
        self._apply_appearance()

    def set_display_style(self, style: str) -> None:
        """顯示樣式: one of ``DISPLAY_STYLES``."""
        if style not in DISPLAY_STYLES:
            raise KeyError(f"unknown display style: {style!r}")
        self.display_style = style
        self._apply_appearance()

    def _apply_appearance(self) -> None:
        """Opacity, colour and visibility of the model actors from the dim flag and the display style."""
        dim = self._dim_opacity if self._dimmed else 1.0
        style = self.display_style
        flat = style in ("hidden_removed", "hidden_visible")
        for actor in self._surface_actors:
            props = actor.GetProperty()
            color, specular = self._base_looks.get(id(actor), ((0.75, 0.80, 0.86), 0.4))
            opacity, power, spec_color = self._extra_looks.get(id(actor), (1.0, None, None))
            props.SetOpacity(dim * (0.12 if style == "hidden_visible" else opacity))
            props.SetColor(*((1.0, 1.0, 1.0) if flat else color))
            # metals (a tinted highlight) get more ambient light: they have nothing to reflect here and would go near black
            metallic = spec_color is not None and tuple(spec_color) != (1.0, 1.0, 1.0)
            props.SetAmbient(1.0 if flat else METAL_AMBIENT if metallic else BASE_AMBIENT)
            props.SetDiffuse(0.0 if flat else 0.8 if metallic else 1.0)
            props.SetSpecular(0.0 if flat else specular)
            if power is not None:
                props.SetSpecularPower(power)
                props.SetSpecularColor(*spec_color)
            actor.SetVisibility(style != "wireframe" and not self._surfaces_hidden)
            actor.SetPickable(not self._dimmed and style != "wireframe")
        for actor in self._edge_actors:
            props = actor.GetProperty()
            props.SetOpacity(dim)
            actor.SetVisibility(style != "shaded")
            # hidden lines are drawn through the faint faces, so thin and grey
            props.SetColor(*((0.35, 0.35, 0.40) if style == "hidden_visible" else (0.0, 0.0, 0.0)))
            actor.SetPickable(not self._dimmed)

    def export_actors(self) -> list:
        """The model's surface and edge actors (what an exported image shows; no datum planes or markers)."""
        return [*self._surface_actors, *self._edge_actors]

    def actor_count(self) -> int:
        return len(self._actors)

    def set_view(self, name: str) -> None:
        """Apply a standard view direction and fit the model to the window."""
        apply_standard_view(self.renderer.GetActiveCamera(), name)
        self._frame_camera()
        self.refresh_clipping_range()

    def set_view_normal(self, normal: tuple[float, float, float], up: tuple[float, float, float] | None = None) -> None:
        """正視於: look at a plane from its ``normal`` side and fit the model."""
        apply_normal_view(self.renderer.GetActiveCamera(), normal, up)
        self._frame_camera()
        self.refresh_clipping_range()

    def fit(self) -> None:
        """Zoom to contents, keeping the current view direction."""
        self._frame_camera()
        self.refresh_clipping_range()

    def refresh_clipping_range(self) -> None:
        """Recompute the near/far planes (see ``camera.reset_clipping_range``)."""
        reset_clipping_range(self.renderer)

    def _frame_camera(self) -> None:
        """Frame the model so its projected bounds fill ``FRAMING_FILL`` of
        the smaller window dimension.

        The closed-form solution keeps the camera direction and view-up:
        the focal point moves to the bounds center, then the distance
        (perspective) or parallel scale (orthographic) is solved from the
        most extreme bounds-corner projection. Deterministic for identical
        inputs, unlike the iterative VTK ``ResetCamera``.
        """
        bounds = self.model_bounds()
        if bounds is None:
            # An empty document frames the default datum extent; without this
            # the camera stays at VTK's initial 1 mm distance and the origin
            # marker fills the whole window.
            half = self.datum.half_extent
            bounds = (-half, half, -half, half, -half, half)
        camera = self.renderer.GetActiveCamera()
        pos, _, view_dir, right, up, aspect, tan_half = _camera_frame(camera, self.renderer)
        center = tuple(
            (bounds[2 * axis] + bounds[2 * axis + 1]) / 2.0 for axis in range(3)
        )
        # Projections of the 8 bounds corners onto the (right, up) frame and
        # the view direction; one loop serves both projection branches.
        xrs: list[float] = []
        yrs: list[float] = []
        zrs: list[float] = []
        for sx in (-0.5, 0.5):
            for sy in (-0.5, 0.5):
                for sz in (-0.5, 0.5):
                    offset = (
                        sx * (bounds[1] - bounds[0]),
                        sy * (bounds[3] - bounds[2]),
                        sz * (bounds[5] - bounds[4]),
                    )
                    xrs.append(_dot(offset, right))
                    yrs.append(_dot(offset, up))
                    zrs.append(_dot(offset, view_dir))
        max_xr = max(abs(value) for value in xrs)
        max_yr = max(abs(value) for value in yrs)
        if camera.GetParallelProjection():
            scale = max(max_yr, max_xr / aspect) / FRAMING_FILL
            scale = min(MAX_PARALLEL_SCALE, max(MIN_PARALLEL_SCALE, scale))
            camera.SetParallelScale(scale)
            # Keep the whole model in front of the camera.
            distance = math.dist(pos, center)
            if zrs:
                outside = -min(zrs) * FRAMING_OUTSIDE_FACTOR
                if outside > distance:
                    distance = outside
        else:
            # Per-corner required distance so that corner k satisfies
            # |ndc_k| == FILL for the binding axis; the camera must be far
            # enough for all of them. The floor is the same minimal distance
            # the interactive zoom clamps honor, so tiny models frame fully
            # instead of stopping at 1.0.
            limit = FRAMING_FILL * tan_half
            required = MIN_CAMERA_DISTANCE
            for xr, yr, zr in zip(xrs, yrs, zrs):
                if abs(xr) / (aspect * limit) - zr > required:
                    required = abs(xr) / (aspect * limit) - zr
                if abs(yr) / limit - zr > required:
                    required = abs(yr) / limit - zr
            distance = required
        camera.SetFocalPoint(*center)
        camera.SetPosition(
            center[0] - view_dir[0] * distance,
            center[1] - view_dir[1] * distance,
            center[2] - view_dir[2] * distance,
        )

    def reset_camera_iso(self) -> None:
        """Isometric camera with Z up (SolidWorks-like iso view)."""
        self.set_view("iso")

    def render_to_png(self, path: str, size: tuple[int, int] = (800, 600)) -> None:
        """Render this scene into an offscreen window and save a PNG."""
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(1)
        window.SetSize(int(size[0]), int(size[1]))
        window.AddRenderer(self.renderer)
        # The view volume depends on the aspect ratio, so the near/far planes
        # are recomputed for this window and handed back afterwards.
        camera = self.renderer.GetActiveCamera()
        previous_range = camera.GetClippingRange()
        self.refresh_clipping_range()
        window.Render()

        grabber = vtk.vtkWindowToImageFilter()
        grabber.SetInput(window)
        grabber.Update()

        writer = vtk.vtkPNGWriter()
        writer.SetFileName(str(path))
        writer.SetInputConnection(grabber.GetOutputPort())
        writer.Write()
        camera.SetClippingRange(*previous_range)
