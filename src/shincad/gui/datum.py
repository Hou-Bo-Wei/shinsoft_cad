"""Datum display: origin marker, datum planes and model-space axes."""

from __future__ import annotations

import math

from shincad.gui import vtk_api as vtk

#: Default half extent of the datum geometry (models are tiny at app start).
DEFAULT_HALF_EXTENT = 50.0
#: Radius of the origin sphere as a share of the extent it is sized from.
ORIGIN_RADIUS_RATIO = 0.018

ORIGIN_COLOR = (1.0, 0.90, 0.30)
AXIS_COLORS = {
    "x": (0.85, 0.05, 0.05),
    "y": (0.10, 0.70, 0.10),
    "z": (0.10, 0.10, 0.90),
}
# Plane spans: which two axes lie in each datum plane (indices into XYZ).
PLANE_SPANS = {"top": (0, 1), "front": (0, 2), "right": (1, 2)}
PLANE_COLORS = {
    "top": ((0.55, 0.70, 0.95), (0.20, 0.35, 0.65)),
    "front": ((0.55, 0.90, 0.60), (0.15, 0.50, 0.25)),
    "right": ((0.95, 0.72, 0.45), (0.65, 0.40, 0.15)),
}

_GROUP_ORDER = ("origin", "axes", "planes")
_PLANE_ORDER = ("top", "front", "right")


def _plane_point(kind: str, index: int, half: float) -> tuple[float, float, float]:
    """Coordinate of one of the four plane corners for the plane's fixed axes."""
    span = PLANE_SPANS[kind]
    signs = [(-1.0, -1.0), (1.0, -1.0), (-1.0, 1.0), (1.0, 1.0)][index]
    point = [0.0, 0.0, 0.0]
    point[span[0]] = signs[0] * half
    point[span[1]] = signs[1] * half
    return (point[0], point[1], point[2])


def _plane_polys(kind: str, half: float) -> tuple[vtk.vtkPolyData, vtk.vtkPolyData]:
    """Fill quad (1 polygon cell) and border loop (4 line cells) of a plane."""
    corners = [_plane_point(kind, i, half) for i in range(4)]

    points = vtk.vtkPoints()
    for corner in corners:
        points.InsertNextPoint(*corner)

    fill_cells = vtk.vtkCellArray()
    fill_cells.InsertNextCell(4)
    for cell_index in (0, 1, 3, 2):
        fill_cells.InsertCellPoint(cell_index)

    fill = vtk.vtkPolyData()
    fill.SetPoints(points)
    fill.SetPolys(fill_cells)

    border_cells = vtk.vtkCellArray()
    for i0, i1 in ((0, 1), (1, 3), (3, 2), (2, 0)):
        border_cells.InsertNextCell(2)
        border_cells.InsertCellPoint(i0)
        border_cells.InsertCellPoint(i1)

    border = vtk.vtkPolyData()
    border.SetPoints(points)
    border.SetLines(border_cells)
    return fill, border


class DatumDisplay:
    """Builds origin sphere, three translucent datum planes and three axes."""

    def __init__(self, renderer: vtk.vtkRenderer, half_extent: float = DEFAULT_HALF_EXTENT) -> None:
        self._renderer = renderer
        self._half_extent = float(half_extent)
        self._marker_extent: float | None = None
        self._visible = {"origin": True, "axes": True, "planes": True}
        self._groups: dict[str, list] = {"origin": [], "axes": [], "planes": []}
        # Per-plane switches on top of the "planes" group flag (document view state).
        self._plane_hidden: set[str] = set()
        self._plane_actors: dict[str, list] = {}
        self._build()

    @property
    def half_extent(self) -> float:
        return self._half_extent

    def _mapper(self, polydata, offset: bool) -> vtk.vtkPolyDataMapper:
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(polydata)
        if offset:
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
        return mapper

    def _build(self) -> None:
        half = self._half_extent
        # A rebuild replaces every actor: leftover entries from previous
        # sizes would be dead handles (hidden ghosts holding stale geometry
        # in all_actors/group_actors), so the group lists start empty here.
        self._groups = {"origin": [], "axes": [], "planes": []}
        self._plane_actors = {kind: [] for kind in _PLANE_ORDER}

        sphere = vtk.vtkSphereSource()
        sphere.SetThetaResolution(24)
        sphere.SetPhiResolution(16)
        marker_basis = half if self._marker_extent is None else min(half, self._marker_extent)
        sphere.SetRadius(ORIGIN_RADIUS_RATIO * marker_basis)
        sphere.Update()

        origin_actor = vtk.vtkActor()
        origin_actor.SetMapper(self._mapper(sphere.GetOutput(), offset=True))
        origin_actor.GetProperty().SetColor(ORIGIN_COLOR[0], ORIGIN_COLOR[1], ORIGIN_COLOR[2])
        # Hidden datum actors must not pull ResetCamera toward the origin.
        origin_actor.SetUseBounds(0)
        origin_actor.SetPickable(False)
        origin_actor.SetVisibility(self._visible["origin"])
        self._groups["origin"].append(origin_actor)
        self._renderer.AddActor(origin_actor)

        for key, color in AXIS_COLORS.items():
            direction = [0.0, 0.0, 0.0]
            direction["xyz".index(key)] = 1.0
            # Axes extend past the planes so their tips stay visible in edge-on
            # views instead of ending exactly at the border line.
            stem = tuple(1.25 * half * value for value in direction)

            points = vtk.vtkPoints()
            points.InsertNextPoint(0.0, 0.0, 0.0)
            points.InsertNextPoint(*stem)
            lines = vtk.vtkCellArray()
            lines.InsertNextCell(2)
            lines.InsertCellPoint(0)
            lines.InsertCellPoint(1)
            poly = vtk.vtkPolyData()
            poly.SetPoints(points)
            poly.SetLines(lines)

            actor = vtk.vtkActor()
            actor.SetMapper(self._mapper(poly, offset=False))
            props = actor.GetProperty()
            props.SetColor(color[0], color[1], color[2])
            props.SetLighting(False)
            props.SetLineWidth(2.0)
            actor.SetUseBounds(0)
            actor.SetPickable(False)
            actor.SetVisibility(self._visible["axes"])
            self._groups["axes"].append(actor)
            self._renderer.AddActor(actor)

        for kind in _PLANE_ORDER:
            fill, border = _plane_polys(kind, half)
            fill_color, border_color = PLANE_COLORS[kind]

            fill_actor = vtk.vtkActor()
            fill_actor.SetMapper(self._mapper(fill, offset=True))
            fill_props = fill_actor.GetProperty()
            fill_props.SetColor(fill_color[0], fill_color[1], fill_color[2])
            fill_props.SetLighting(False)
            fill_props.SetOpacity(0.07)
            fill_actor.SetUseBounds(0)
            fill_actor.SetPickable(False)
            fill_actor.SetVisibility(self._plane_shown(kind))
            self._groups["planes"].append(fill_actor)
            self._plane_actors[kind].append(fill_actor)
            self._renderer.AddActor(fill_actor)

            border_actor = vtk.vtkActor()
            border_actor.SetMapper(self._mapper(border, offset=False))
            border_props = border_actor.GetProperty()
            border_props.SetColor(border_color[0], border_color[1], border_color[2])
            border_props.SetLighting(False)
            border_props.SetLineWidth(1.0)
            border_props.SetOpacity(0.55)
            border_actor.SetUseBounds(0)
            border_actor.SetPickable(False)
            border_actor.SetVisibility(self._plane_shown(kind))
            self._groups["planes"].append(border_actor)
            self._plane_actors[kind].append(border_actor)
            self._renderer.AddActor(border_actor)

    def _remove_from_renderer(self) -> None:
        for actors in self._groups.values():
            for actor in actors:
                self._renderer.RemoveActor(actor)

    def _plane_shown(self, name: str) -> bool:
        return self._visible["planes"] and name not in self._plane_hidden

    def set_visible(self, kind: str, visible: bool) -> bool:
        """Toggle a datum group; returns the new visibility state."""
        if kind not in _GROUP_ORDER:
            raise ValueError(f"unknown datum kind: {kind!r}")
        self._visible[kind] = bool(visible)
        if kind == "planes":
            for name in _PLANE_ORDER:
                for actor in self._plane_actors[name]:
                    actor.SetVisibility(self._plane_shown(name))
        else:
            for actor in self._groups[kind]:
                actor.SetVisibility(visible)
        return self._visible[kind]

    def set_plane_visible(self, name: str, visible: bool) -> None:
        """Show or hide one standard plane (it still needs the "planes" group on)."""
        if name not in _PLANE_ORDER:
            raise ValueError(f"unknown datum plane: {name!r}")
        if visible:
            self._plane_hidden.discard(name)
        else:
            self._plane_hidden.add(name)
        for actor in self._plane_actors[name]:
            actor.SetVisibility(self._plane_shown(name))

    def is_plane_visible(self, name: str) -> bool:
        """Per-plane switch only (the group flag is ``is_visible("planes")``)."""
        return name not in self._plane_hidden

    def plane_corners(self, name: str) -> list[tuple[float, float, float]]:
        """The four corners of a standard plane, in loop order."""
        corners = [_plane_point(name, i, self._half_extent) for i in range(4)]
        return [corners[0], corners[1], corners[3], corners[2]]

    def is_visible(self, kind: str) -> bool:
        """Visibility flag of one datum group."""
        if kind not in _GROUP_ORDER:
            raise ValueError(f"unknown datum kind: {kind!r}")
        return self._visible[kind]

    def group_actors(self, kind: str) -> list:
        """Actors of one datum group: origin 1, axes 3, planes 6 (fill+border)."""
        if kind not in _GROUP_ORDER:
            raise ValueError(f"unknown datum kind: {kind!r}")
        return list(self._groups[kind])

    def all_actors(self) -> list:
        """Every actor owned by this datum display."""
        actors: list = []
        for kind in _GROUP_ORDER:
            actors.extend(self._groups[kind])
        return actors

    def set_size(self, half_extent: float, marker_extent: float | None = None) -> None:
        """Rebuild the datum geometry for a new half extent.

        ``marker_extent`` is the size of the model (``None``: no model). The
        origin sphere is sized from it when it is smaller than
        ``half_extent``, so it does not swallow a small part.
        """
        value = float(half_extent)
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(
                f"half_extent must be a finite positive number, got {half_extent!r}"
            )
        marker = None if marker_extent is None else float(marker_extent)
        if marker is not None and not (math.isfinite(marker) and marker > 0.0):
            raise ValueError(
                f"marker_extent must be a finite positive number, got {marker_extent!r}"
            )
        if value == self._half_extent and marker == self._marker_extent:
            return
        self._half_extent = value
        self._marker_extent = marker
        self._remove_from_renderer()
        self._build()
