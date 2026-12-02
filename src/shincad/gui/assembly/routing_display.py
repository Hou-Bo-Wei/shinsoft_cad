"""Draws the electrical routing of an assembly: route bodies, connection / routing / via markers.

Everything here is derived from ``RoutingResult`` (solved by the assembly module), so it follows the
components when they move. Markers can be picked in screen space (no vtk picking involved).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
from shincad.gui import vtk_api as vtk

from shincad.assembly.library import library
from shincad.assembly.model import Assembly
from shincad.assembly.routing_path import path_samples
from shincad.assembly.routing_solve import RoutingResult, world_point
from shincad.assembly.routing_wires import COLOR_NAMES
from shincad.gui.pick_scene import View
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

CPOINT_COLOR = (0.15, 0.40, 0.95)
RPOINT_COLOR = (0.15, 0.70, 0.30)
VIA_COLOR = (0.98, 0.78, 0.10)
ERROR_COLOR = (0.90, 0.15, 0.15)
DEFAULT_ROUTE_COLOR = (0.93, 0.55, 0.12)
SELECTED_COLOR = (0.30, 0.85, 0.95)
MARKER_PICK_PX = 10.0
ROUTE_PICK_PX = 8.0


@dataclass(frozen=True)
class Marker:
    """A pickable point: a CPoint / RPoint of a component or a via of a route."""

    kind: str  # "cpoint" | "rpoint" | "via"
    position: tuple[float, float, float]
    label: str
    component: str | None = None
    feature: str | None = None
    route: str | None = None
    index: int | None = None  # via: node index in its route


def _polyline(points: np.ndarray) -> vtk.vtkPolyData:
    vtk_points = vtk.vtkPoints()
    for p in points:
        vtk_points.InsertNextPoint(float(p[0]), float(p[1]), float(p[2]))
    lines = vtk.vtkCellArray()
    lines.InsertNextCell(len(points))
    for i in range(len(points)):
        lines.InsertCellPoint(i)
    poly = vtk.vtkPolyData()
    poly.SetPoints(vtk_points)
    poly.SetLines(lines)
    return poly


def _tube_actor(points: np.ndarray, diameter: float, color: tuple[float, float, float]) -> vtk.vtkActor:
    tube = vtk.vtkTubeFilter()
    tube.SetInputData(_polyline(points))
    tube.SetRadius(diameter / 2.0)
    tube.SetNumberOfSides(16)
    tube.CappingOn()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(tube.GetOutputPort())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(*color)
    actor.GetProperty().SetSpecular(0.3)
    return actor


def _line_actor(points: np.ndarray, color: tuple[float, float, float], width: float = 2.0) -> vtk.vtkActor:
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(_polyline(points))
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(*color)
    actor.GetProperty().SetLineWidth(width)
    actor.GetProperty().LightingOff()
    return actor


def _sphere_actor(position: np.ndarray, radius: float, color: tuple[float, float, float]) -> vtk.vtkActor:
    source = vtk.vtkSphereSource()
    source.SetCenter(float(position[0]), float(position[1]), float(position[2]))
    source.SetRadius(radius)
    source.SetThetaResolution(16)
    source.SetPhiResolution(12)
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(source.GetOutputPort())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(*color)
    return actor


def wire_color(name: str) -> tuple[float, float, float]:
    rgb = COLOR_NAMES.get(name)
    return DEFAULT_ROUTE_COLOR if rgb is None else (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)


class RoutingDisplay:
    """Route bodies and point markers in the assembly viewport."""

    def __init__(self, viewport: ViewportWidget) -> None:
        self.viewport = viewport
        self.renderer = viewport.scene.renderer
        self._actors: list[vtk.vtkActor] = []
        self._marker_actors: dict[Marker, vtk.vtkActor] = {}
        self.markers: list[Marker] = []
        #: route id -> sampled centre line (for picking a spot on a route)
        self.centre_lines: dict[str, np.ndarray] = {}
        self.route_diameters: dict[str, float] = {}
        self.highlight: str | None = None
        self.show_markers = True

    # -- content -----------------------------------------------------------------------------

    def clear(self) -> None:
        for actor in self._actors:
            self.renderer.RemoveActor(actor)
        self._actors.clear()
        self._marker_actors.clear()
        self.markers = []
        self.centre_lines = {}
        self.route_diameters = {}

    def sync(self, assembly: Assembly, result: RoutingResult) -> None:
        """Redraw from the solved routing."""
        self.clear()
        if assembly.routing.is_empty() and not self._has_points(assembly):
            return
        size = self._marker_size(assembly)
        used: set[tuple[str, str]] = set()
        for route in assembly.routing.routes:
            rr = result.routes.get(route.id)
            if rr is None or route.suppressed:
                continue
            selected = route.id == self.highlight
            if rr.ok and rr.path is not None:
                color = self._route_color(assembly, rr)
                if selected:
                    color = SELECTED_COLOR
                points = path_samples(rr.path, 1.5)
                diameter = rr.diameter if rr.diameter > 0 else 2.0
                self._add(_tube_actor(points, diameter, color))
                self.centre_lines[route.id] = points
                self.route_diameters[route.id] = diameter
            else:
                anchors = [n.anchor.pos for n in rr.nodes if n.anchor is not None]
                if len(anchors) >= 2:
                    self._add(_line_actor(np.array(anchors), ERROR_COLOR, 3.0))
            for index, node in enumerate(rr.nodes):
                if node.anchor is None:
                    continue
                key = route.nodes[index] if index < len(route.nodes) else None
                if key is not None and key.kind == "via":
                    self._add_marker(
                        Marker("via", _xyz(node.anchor.pos), f"{route.name} 經過點 {index}", route=route.id, index=index),
                        size, VIA_COLOR,
                    )
                elif key is not None and key.component and key.feature:
                    used.add((key.component, key.feature))
        for component in assembly.components:
            if component.suppressed:
                continue
            for point in library.routing_points(component.part_path):
                position, direction = world_point(component, point)
                color = CPOINT_COLOR if point.kind == "cpoint" else RPOINT_COLOR
                label = f"{component.name} {point.name}"
                self._add_marker(
                    Marker(point.kind, _xyz(position), label, component=component.id, feature=point.id),
                    size * (1.0 if (component.id, point.id) in used else 0.8), color,
                )
                if point.kind == "cpoint" and point.stub > 0:
                    tip = position + direction * point.stub
                    self._add(_line_actor(np.array([position, tip]), color, 1.5))
        self.viewport.render()

    def _has_points(self, assembly: Assembly) -> bool:
        return any(library.routing_points(c.part_path) for c in assembly.components)

    def _marker_size(self, assembly: Assembly) -> float:
        bounds = self.viewport.scene.model_bounds()
        if not bounds:
            return 1.5
        diagonal = float(np.linalg.norm([bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4]]))
        return max(1.0, min(4.0, diagonal * 0.012))

    def _route_color(self, assembly: Assembly, rr) -> tuple[float, float, float]:  # type: ignore[no-untyped-def]
        ids = {w for group in rr.piece_wires for w in group}
        colors = [w.color for w in assembly.routing.wires if w.id in ids]
        return wire_color(colors[0]) if len(set(colors)) == 1 and colors else DEFAULT_ROUTE_COLOR

    def _add(self, actor: vtk.vtkActor) -> None:
        self.renderer.AddActor(actor)
        self._actors.append(actor)

    def _add_marker(self, marker: Marker, size: float, color: tuple[float, float, float]) -> None:
        if not self.show_markers:
            return
        actor = _sphere_actor(np.array(marker.position), size, color)
        self._add(actor)
        self._marker_actors[marker] = actor
        self.markers.append(marker)

    def set_via_position(self, marker: Marker, position: np.ndarray) -> None:
        """Move a via marker while it is being dragged (the route itself is only recomputed when the drag ends)."""
        actor = self._marker_actors.get(marker)
        if actor is None:
            return
        source_position = np.array(marker.position)
        actor.SetPosition(*(np.asarray(position, dtype=float) - source_position))
        self.viewport.render()

    # -- picking -----------------------------------------------------------------------------

    def pick_marker(self, x: float, y_top: float, kinds: tuple[str, ...] | None = None) -> Marker | None:
        """The marker nearest to the cursor within a few pixels (nearest to the camera on ties)."""
        view = View(self.renderer)
        y = view.height - 1 - y_top
        candidates = [m for m in self.markers if kinds is None or m.kind in kinds]
        if not candidates:
            return None
        xy, depth = view.project(np.array([m.position for m in candidates]))
        distance = np.linalg.norm(xy - np.array([x, y]), axis=1)
        best: Marker | None = None
        best_key = (np.inf, np.inf)
        for i, marker in enumerate(candidates):
            if distance[i] <= MARKER_PICK_PX and depth[i] > 0:
                key = (round(float(depth[i]), 3), float(distance[i]))
                if key < best_key:
                    best, best_key = marker, key
        return best

    def pick_route(self, x: float, y_top: float) -> tuple[str, np.ndarray] | None:
        """(route id, world point on its centre line) of the route under the cursor."""
        view = View(self.renderer)
        y = view.height - 1 - y_top
        cursor = np.array([x, y])
        best: tuple[float, str, np.ndarray] | None = None
        for route_id, points in self.centre_lines.items():
            xy, depth = view.project(points)
            distance = np.linalg.norm(xy - cursor, axis=1)
            distance[depth <= 0] = np.inf
            i = int(np.argmin(distance))
            if distance[i] <= ROUTE_PICK_PX + 0.5 * self.route_diameters.get(route_id, 0) and (
                best is None or distance[i] < best[0]
            ):
                best = (float(distance[i]), route_id, points[i].copy())
        return None if best is None else (best[1], best[2])

    def set_highlight(self, route_id: str | None) -> None:
        self.highlight = route_id


def _xyz(vector: np.ndarray) -> tuple[float, float, float]:
    return (float(vector[0]), float(vector[1]), float(vector[2]))
