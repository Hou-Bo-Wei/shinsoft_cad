"""3D display of cosmetic threads: dashed circles at both ends of the thread and dashed lines along it."""

from __future__ import annotations

import math

from shincad.core.thread_features import ThreadMark
from shincad.gui import vtk_api as vtk

Vec3 = tuple[float, float, float]
THREAD_COLOR = (0.10, 0.45, 0.20)
_CIRCLE_DASHES = 24
_AXIAL_LINES = 4


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _frame(axis: Vec3) -> tuple[Vec3, Vec3]:
    helper = (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(axis, helper))
    return u, _cross(axis, u)


def thread_segments(mark: ThreadMark) -> list[tuple[Vec3, Vec3]]:
    """The dashes of one mark as 3D segments (circle dashes at the ends and dashes along the length)."""
    axis = _unit(mark.axis)
    u, v = _frame(axis)
    surface = (mark.major if not mark.internal else mark.minor) / 2.0
    segments: list[tuple[Vec3, Vec3]] = []

    def point(centre: Vec3, radius: float, angle: float) -> Vec3:
        c, s = math.cos(angle), math.sin(angle)
        return tuple(centre[i] + radius * (c * u[i] + s * v[i]) for i in range(3))  # type: ignore[return-value]

    def circle(centre: Vec3, radius: float) -> None:
        for k in range(_CIRCLE_DASHES):
            a0 = 2.0 * math.pi * k / _CIRCLE_DASHES
            segments.append((point(centre, radius, a0), point(centre, radius, a0 + 2.0 * math.pi * 0.6 / _CIRCLE_DASHES)))

    circle(mark.origin, surface)
    if mark.internal:  # the outer ring of the thread on the face the hole opens in
        circle(mark.origin, mark.major / 2.0)
    circle(mark.end, surface)
    dashes = max(4, int(mark.length / max(mark.major * 0.35, 0.4)))
    for line in range(_AXIAL_LINES):
        angle = 2.0 * math.pi * line / _AXIAL_LINES + math.pi / 4.0
        for k in range(dashes):
            t0, t1 = mark.length * k / dashes, mark.length * (k + 0.6) / dashes
            a = tuple(mark.origin[i] + axis[i] * t0 for i in range(3))
            b = tuple(mark.origin[i] + axis[i] * t1 for i in range(3))
            segments.append((point(a, surface, angle), point(b, surface, angle)))  # type: ignore[arg-type]
    return segments


class ThreadDisplay:
    """Draws the cosmetic threads of the part (one actor for all of them)."""

    def __init__(self, renderer: vtk.vtkRenderer) -> None:
        self._renderer = renderer
        self._actor: vtk.vtkActor | None = None
        self.marks: list[ThreadMark] = []
        self._visible = True

    @property
    def actors(self) -> list[vtk.vtkActor]:
        return [self._actor] if self._actor is not None else []

    def set_marks(self, marks: list[ThreadMark]) -> None:
        """Replace everything drawn."""
        if self._actor is not None:
            self._renderer.RemoveActor(self._actor)
            self._actor = None
        self.marks = list(marks)
        segments = [segment for mark in marks for segment in thread_segments(mark)]
        if not segments:
            return
        points = vtk.vtkPoints()
        cells = vtk.vtkCellArray()
        for a, b in segments:
            first = points.GetNumberOfPoints()
            points.InsertNextPoint(*a)
            points.InsertNextPoint(*b)
            cells.InsertNextCell(2)
            cells.InsertCellPoint(first)
            cells.InsertCellPoint(first + 1)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(cells)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*THREAD_COLOR)
        props.SetLighting(False)
        props.SetLineWidth(1.6)
        actor.SetUseBounds(0)
        actor.SetPickable(False)
        actor.SetVisibility(self._visible)
        self._renderer.AddActor(actor)
        self._actor = actor

    def set_visible(self, visible: bool) -> None:
        self._visible = bool(visible)
        if self._actor is not None:
            self._actor.SetVisibility(self._visible)
