"""3D display of the parting line (分模線, wave AR): the edges of every active ``parting_line`` feature, drawn thick and red."""

from __future__ import annotations

import logging

from shincad.gui import vtk_api as vtk

__all__ = ["PARTING_LINE_COLOR", "PartingLineDisplay", "parting_line_polylines"]

_logger = logging.getLogger("shincad.gui")

Vec3 = tuple[float, float, float]
PARTING_LINE_COLOR = (0.95, 0.15, 0.10)
_SAMPLES = 48


def parting_line_polylines(part, shape) -> list[list[Vec3]]:  # type: ignore[no-untyped-def]
    """Sampled polylines of the edges of the part's active parting lines, resolved on ``shape`` (stale ones are skipped)."""
    from shincad.kernel import references as refs

    polylines: list[list[Vec3]] = []
    if part is None or shape is None:
        return polylines
    edges = shape.Edges()
    seen: set[int] = set()
    for feature in part.features:
        if feature.type != "parting_line" or feature.suppressed:
            continue
        data = part.resolved.get(feature.id)
        if not data:
            continue
        for ref in data.get("edges", []):
            try:
                index = refs.resolve_edge_reference(shape, ref.get("selector"))
            except Exception:  # noqa: BLE001  (a stale reference just is not drawn)
                continue
            if index in seen or not 0 <= index < len(edges):
                continue
            seen.add(index)
            edge = edges[index]
            count = 2 if edge.geomType() == "LINE" else _SAMPLES
            points = [edge.positionAt(k / (count - 1)) for k in range(count)]
            polylines.append([(p.x, p.y, p.z) for p in points])
    return polylines


class PartingLineDisplay:
    """One line actor holding all parting-line polylines of the part."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self._renderer = renderer
        self._actor: vtk.vtkActor | None = None
        self.polylines: list[list[Vec3]] = []

    @property
    def actors(self) -> list[vtk.vtkActor]:
        return [self._actor] if self._actor is not None else []

    def set_polylines(self, polylines: list[list[Vec3]]) -> None:
        if self._actor is not None:
            self._renderer.RemoveActor(self._actor)
            self._actor = None
        self.polylines = polylines
        if not polylines:
            return
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        for line in polylines:
            first = points.GetNumberOfPoints()
            for p in line:
                points.InsertNextPoint(*p)
            cells.InsertNextCell(len(line))
            for k in range(len(line)):
                cells.InsertCellPoint(first + k)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(cells)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-3.0, -3.0)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*PARTING_LINE_COLOR)
        props.SetLighting(False)
        props.SetLineWidth(4.0)
        actor.SetUseBounds(0)
        actor.SetPickable(False)
        self._renderer.AddActor(actor)
        self._actor = actor
