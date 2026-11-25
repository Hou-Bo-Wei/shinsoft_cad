"""VTK scene: rendering of kernel shapes and offscreen PNG export."""

from __future__ import annotations

import math

import numpy as np
import vtk
from vtkmodules.util import numpy_support

from shincad.gui.camera import apply_standard_view
from shincad.gui.datum import DEFAULT_HALF_EXTENT, DatumDisplay
from shincad.kernel.mesh import tessellate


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
        self.datum = DatumDisplay(self.renderer)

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
            return
        extent = max(abs(value) for value in bounds)
        self.datum.set_size(max(10.0, 1.2 * extent))

    def show_shape(
        self,
        shape,
        tolerance: float = 0.1,
        angular_tolerance: float = 0.1,
        color=(0.75, 0.80, 0.86),
        specular: float = 0.4,
        specular_power: int = 40,
        edge_line_width: float = 1.2,
    ) -> None:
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
        self.update_datum_size()

    def clear(self) -> None:
        for actor in list(self._actors):
            self.renderer.RemoveActor(actor)
        self._actors.clear()
        self.update_datum_size()

    def actor_count(self) -> int:
        return len(self._actors)

    def set_view(self, name: str) -> None:
        """Apply a standard view direction and fit the model to the window."""
        apply_standard_view(self.renderer.GetActiveCamera(), name)
        self.renderer.ResetCamera()
        self.renderer.ResetCameraClippingRange()

    def fit(self) -> None:
        """Zoom to contents, keeping the current view direction."""
        self.renderer.ResetCamera()
        self.renderer.ResetCameraClippingRange()

    def reset_camera_iso(self) -> None:
        """Isometric camera with Z up (SolidWorks-like iso view)."""
        self.set_view("iso")

    def render_to_png(self, path: str, size: tuple[int, int] = (800, 600)) -> None:
        """Render this scene into an offscreen window and save a PNG."""
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(1)
        window.SetSize(int(size[0]), int(size[1]))
        window.AddRenderer(self.renderer)
        window.Render()

        grabber = vtk.vtkWindowToImageFilter()
        grabber.SetInput(window)
        grabber.Update()

        writer = vtk.vtkPNGWriter()
        writer.SetFileName(str(path))
        writer.SetInputConnection(grabber.GetOutputPort())
        writer.Write()
