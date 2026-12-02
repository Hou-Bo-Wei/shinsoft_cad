"""Draws the components of an assembly: one pair of actors per component, moved by a 4x4 matrix."""

from __future__ import annotations

import logging

import cadquery
import numpy as np
from shincad.gui import vtk_api as vtk

from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

#: Colours handed out to the components in order (soft, distinguishable greys and blues).
PALETTE = (
    (0.62, 0.74, 0.88),
    (0.90, 0.78, 0.55),
    (0.62, 0.84, 0.66),
    (0.86, 0.66,  0.70),
    (0.74, 0.70, 0.88),
    (0.70, 0.82, 0.84),
)
OVERLAP_COLOR = (0.90, 0.15, 0.15)


def to_vtk_matrix(pose: np.ndarray) -> vtk.vtkMatrix4x4:
    matrix = vtk.vtkMatrix4x4()
    for row in range(4):
        for col in range(4):
            matrix.SetElement(row, col, float(pose[row, col]))
    return matrix


class AssemblyDisplay:
    """Keeps the viewport in step with the assembly: shapes only change when the part changes,
    poses are cheap (a matrix per actor), so dragging and animating never re-tessellate."""

    def __init__(self, viewport: ViewportWidget) -> None:
        self.viewport = viewport
        self.scene = viewport.scene
        self._items: dict[str, tuple[object, vtk.vtkActor, vtk.vtkActor]] = {}
        self._colors: dict[str, tuple[float, float, float]] = {}
        self._poses: dict[str, np.ndarray] = {}
        self._overlaps: list[tuple[vtk.vtkActor, vtk.vtkActor]] = []
        self.placed_shapes: dict[str, cadquery.Shape] = {}

    # -- content -----------------------------------------------------------------------------

    def sync(self, shapes: dict[str, cadquery.Shape | None], poses: dict[str, np.ndarray]) -> bool:
        """Show exactly the components in ``shapes`` (``None`` = nothing to draw) at ``poses``.

        Returns True when the set of drawn components or one of their shapes changed.
        """
        changed = False
        for cid in list(self._items):
            shape = shapes.get(cid)
            if shape is None or self._items[cid][0] is not shape:
                _, surface, edges = self._items.pop(cid)
                self.scene.remove_shape_actors(surface, edges)
                changed = True
        for cid, shape in shapes.items():
            if shape is None or cid in self._items:
                continue
            try:
                surface, edges = self.scene.show_shape(shape, color=self._color_of(cid))
            except Exception:  # noqa: BLE001  (one bad part must not blank the whole assembly)
                _logger.exception("could not display component %s", cid)
                continue
            self._items[cid] = (shape, surface, edges)
            changed = True
        self.set_poses(poses, render=False)
        self.scene.update_datum_size()
        return changed

    def _color_of(self, cid: str) -> tuple[float, float, float]:
        if cid not in self._colors:
            self._colors[cid] = PALETTE[len(self._colors) % len(PALETTE)]
        return self._colors[cid]

    def set_poses(self, poses: dict[str, np.ndarray], *, render: bool = True) -> None:
        """Move the drawn components (no re-tessellation)."""
        self._poses = {cid: np.array(p) for cid, p in poses.items()}
        for cid, (_, surface, edges) in self._items.items():
            pose = self._poses.get(cid)
            if pose is None:
                continue
            matrix = to_vtk_matrix(pose)
            surface.SetUserMatrix(matrix)
            edges.SetUserMatrix(matrix)
        if render:
            self.viewport.render()

    def poses(self) -> dict[str, np.ndarray]:
        return {cid: p.copy() for cid, p in self._poses.items()}

    def drawn(self) -> list[str]:
        return list(self._items)

    def clear(self) -> None:
        for _, surface, edges in self._items.values():
            self.scene.remove_shape_actors(surface, edges)
        self._items.clear()
        self.clear_overlaps()

    # -- interference marks ----------------------------------------------------------------------

    def show_overlaps(self, shapes: list[cadquery.Shape]) -> None:
        """Mark the shared regions of interfering components in red."""
        self.clear_overlaps()
        for shape in shapes:
            try:
                self._overlaps.append(self.scene.show_shape(shape, color=OVERLAP_COLOR, specular=0.0))
            except Exception:  # noqa: BLE001
                _logger.exception("could not display an interference")
        self.viewport.render()

    def clear_overlaps(self) -> None:
        for surface, edges in self._overlaps:
            self.scene.remove_shape_actors(surface, edges)
        self._overlaps.clear()

    @property
    def overlap_count(self) -> int:
        return len(self._overlaps)
