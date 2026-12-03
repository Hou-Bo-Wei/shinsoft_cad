"""插入零組件: the chosen part follows the cursor as a translucent ghost until a click drops it (SolidWorks)."""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QPoint
from PySide6.QtGui import QCursor

from shincad.assembly.library import library
from shincad.gui.assembly.display import to_vtk_matrix
from shincad.gui.pick_scene import View
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

GHOST_COLOR = (0.45, 0.70, 0.95)
GHOST_OPACITY = 0.4
#: Looking at the model from this far above the ground (|view direction . Z|) the part is put on the ground plane;
#: from a nearly horizontal view it goes on the plane through the origin that faces the viewer instead.
GROUND_VIEW_LIMIT = 0.25


class InsertPlacement:
    """The ghost of the part being inserted and the maths of where a click at a pixel puts it.

    Where the part goes (its own origin lands there): on the face under the cursor when there is one, otherwise on the
    ground plane (Z = 0) when the view looks down onto it, otherwise on the plane through the assembly origin that
    faces the viewer.
    """

    def __init__(self, viewport: ViewportWidget, face_point) -> None:  # type: ignore[no-untyped-def]
        self.viewport = viewport
        #: ``(view, x, y_bottom) -> (component id, world point) | None`` of the picking scene.
        self._face_point = face_point
        self._actors: tuple | None = None
        self._active = False
        self._position: np.ndarray | None = None

    @property
    def active(self) -> bool:
        return self._active

    @property
    def position(self) -> list[float] | None:
        """Where the ghost is now (None: not shown yet because the cursor has not been over the view)."""
        return None if self._position is None else [float(v) for v in self._position]

    @property
    def visible(self) -> bool:
        return self._actors is not None and bool(self._actors[0].GetVisibility())

    # -- life -----------------------------------------------------------------------------------

    def begin(self, path: str) -> bool:
        """Show the ghost of the part file ``path``; False when it cannot be loaded (nothing to drop)."""
        self.end()
        shape, _error = library.load(path)
        if shape is None:
            return False
        scene = self.viewport.scene
        try:
            surface, edges = scene.show_shape(shape, color=GHOST_COLOR, specular=0.1)
        except Exception:  # noqa: BLE001  (no ghost is better than no insert)
            _logger.exception("could not draw the ghost of %s", path)
            self._active = True
            return True
        scene._extra_looks[id(surface)] = (GHOST_OPACITY, None, None)
        scene._apply_appearance()
        for actor in (surface, edges):
            actor.SetPickable(False)
        surface.SetVisibility(False)
        edges.SetVisibility(False)
        self._actors = (surface, edges)
        self._active = True
        self._position = None
        self._move_to_cursor()
        return True

    def end(self) -> None:
        if self._actors is not None:
            self.viewport.scene.remove_shape_actors(*self._actors)
            self._actors = None
            self.viewport.render()
        self._active = False
        self._position = None

    # -- following the cursor -------------------------------------------------------------------

    def position_at(self, x: float, y_top: float) -> list[float] | None:
        """World position for a click at pixel (x, y_top) of the view, or None when the ray misses every plane."""
        view = View(self.viewport.scene.renderer)
        y = view.height - 1 - y_top
        try:
            hit = self._face_point(view, x, y)
        except Exception:  # noqa: BLE001
            _logger.exception("could not read the point under the cursor")
            hit = None
        if hit is not None:
            return [float(v) for v in hit[1]]
        origin, direction = view.ray(x, y)
        if abs(float(view.direction[2])) > GROUND_VIEW_LIMIT:
            normal = np.array([0.0, 0.0, 1.0])
            anchor = np.zeros(3)
        else:
            normal, anchor = view.direction, np.zeros(3)
        denominator = float(direction @ normal)
        if abs(denominator) < 1e-9:
            return None
        t = float((anchor - origin) @ normal / denominator)
        if t <= 0.0:
            return None
        point = origin + direction * t
        return [float(point[0]), float(point[1]), float(point[2])]

    def on_move(self, x: float, y_top: float) -> bool:
        """The cursor moved over the view: bring the ghost along. True while a part is being placed."""
        if not self._active:
            return False
        position = self.position_at(x, y_top)
        if position is not None:
            self._show_at(np.array(position))
        return True

    def _move_to_cursor(self) -> None:
        """Start at the cursor when it is already over the view."""
        widget = self.viewport.input_widget
        local: QPoint = widget.mapFromGlobal(QCursor.pos())
        if widget.rect().contains(local):
            ratio = widget.devicePixelRatioF()
            self.on_move(local.x() * ratio, local.y() * ratio)

    def _show_at(self, position: np.ndarray) -> None:
        self._position = position
        if self._actors is None:
            return
        pose = np.eye(4)
        pose[:3, 3] = position
        matrix = to_vtk_matrix(pose)
        first = not self._actors[0].GetVisibility()
        for actor in self._actors:
            actor.SetUserMatrix(matrix)
        if first:  # the display style decides whether the outline shows too
            self.viewport.scene._apply_appearance()
        self.viewport.render()
