"""VTK drawing of hover / selection highlights (faces, edges, points)."""

from __future__ import annotations

import numpy as np
from shincad.gui import vtk_api as vtk
from vtkmodules.util import numpy_support

from shincad.gui.pick_scene import Geometry

Color = tuple[float, float, float]

#: SolidWorks-like colours: the item under the cursor is orange, selected items are blue.
HOVER_COLOR: Color = (1.0, 0.62, 0.10)
SELECT_COLOR: Color = (0.15, 0.45, 1.0)


def _polydata(points: np.ndarray) -> vtk.vtkPolyData:
    poly = vtk.vtkPolyData()
    vtk_points = vtk.vtkPoints()
    vtk_points.SetData(numpy_support.numpy_to_vtk(points.astype(np.float64), deep=True))
    poly.SetPoints(vtk_points)
    return poly


class HighlightLayer:
    """One colour of highlight: translucent faces, thick lines and big points."""

    def __init__(
        self,
        renderer: vtk.vtkRenderer,
        color: Color,
        *,
        fill_opacity: float = 0.55,
        line_width: float = 4.0,
        offset: float = -3.0,
    ) -> None:
        self._renderer = renderer
        self._offset = offset
        self._fill = self._actor(color, opacity=fill_opacity)
        self._lines = self._actor(color, opacity=1.0, line_width=line_width)
        self._points = self._actor(color, opacity=1.0, point_size=11.0)
        self.empty = True

    def _actor(
        self, color: Color, *, opacity: float, line_width: float = 1.0, point_size: float = 1.0
    ) -> vtk.vtkActor:
        offset = self._offset
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(offset, offset)
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(offset, offset)
        mapper.SetRelativeCoincidentTopologyPointOffsetParameter(offset)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*color)
        props.SetOpacity(opacity)
        props.SetLighting(False)
        props.SetLineWidth(line_width)
        props.SetPointSize(point_size)
        props.SetRenderPointsAsSpheres(True)
        actor.SetPickable(False)
        actor.SetUseBounds(0)
        actor.SetVisibility(False)
        self._renderer.AddActor(actor)
        return actor

    def set_geometry(self, geometries: list[Geometry]) -> None:
        triangles = [g.triangles.reshape(-1, 3) for g in geometries if g.triangles is not None and len(g.triangles)]
        lines = [line for g in geometries for line in g.lines if len(line) >= 2]
        points = [g.points for g in geometries if g.points is not None and len(g.points)]
        self.empty = not (triangles or lines or points)

        if triangles:
            pts = np.vstack(triangles)
            poly = _polydata(pts)
            cells = vtk.vtkCellArray()
            for i in range(0, len(pts), 3):
                cells.InsertNextCell(3)
                for k in range(3):
                    cells.InsertCellPoint(i + k)
            poly.SetPolys(cells)
            self._fill.GetMapper().SetInputData(poly)
        self._fill.SetVisibility(bool(triangles))

        if lines:
            pts = np.vstack(lines)
            poly = _polydata(pts)
            cells = vtk.vtkCellArray()
            start = 0
            for line in lines:
                cells.InsertNextCell(len(line))
                for k in range(len(line)):
                    cells.InsertCellPoint(start + k)
                start += len(line)
            poly.SetLines(cells)
            self._lines.GetMapper().SetInputData(poly)
        self._lines.SetVisibility(bool(lines))

        if points:
            pts = np.vstack(points)
            poly = _polydata(pts)
            cells = vtk.vtkCellArray()
            for i in range(len(pts)):
                cells.InsertNextCell(1)
                cells.InsertCellPoint(i)
            poly.SetVerts(cells)
            self._points.GetMapper().SetInputData(poly)
        self._points.SetVisibility(bool(points))

    def actors(self) -> list[vtk.vtkActor]:
        return [self._fill, self._lines, self._points]

    def set_color(self, color: Color) -> None:
        """Another colour for all three kinds of highlight (系統選項)."""
        for actor in self.actors():
            actor.GetProperty().SetColor(*color)

    def remove(self) -> None:
        for actor in self.actors():
            self._renderer.RemoveActor(actor)
