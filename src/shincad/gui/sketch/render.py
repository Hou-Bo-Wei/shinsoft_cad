"""VTK display of sketch geometry (no Qt).

``SketchRenderer`` draws the sketch being edited: geometry, points, selection,
tool preview, snap indicator, origin marker and constraint/dimension labels.
``SketchWireDisplay`` draws stored sketches as plain wire geometry in the 3D view.
"""

from __future__ import annotations

import math

import vtk

from shincad.gui.sketch.geometry2d import Vec2, entity_polyline
from shincad.gui.sketch.tools import Hint, Tool
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.sketch.model import Arc, Circle, Line, Point, Sketch
from shincad.sketch.plane import SketchPlane

Color = tuple[float, float, float]

BLUE: Color = (0.10, 0.25, 0.95)
BLACK: Color = (0.0, 0.0, 0.0)
ORANGE: Color = (1.0, 0.55, 0.0)
HOVER: Color = (1.0, 0.75, 0.30)
RED: Color = (0.9, 0.05, 0.05)
GREY: Color = (0.35, 0.35, 0.40)
GREEN: Color = (0.0, 0.6, 0.15)
WIRE: Color = (0.05, 0.35, 0.75)

DASH_PX = 8.0
GAP_PX = 5.0
SNAP_HALF_PX = 6.0
LABEL_FONT_SIZE = 15


def dash_polyline(points: list[Vec2], dash: float, gap: float) -> list[list[Vec2]]:
    """Split a polyline into dashes of length ``dash`` separated by ``gap``."""
    pieces: list[list[Vec2]] = []
    current: list[Vec2] = []
    drawing = True
    remaining = dash
    for a, b in zip(points, points[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length == 0.0:
            continue
        travelled = 0.0
        if drawing and not current:
            current = [a]
        while length - travelled > remaining:
            travelled += remaining
            t = travelled / length
            point = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            if drawing:
                current.append(point)
                pieces.append(current)
                current = []
            else:
                current = [point]
            drawing = not drawing
            remaining = dash if drawing else gap
        remaining -= length - travelled
        if drawing:
            current.append(b)
    if drawing and len(current) > 1:
        pieces.append(current)
    return pieces


class Layer:
    """One polydata actor drawing polylines and/or points in a single colour."""

    def __init__(
        self,
        renderer: vtk.vtkRenderer,
        color: Color,
        *,
        line_width: float = 2.0,
        point_size: float = 0.0,
        offset: bool = True,
    ) -> None:
        self.renderer = renderer
        self.poly = vtk.vtkPolyData()
        self.mapper = vtk.vtkPolyDataMapper()
        self.mapper.SetInputData(self.poly)
        if offset:
            self.mapper.SetResolveCoincidentTopologyToPolygonOffset()
            self.mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2.0, -2.0)
            self.mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-2.0, -2.0)
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(self.mapper)
        self.actor.PickableOff()
        # Like the datum actors: not part of the model's depth range.
        self.actor.UseBoundsOff()
        prop = self.actor.GetProperty()
        prop.SetColor(*color)
        prop.SetLineWidth(line_width)
        prop.SetLighting(False)
        if point_size > 0.0:
            prop.SetPointSize(point_size)
            prop.SetRenderPointsAsSpheres(True)
        self._point_mode = point_size > 0.0
        renderer.AddActor(self.actor)

    def set_color(self, color: Color) -> None:
        self.actor.GetProperty().SetColor(*color)

    def set_data(self, polylines: list[list[tuple[float, float, float]]]) -> None:
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        for polyline in polylines:
            if not polyline:
                continue
            first = points.GetNumberOfPoints()
            for x, y, z in polyline:
                points.InsertNextPoint(x, y, z)
            ids = list(range(first, first + len(polyline)))
            if self._point_mode:
                for i in ids:
                    cells.InsertNextCell(1)
                    cells.InsertCellPoint(i)
            elif len(ids) > 1:
                cells.InsertNextCell(len(ids))
                for i in ids:
                    cells.InsertCellPoint(i)
        self.poly = vtk.vtkPolyData()
        self.poly.SetPoints(points)
        if self._point_mode:
            self.poly.SetVerts(cells)
        else:
            self.poly.SetLines(cells)
        self.mapper.SetInputData(self.poly)
        self.actor.SetVisibility(points.GetNumberOfPoints() > 0)

    def remove(self) -> None:
        self.renderer.RemoveActor(self.actor)


def _square(center: Vec2, half: float) -> list[Vec2]:
    x, y = center
    return [(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half), (x - half, y - half)]


def _diamond(center: Vec2, half: float) -> list[Vec2]:
    x, y = center
    return [(x - half, y), (x, y - half), (x + half, y), (x, y + half), (x - half, y)]


def _ring(center: Vec2, radius: float) -> list[Vec2]:
    return [
        (center[0] + radius * math.cos(2 * math.pi * i / 24), center[1] + radius * math.sin(2 * math.pi * i / 24))
        for i in range(25)
    ]


class SketchRenderer:
    """Draws one editing session into the scene's renderer."""

    def __init__(self, renderer: vtk.vtkRenderer, plane: SketchPlane) -> None:
        self.renderer = renderer
        self.plane = plane
        self._depth = 0.0
        self.geometry = Layer(renderer, BLUE, line_width=2.5)
        self.construction = Layer(renderer, GREY, line_width=1.5)
        self.points = Layer(renderer, BLUE, point_size=7.0)
        self.selected = Layer(renderer, ORANGE, line_width=3.5)
        self.selected_points = Layer(renderer, ORANGE, point_size=9.0)
        self.hover = Layer(renderer, HOVER, line_width=3.5)
        self.conflict = Layer(renderer, RED, line_width=3.0)
        self.preview = Layer(renderer, GREY, line_width=1.5)
        self.hint = Layer(renderer, GREEN, line_width=2.0)
        self.origin = Layer(renderer, (0.55, 0.1, 0.1), line_width=1.5)
        self._layers = [
            self.geometry, self.construction, self.points, self.selected, self.selected_points,
            self.hover, self.conflict, self.preview, self.hint, self.origin,
        ]
        self._labels: list[vtk.vtkBillboardTextActor3D] = []

    # -- helpers ----------------------------------------------------------------------

    def _p3(self, point: Vec2) -> tuple[float, float, float]:
        x, y, z = self.plane.to_3d(point[0], point[1])
        nx, ny, nz = self.plane.normal
        return (x + nx * self._depth, y + ny * self._depth, z + nz * self._depth)

    def _lines3(self, polylines: list[list[Vec2]]) -> list[list[tuple[float, float, float]]]:
        return [[self._p3(point) for point in polyline] for polyline in polylines]

    def remove(self) -> None:
        for layer in self._layers:
            layer.remove()
        for label in self._labels:
            self.renderer.RemoveActor(label)
        self._labels.clear()

    # -- drawing ----------------------------------------------------------------------

    def update(self, ws: SketchWorkspace, tool: Tool | None, mm_per_px: float) -> None:
        # A hair towards the camera keeps the sketch above faces lying in its plane.
        self._depth = 0.5 * mm_per_px
        sketch = ws.sketch
        base = BLACK if ws.fully_defined else BLUE
        self.geometry.set_color(base)
        self.points.set_color(base)
        conflicts = ws.conflicting
        bad_entities = {ref for c in sketch.constraints if c.id in conflicts for ref in c.refs}
        selected = set(ws.selection)
        hover = ws.hover
        normal: list[list[Vec2]] = []
        construction: list[list[Vec2]] = []
        sel_lines: list[list[Vec2]] = []
        hover_lines: list[list[Vec2]] = []
        bad_lines: list[list[Vec2]] = []
        plain_points: list[Vec2] = []
        sel_points: list[Vec2] = []
        for entity_id, entity in sketch.entities.items():
            if isinstance(entity, Point):
                (sel_points if entity_id in selected or entity_id == hover else plain_points).append((entity.x, entity.y))
                continue
            polyline = entity_polyline(sketch, entity_id)
            if entity_id in selected:
                sel_lines.append(polyline)
            elif entity_id == hover:
                hover_lines.append(polyline)
            elif entity_id in bad_entities:
                bad_lines.append(polyline)
            elif entity.construction:
                construction.extend(dash_polyline(polyline, DASH_PX * mm_per_px, GAP_PX * mm_per_px))
            else:
                normal.append(polyline)
        self.geometry.set_data(self._lines3(normal))
        self.construction.set_data(self._lines3(construction))
        self.selected.set_data(self._lines3(sel_lines))
        self.hover.set_data(self._lines3(hover_lines))
        self.conflict.set_data(self._lines3(bad_lines))
        self.points.set_data([[self._p3(p)] for p in plain_points])
        self.selected_points.set_data([[self._p3(p)] for p in sel_points])
        self.preview.set_data(self._lines3(tool.preview() if tool is not None else []))
        self._update_hint(tool.hint() if tool is not None else None, mm_per_px)
        size = 8.0 * mm_per_px
        self.origin.set_data(self._lines3([[(-size, 0.0), (size, 0.0)], [(0.0, -size), (0.0, size)]]))
        self._update_labels(ws, mm_per_px)

    def _update_hint(self, hint: Hint | None, mm_per_px: float) -> None:
        if hint is None:
            self.hint.set_data([])
            return
        half = SNAP_HALF_PX * mm_per_px
        if hint.kind == "origin":
            shape = _ring(hint.xy, half)
        elif hint.kind in ("horizontal", "vertical"):
            shape = _diamond(hint.xy, half)
        else:
            shape = _square(hint.xy, half)
        self.hint.set_data(self._lines3([shape]))

    def _update_labels(self, ws: SketchWorkspace, mm_per_px: float) -> None:
        labels = ws.labels(mm_per_px)
        while len(self._labels) < len(labels):
            actor = vtk.vtkBillboardTextActor3D()
            actor.GetTextProperty().SetFontSize(LABEL_FONT_SIZE)
            actor.GetTextProperty().SetJustificationToCentered()
            actor.GetTextProperty().SetVerticalJustificationToCentered()
            actor.GetTextProperty().BoldOn()
            actor.PickableOff()
            self.renderer.AddActor(actor)
            self._labels.append(actor)
        selected = set(ws.selection)
        for index, actor in enumerate(self._labels):
            if index >= len(labels):
                actor.SetVisibility(False)
                continue
            label = labels[index]
            actor.SetVisibility(True)
            actor.SetInput(label.text)
            actor.SetPosition(*self._p3(label.position))
            if label.conflicting:
                color = RED
            elif label.constraint_id in selected or label.constraint_id == ws.hover:
                color = ORANGE
            elif label.is_dimension:
                color = (0.0, 0.25, 0.0)
            else:
                color = (0.45, 0.05, 0.45)
            actor.GetTextProperty().SetColor(*color)


def sketch_wire_polylines(data: dict) -> list[list[tuple[float, float, float]]]:
    """3D polylines of every line, circle and arc of stored sketch ``data`` (``[]`` if invalid)."""
    try:
        sketch = Sketch.from_dict(data)
    except Exception:  # noqa: BLE001  (a broken sketch must not break the view)
        return []
    polylines = []
    for entity_id, entity in sketch.entities.items():
        if isinstance(entity, (Line, Circle, Arc)):
            polylines.append([sketch.plane.to_3d(x, y) for x, y in entity_polyline(sketch, entity_id)])
    return polylines


class SketchWireDisplay:
    """Stored sketches shown as wire geometry in the 3D view."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self.renderer = renderer
        self.normal = Layer(renderer, WIRE, line_width=2.0)
        self.selected = Layer(renderer, ORANGE, line_width=3.0)

    def set_sketches(self, sketches: list[tuple[dict, bool]]) -> None:
        """``sketches``: (stored sketch dict, highlighted) pairs; invalid data is skipped."""
        normal: list[list[tuple[float, float, float]]] = []
        highlighted: list[list[tuple[float, float, float]]] = []
        for data, is_selected in sketches:
            (highlighted if is_selected else normal).extend(sketch_wire_polylines(data))
        self.normal.set_data(normal)
        self.selected.set_data(highlighted)

    def remove(self) -> None:
        self.normal.remove()
        self.selected.remove()
