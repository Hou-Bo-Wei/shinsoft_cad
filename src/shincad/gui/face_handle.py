"""3D drag handle for 移動面 / 偏移面: an arrow on the picked planar face that is dragged along its normal.

While a 移動面 or 偏移面 form is open and its first picked face is planar, an arrow stands on that
face.  Dragging the arrow writes the distance into the form (``distance`` or ``translate``), so the
live preview follows the mouse; 確定 on the form commits it as one undo step like any typed value.
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt

from shincad.gui import vtk_api as vtk
from shincad.kernel.references import StaleReferenceError, resolve_face_reference
from shincad.kernel.topology import list_faces

if TYPE_CHECKING:
    from shincad.gui.main_window import MainWindow

Vec3 = tuple[float, float, float]

HANDLE_TYPES = ("move_face", "offset_face")
HANDLE_COLOR = (1.0, 0.55, 0.0)
HANDLE_HOT_COLOR = (1.0, 0.1, 0.1)
#: Arrow length as a fraction of the model's bounding-box diagonal.
LENGTH_FRACTION = 0.22
#: How close (device pixels) the mouse has to be to the arrow to grab it.
GRAB_PIXELS = 12.0
#: Minimum seconds between two live previews while dragging (the OCC rebuild is not free).
PREVIEW_INTERVAL = 0.15


def closest_param_on_line(origin: Vec3, direction: Vec3, ray_a: Vec3, ray_b: Vec3) -> float | None:
    """Parameter ``t`` of the point ``origin + t * direction`` closest to the ray through ``ray_a``, ``ray_b``.

    ``direction`` is a unit vector.  None when the ray is (nearly) parallel to the line.
    """
    u = direction
    v = tuple(b - a for a, b in zip(ray_a, ray_b))
    w = tuple(o - a for o, a in zip(origin, ray_a))
    uu = sum(x * x for x in u)
    uv = sum(x * y for x, y in zip(u, v))
    vv = sum(x * x for x in v)
    uw = sum(x * y for x, y in zip(u, w))
    vw = sum(x * y for x, y in zip(v, w))
    denominator = uu * vv - uv * uv
    if denominator < 1e-12 * max(uu * vv, 1e-300):
        return None
    return (uv * vw - vv * uw) / denominator


class FaceHandle(QObject):
    """Owns the arrow actor and the mouse handling; created once by the main window."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self._panel = window.property_panel
        self._viewport = window.viewport
        self._renderer = window.viewport.scene.renderer
        self._actor: vtk.vtkActor | None = None
        self.origin: Vec3 | None = None  # centre of the picked face
        self.normal: Vec3 = (0.0, 0.0, 1.0)  # outward unit normal
        self.length = 10.0
        self.distance = 0.0
        self.dragging = False
        self._grab_offset = 0.0
        self._last_preview = 0.0
        self._installed = False
        self._panel.mode_changed.connect(self.refresh)
        self._panel.preview_changed.connect(self._after_preview)
        window.selection.changed.connect(self._after_selection)
        self._viewport.input_widget.installEventFilter(self)
        self._installed = True

    # -- state ----------------------------------------------------------------------------------

    @property
    def visible(self) -> bool:
        return self._actor is not None

    def _face_target(self) -> tuple[Vec3, Vec3] | None:
        """Centre and outward normal of the first picked planar face of the open form."""
        panel = self._panel
        if panel.mode == "idle" or panel.feature_type_name not in HANDLE_TYPES:
            return None
        try:
            refs = panel.reference_box("faces").refs()
        except (KeyError, AssertionError):
            return None
        shape = self._window.controller.display_shape
        if not refs or shape is None:
            return None
        try:
            index = resolve_face_reference(shape, refs[0].get("selector"))
            info = list_faces(shape)[index]
        except (StaleReferenceError, IndexError, KeyError, ValueError):
            return None
        if info.normal is None:
            return None
        return tuple(info.center), tuple(info.normal)  # type: ignore[return-value]

    def refresh(self) -> None:
        """Show, move or remove the arrow to match the form (called when the form or its picks change)."""
        if self.dragging:
            return
        target = self._face_target()
        if target is None:
            self._remove()
            self.origin = None
            return
        centre, normal = target
        self.origin, self.normal = centre, normal
        self.distance = self._form_distance()
        self.length = self._arrow_length()
        self._rebuild()

    def _after_preview(self, _shape) -> None:  # type: ignore[no-untyped-def]
        if not self.dragging:
            self.refresh()

    def _after_selection(self, *_args) -> None:  # type: ignore[no-untyped-def]
        if not self.dragging:
            self.refresh()

    def _arrow_length(self) -> float:
        bounds = self._viewport.scene.renderer.ComputeVisiblePropBounds()
        if bounds[0] <= bounds[1]:
            diagonal = math.dist((bounds[0], bounds[2], bounds[4]), (bounds[1], bounds[3], bounds[5]))
            if diagonal > 0:
                return max(diagonal * LENGTH_FRACTION, 1.0)
        return 10.0

    def _form_distance(self) -> float:
        """The distance along the normal that the form currently holds."""
        panel = self._panel
        try:
            if panel.feature_type_name == "offset_face":
                return float(panel.field_value("distance"))
            translate = panel.field_value("translate")
            return float(sum(float(translate[i]) * self.normal[i] for i in range(3)))
        except (KeyError, TypeError, ValueError):
            return 0.0

    def _write_distance(self, distance: float) -> None:
        panel = self._panel
        self.distance = distance
        if panel.feature_type_name == "offset_face":
            panel.set_field("distance", round(distance, 3))
        else:
            panel.set_field("translate", [round(self.normal[i] * distance, 3) for i in range(3)])

    # -- the arrow ------------------------------------------------------------------------------

    def _base(self) -> Vec3:
        assert self.origin is not None
        return tuple(self.origin[i] + self.normal[i] * self.distance for i in range(3))  # type: ignore[return-value]

    def tip(self) -> Vec3:
        base = self._base()
        return tuple(base[i] + self.normal[i] * self.length for i in range(3))  # type: ignore[return-value]

    def _remove(self) -> None:
        if self._actor is not None:
            self._renderer.RemoveActor(self._actor)
            self._actor = None
            self._viewport.render()

    def _rebuild(self) -> None:
        if self._actor is not None:
            self._renderer.RemoveActor(self._actor)
            self._actor = None
        if self.origin is None:
            return
        base, tip = self._base(), self.tip()
        n = self.normal
        helper = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
        u = _unit(_cross(n, helper))
        v = _cross(n, u)
        head_length, head_radius = self.length * 0.28, self.length * 0.09
        neck = tuple(tip[i] - n[i] * head_length for i in range(3))
        points = vtk.vtkPoints()
        points.InsertNextPoint(*base)
        points.InsertNextPoint(*neck)
        points.InsertNextPoint(*tip)
        ring = 12
        for k in range(ring):
            a = 2.0 * math.pi * k / ring
            points.InsertNextPoint(*(neck[i] + head_radius * (math.cos(a) * u[i] + math.sin(a) * v[i]) for i in range(3)))
        lines = vtk.vtkCellArray()
        lines.InsertNextCell(2)
        lines.InsertCellPoint(0)
        lines.InsertCellPoint(1)
        polys = vtk.vtkCellArray()
        for k in range(ring):
            polys.InsertNextCell(3)
            polys.InsertCellPoint(2)
            polys.InsertCellPoint(3 + k)
            polys.InsertCellPoint(3 + (k + 1) % ring)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetLines(lines)
        poly.SetPolys(polys)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        props = actor.GetProperty()
        props.SetColor(*(HANDLE_HOT_COLOR if self.dragging else HANDLE_COLOR))
        props.SetLighting(False)
        props.SetLineWidth(4.0)
        actor.SetUseBounds(0)
        actor.SetPickable(False)
        self._renderer.AddActor(actor)
        self._actor = actor
        self._viewport.render()

    # -- projection -----------------------------------------------------------------------------

    def _display(self, point: Vec3) -> tuple[float, float]:
        self._renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
        self._renderer.WorldToDisplay()
        x, y, _ = self._renderer.GetDisplayPoint()
        return x, y

    def _ray(self, x: float, y: float) -> tuple[Vec3, Vec3]:
        points = []
        for z in (0.0, 1.0):
            self._renderer.SetDisplayPoint(x, y, z)
            self._renderer.DisplayToWorld()
            w = self._renderer.GetWorldPoint()
            points.append((w[0] / w[3], w[1] / w[3], w[2] / w[3]))
        return points[0], points[1]

    def _distance_to_arrow(self, x: float, y: float) -> float:
        """Screen distance (device pixels) from (x, y) to the arrow segment."""
        ax, ay = self._display(self._base())
        bx, by = self._display(self.tip())
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        t = 0.0 if length_sq < 1e-9 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length_sq))
        return math.hypot(x - (ax + t * dx), y - (ay + t * dy))

    def _param_at(self, x: float, y: float) -> float | None:
        assert self.origin is not None
        ray_a, ray_b = self._ray(x, y)
        return closest_param_on_line(self.origin, self.normal, ray_a, ray_b)

    # -- dragging (device pixels, y up, like VTK) -----------------------------------------------

    def hit(self, x: float, y: float) -> bool:
        return self.visible and self.origin is not None and self._distance_to_arrow(x, y) <= GRAB_PIXELS

    def begin_drag(self, x: float, y: float) -> bool:
        """Grab the arrow at (x, y); False when the mouse is not on it."""
        if not self.hit(x, y):
            return False
        t = self._param_at(x, y)
        if t is None:
            return False
        self.dragging = True
        self._grab_offset = t - self.distance
        self._rebuild()
        return True

    def drag_to(self, x: float, y: float, *, force_preview: bool = False) -> None:
        if not self.dragging:
            return
        t = self._param_at(x, y)
        if t is None:
            return
        self._write_distance(t - self._grab_offset)
        self._rebuild()
        now = time.monotonic()
        if force_preview or now - self._last_preview >= PREVIEW_INTERVAL:
            self._last_preview = now
            self._panel.refresh_preview()

    def end_drag(self) -> None:
        if not self.dragging:
            return
        self.dragging = False
        self._panel.refresh_preview()
        self._rebuild()

    # -- Qt events ------------------------------------------------------------------------------

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is not self._viewport.input_widget or not self.visible or self._viewport.box_zoom_active:
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            x, y = self._viewport._device_point(event)
            return self.begin_drag(x, y)
        if kind == QEvent.Type.MouseMove:
            x, y = self._viewport._device_point(event)
            if self.dragging:
                self.drag_to(x, y)
                return True
            widget = self._viewport.input_widget
            if self.hit(x, y):
                widget.setCursor(Qt.CursorShape.SizeAllCursor)
            elif widget.cursor().shape() == Qt.CursorShape.SizeAllCursor:
                widget.unsetCursor()
            return False
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton and self.dragging:
            x, y = self._viewport._device_point(event)
            self.drag_to(x, y, force_preview=True)
            self.end_drag()
            return True
        return False


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
