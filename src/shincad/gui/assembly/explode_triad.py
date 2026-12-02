"""The arrows drawn at the selected components while an explode step is made (SolidWorks' move triad).

Each arrow is a line from the anchor along an axis with a V-shaped head; the chosen axis is drawn solid,
the others faded. The pointer hits an arrow when it is close to it on screen, and dragging along it gives
the distance as the point of the arrow's line nearest to the mouse ray.
"""

from __future__ import annotations

import numpy as np

from shincad.gui import vtk_api as vtk
from shincad.gui.pick_scene import View

__all__ = ["AXIS_COLORS", "ExplodeTriad", "closest_line_parameter"]

AXIS_COLORS = {"x": (0.85, 0.10, 0.10), "y": (0.10, 0.65, 0.10), "z": (0.15, 0.25, 0.90), "ref": (0.90, 0.50, 0.05)}
HIT_PX = 10.0
HEAD_RATIO = 0.12


def closest_line_parameter(ray_origin: np.ndarray, ray_dir: np.ndarray, point: np.ndarray, direction: np.ndarray) -> float | None:
    """Parameter ``t`` of ``point + t * direction`` nearest to the ray (``None`` when they are parallel)."""
    w0 = ray_origin - point
    b = float(ray_dir @ direction)
    denominator = 1.0 - b * b
    if abs(denominator) < 1e-9:
        return None
    d, e = float(ray_dir @ w0), float(direction @ w0)
    return (e - b * d) / denominator


class ExplodeTriad:
    """Drawn in the viewport's renderer; ``visible`` is False until :meth:`show` is called."""

    def __init__(self, viewport) -> None:  # type: ignore[no-untyped-def]
        self.viewport = viewport
        self._renderer = viewport.scene.renderer
        self._actors: list[vtk.vtkActor] = []
        self.anchor: np.ndarray | None = None
        self.length = 1.0
        #: name -> unit direction of each arrow shown
        self.axes: dict[str, np.ndarray] = {}
        self.active: str | None = None

    @property
    def visible(self) -> bool:
        return self.anchor is not None

    def show(self, anchor: np.ndarray, length: float, axes: dict[str, np.ndarray], active: str | None) -> None:
        self.hide(render=False)
        self.anchor = np.array(anchor, dtype=float)
        self.length = float(length)
        self.axes = {k: np.array(v, dtype=float) / np.linalg.norm(v) for k, v in axes.items()}
        self.active = active
        for name, direction in self.axes.items():
            self._add_arrow(name, direction)
        self.viewport.render()

    def hide(self, *, render: bool = True) -> None:
        for actor in self._actors:
            self._renderer.RemoveActor(actor)
        self._actors = []
        self.anchor = None
        self.axes = {}
        self.active = None
        if render:
            self.viewport.render()

    def _add_arrow(self, name: str, direction: np.ndarray) -> None:
        assert self.anchor is not None
        tip = self.anchor + direction * self.length
        helper = np.array([0.0, 0.0, 1.0]) if abs(direction[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        side = np.cross(direction, helper)
        side /= np.linalg.norm(side)
        back = tip - direction * self.length * HEAD_RATIO * 2
        wing = side * self.length * HEAD_RATIO
        points = vtk.vtkPoints()
        for p in (self.anchor, tip, back + wing, back - wing):
            points.InsertNextPoint(*[float(c) for c in p])
        cells = vtk.vtkCellArray()
        for a, b in ((0, 1), (1, 2), (1, 3)):
            cells.InsertNextCell(2)
            cells.InsertCellPoint(a)
            cells.InsertCellPoint(b)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(cells)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*AXIS_COLORS.get(name, AXIS_COLORS["ref"]))
        props.SetLighting(False)
        chosen = name == self.active
        props.SetLineWidth(4.0 if chosen else 2.0)
        props.SetOpacity(1.0 if chosen else 0.45)
        actor.SetUseBounds(0)
        actor.SetPickable(False)
        self._renderer.AddActor(actor)
        self._actors.append(actor)

    # -- hit testing ---------------------------------------------------------------------------

    def pick_axis(self, x: float, y_top: float) -> str | None:
        """Name of the arrow under the pixel (display coordinates, y from the top), else ``None``."""
        if self.anchor is None:
            return None
        view = View(self._renderer)
        cursor = np.array([x, view.height - 1 - y_top], dtype=float)
        best: tuple[float, str] | None = None
        for name, direction in self.axes.items():
            ends = np.array([self.anchor, self.anchor + direction * self.length])
            xy, depth = view.project(ends)
            if np.any(depth <= 1e-6):
                continue
            a, b = xy[0], xy[1]
            ab = b - a
            span = float(ab @ ab)
            t = 0.0 if span < 1e-9 else max(0.0, min(1.0, float((cursor - a) @ ab) / span))
            distance = float(np.linalg.norm(cursor - (a + t * ab)))
            if distance <= HIT_PX and (best is None or distance < best[0]):
                best = (distance, name)
        return None if best is None else best[1]

    def parameter_at(self, x: float, y_top: float, name: str) -> float | None:
        """Millimetres along arrow ``name`` (from the anchor) nearest to the mouse ray."""
        if self.anchor is None or name not in self.axes:
            return None
        view = View(self._renderer)
        origin, direction = view.ray(x, view.height - 1 - y_top)
        return closest_line_parameter(origin, direction, self.anchor, self.axes[name])
