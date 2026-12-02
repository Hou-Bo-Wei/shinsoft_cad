"""VTK scene: rendering of kernel shapes and offscreen PNG export."""

from __future__ import annotations

import math

import numpy as np
from shincad.gui import vtk_api as vtk
from vtkmodules.util import numpy_support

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
from shincad.kernel.mesh import tessellate

# Target fill of the window half-extent used when framing the model: the
# most extreme projected model point lands at exactly this NDC magnitude.
FRAMING_FILL = 0.80
# In parallel projection the camera distance does not change the framing; it
# is kept at least this multiple of the model's half depth so that no part of
# the model ends up behind the camera.
FRAMING_OUTSIDE_FACTOR = 1.05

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
        self._actors: list = []
        #: The surface and edge actors among ``_actors`` (the display style treats them differently).
        self._surface_actors: list = []
        self._edge_actors: list = []
        self._base_looks: dict[int, tuple[tuple[float, float, float], float]] = {}
        self.display_style = "shaded_edges"
        self.datum = DatumDisplay(self.renderer)
        self.reference = ReferenceDisplay(self.renderer)
        self._dimmed = False
        self._dim_opacity = 0.22
        self._preview_actors: list = []
        self._preview_dimmed = False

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

    def show_shape(
        self,
        shape,
        tolerance: float = 0.1,
        angular_tolerance: float = 0.1,
        color=(0.75, 0.80, 0.86),
        specular: float = 0.4,
        specular_power: int = 40,
        edge_line_width: float = 1.2,
    ) -> tuple[vtk.vtkActor, vtk.vtkActor]:
        """Add ``shape`` to the scene; returns its (surface, edge) actors (an assembly moves them)."""
        vertices, triangles = tessellate(shape, tolerance, angular_tolerance)
        poly = to_polydata(vertices, triangles)

        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(poly)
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
        props = actor.GetProperty()
        props.SetColor(*color)
        props.SetSpecular(specular)
        props.SetSpecularPower(specular_power)
        props.SetSpecularColor(1.0, 1.0, 1.0)
        self.renderer.AddActor(actor)
        self._actors.append(actor)
        self._surface_actors.append(actor)
        self._base_looks[id(actor)] = (tuple(color), specular)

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
        self._apply_appearance()
        self.update_datum_size()
        return actor, edge_actor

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
            props.SetOpacity(dim * (0.12 if style == "hidden_visible" else 1.0))
            props.SetColor(*((1.0, 1.0, 1.0) if flat else color))
            props.SetAmbient(1.0 if flat else 0.0)
            props.SetDiffuse(0.0 if flat else 1.0)
            props.SetSpecular(0.0 if flat else specular)
            actor.SetVisibility(style != "wireframe")
            actor.SetPickable(not self._dimmed and style != "wireframe")
        for actor in self._edge_actors:
            props = actor.GetProperty()
            props.SetOpacity(dim)
            actor.SetVisibility(style != "shaded")
            # hidden lines are drawn through the faint faces, so thin and grey
            props.SetColor(*((0.35, 0.35, 0.40) if style == "hidden_visible" else (0.0, 0.0, 0.0)))
            actor.SetPickable(not self._dimmed)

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
