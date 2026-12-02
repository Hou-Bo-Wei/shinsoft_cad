"""3D display of reference geometry: translucent planes with a border, dashed axes."""

from __future__ import annotations

from dataclasses import dataclass

from shincad.gui import vtk_api as vtk

Vec3 = tuple[float, float, float]

PLANE_FILL = (0.35, 0.80, 0.80)
PLANE_BORDER = (0.05, 0.50, 0.55)
AXIS_COLOR = (0.60, 0.20, 0.80)
DASH_COUNT = 40


@dataclass(frozen=True)
class RefPlaneItem:
    feature_id: str
    origin: Vec3
    x_dir: Vec3
    y_dir: Vec3


@dataclass(frozen=True)
class RefAxisItem:
    feature_id: str
    origin: Vec3
    direction: Vec3


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def plane_corners(item: RefPlaneItem, center: Vec3, half: float) -> list[Vec3]:
    """Corners (loop order) of the plane square around the projection of ``center``."""
    rel = (center[0] - item.origin[0], center[1] - item.origin[1], center[2] - item.origin[2])
    u, v = _dot(rel, item.x_dir), _dot(rel, item.y_dir)
    base = tuple(item.origin[i] + u * item.x_dir[i] + v * item.y_dir[i] for i in range(3))
    corners = []
    for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        corners.append(
            tuple(base[i] + su * half * item.x_dir[i] + sv * half * item.y_dir[i] for i in range(3))
        )
    return corners  # type: ignore[return-value]


def axis_segment(item: RefAxisItem, center: Vec3, half: float) -> tuple[Vec3, Vec3]:
    """End points of the axis line, centred on the projection of ``center``."""
    rel = (center[0] - item.origin[0], center[1] - item.origin[1], center[2] - item.origin[2])
    t = _dot(rel, item.direction)
    mid = tuple(item.origin[i] + t * item.direction[i] for i in range(3))
    reach = 1.25 * half
    a = tuple(mid[i] - reach * item.direction[i] for i in range(3))
    b = tuple(mid[i] + reach * item.direction[i] for i in range(3))
    return a, b  # type: ignore[return-value]


def _prop_actor(poly: vtk.vtkPolyData, color, *, opacity: float = 1.0, width: float = 1.0, offset: bool) -> vtk.vtkActor:
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(poly)
    if offset:
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    props = actor.GetProperty()
    props.SetColor(*color)
    props.SetLighting(False)
    props.SetOpacity(opacity)
    props.SetLineWidth(width)
    actor.SetUseBounds(0)
    actor.SetPickable(False)
    return actor


class ReferenceDisplay:
    """Draws the visible reference planes and axes of the part."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self._renderer = renderer
        self._actors: list[vtk.vtkActor] = []
        self._master_visible = True
        self.planes: dict[str, list[Vec3]] = {}
        self.axes: dict[str, tuple[Vec3, Vec3]] = {}

    @property
    def actors(self) -> list[vtk.vtkActor]:
        return list(self._actors)

    def set_items(
        self,
        planes: list[RefPlaneItem],
        axes: list[RefAxisItem],
        center: Vec3,
        half: float,
    ) -> None:
        """Replace everything drawn; ``planes``/``axes`` are the items to show."""
        for actor in self._actors:
            self._renderer.RemoveActor(actor)
        self._actors = []
        self.planes = {}
        self.axes = {}
        for item in planes:
            corners = plane_corners(item, center, half)
            self.planes[item.feature_id] = corners
            self._add_plane(corners)
        for item in axes:
            segment = axis_segment(item, center, half)
            self.axes[item.feature_id] = segment
            self._add_axis(segment)

    def _add_plane(self, corners: list[Vec3]) -> None:
        points = vtk.vtkPoints()
        for corner in corners:
            points.InsertNextPoint(*corner)
        fill_cells = vtk.vtkCellArray()
        fill_cells.InsertNextCell(4)
        for i in range(4):
            fill_cells.InsertCellPoint(i)
        fill = vtk.vtkPolyData()
        fill.SetPoints(points)
        fill.SetPolys(fill_cells)
        border_cells = vtk.vtkCellArray()
        for i in range(4):
            border_cells.InsertNextCell(2)
            border_cells.InsertCellPoint(i)
            border_cells.InsertCellPoint((i + 1) % 4)
        border = vtk.vtkPolyData()
        border.SetPoints(points)
        border.SetLines(border_cells)
        for actor in (
            _prop_actor(fill, PLANE_FILL, opacity=0.12, offset=True),
            _prop_actor(border, PLANE_BORDER, opacity=0.8, width=1.5, offset=False),
        ):
            actor.SetVisibility(self._master_visible)
            self._renderer.AddActor(actor)
            self._actors.append(actor)

    def _add_axis(self, segment: tuple[Vec3, Vec3]) -> None:
        a, b = segment
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        # dashes are built by hand: the stipple pattern property is not reliable in VTK 9
        for i in range(DASH_COUNT):
            t0 = i / DASH_COUNT
            t1 = (i + 0.6) / DASH_COUNT
            first = points.GetNumberOfPoints()
            points.InsertNextPoint(*(a[k] + (b[k] - a[k]) * t0 for k in range(3)))
            points.InsertNextPoint(*(a[k] + (b[k] - a[k]) * t1 for k in range(3)))
            cells.InsertNextCell(2)
            cells.InsertCellPoint(first)
            cells.InsertCellPoint(first + 1)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(cells)
        actor = _prop_actor(poly, AXIS_COLOR, width=2.0, offset=False)
        actor.SetVisibility(self._master_visible)
        self._renderer.AddActor(actor)
        self._actors.append(actor)

    def set_master_visible(self, visible: bool) -> None:
        """Temporarily hide all reference geometry (the sketch editor does)."""
        self._master_visible = bool(visible)
        for actor in self._actors:
            actor.SetVisibility(self._master_visible)

    @property
    def master_visible(self) -> bool:
        return self._master_visible

    def clear(self) -> None:
        self.set_items([], [], (0.0, 0.0, 0.0), 1.0)


__all__ = [
    "RefAxisItem",
    "RefPlaneItem",
    "ReferenceDisplay",
    "axis_segment",
    "plane_corners",
]
