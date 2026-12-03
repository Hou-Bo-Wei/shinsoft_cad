"""What Wave AF draws on top of the components: the tool solid of the cut / hole form and the assembly's 3D curves."""

from __future__ import annotations

import logging

import cadquery
import numpy as np

from shincad.assembly.model import Assembly
from shincad.gui import vtk_api as vtk
from shincad.gui.reference_display import _prop_actor
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

TOOL_COLOR = (0.95, 0.45, 0.10)
CURVE_COLOR = (0.85, 0.20, 0.55)


def _polyline_poly(points: np.ndarray) -> vtk.vtkPolyData:
    vtk_points = vtk.vtkPoints()
    for p in points:
        vtk_points.InsertNextPoint(*[float(c) for c in p])
    cells = vtk.vtkCellArray()
    cells.InsertNextCell(len(points))
    for i in range(len(points)):
        cells.InsertCellPoint(i)
    poly = vtk.vtkPolyData()
    poly.SetPoints(vtk_points)
    poly.SetLines(cells)
    return poly


class AfOverlay:
    """Owns the preview actors (tool solid) and the curve actors of one assembly view."""

    def __init__(self, viewport: ViewportWidget) -> None:
        self.viewport = viewport
        self.scene = viewport.scene
        self._tool: tuple[vtk.vtkActor, vtk.vtkActor] | None = None
        self._curves: dict[str, tuple[tuple, vtk.vtkActor]] = {}

    # -- the tool solid ------------------------------------------------------------------------------

    def set_tool(self, shape: cadquery.Shape | None) -> None:
        """Show the solid a cut / hole form will remove (translucent); ``None`` hides it."""
        if self._tool is not None:
            self.scene.remove_shape_actors(*self._tool)
            self._tool = None
        if shape is not None:
            try:
                surface, edges = self.scene.show_shape(shape, color=TOOL_COLOR, specular=0.0)
                surface.GetProperty().SetOpacity(0.55)
                self._tool = (surface, edges)
            except Exception:  # noqa: BLE001  (a preview must never break the form)
                _logger.exception("could not display the tool solid")
        self.viewport.render()

    @property
    def tool_shown(self) -> bool:
        return self._tool is not None

    # -- curves ----------------------------------------------------------------------------------------

    def sync_curves(self, assembly: Assembly, selected: set[str] | None = None) -> None:
        """One polyline actor per assembly curve (rebuilt only when its points or highlight changed)."""
        wanted = {}
        for curve in assembly.curves:
            try:
                points = np.array(curve.polyline(), dtype=float)
            except Exception:  # noqa: BLE001
                continue
            wanted[curve.id] = (tuple(map(tuple, np.round(points, 6))), curve.id in (selected or set()), points)
        for cid in list(self._curves):
            if cid not in wanted or self._curves[cid][0] != wanted[cid][:2]:
                self.scene.renderer.RemoveActor(self._curves.pop(cid)[1])
        for cid, (key_points, chosen, points) in wanted.items():
            if cid in self._curves:
                continue
            actor = _prop_actor(_polyline_poly(points), (1.0, 0.1, 0.1) if chosen else CURVE_COLOR, width=4.0 if chosen else 3.0, offset=False)
            self.scene.renderer.AddActor(actor)
            self._curves[cid] = ((key_points, chosen), actor)

    @property
    def curve_count(self) -> int:
        return len(self._curves)
