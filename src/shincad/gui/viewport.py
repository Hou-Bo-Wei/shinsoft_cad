"""3D viewport widget embedding a VTK render window in Qt."""

from __future__ import annotations

import numpy as np
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget
import vtk

from shincad.gui.camera import CadInteractorStyle, pan, zoom_at
from shincad.gui.scene import Scene

#: Earlier camera states kept for 上一個視角.
VIEW_HISTORY_LIMIT = 40
#: Milliseconds the camera must rest before its state counts as a view of its own.
VIEW_SETTLE_MS = 300
#: A box-zoom rectangle smaller than this (pixels) is taken for a click.
BOX_ZOOM_MIN_PX = 6


class ViewportWidget(QWidget):
    """Center widget of the main window: interactive 3D view."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.scene = Scene()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._vtk_widget = QVTKRenderWindowInteractor(self)
        layout.addWidget(self._vtk_widget)
        self._vtk_widget.GetRenderWindow().AddRenderer(self.scene.renderer)
        self._interactor = self._vtk_widget.GetRenderWindow().GetInteractor()
        self._style = CadInteractorStyle()
        self._style.attach(self._interactor, self.scene.renderer)
        self._vtk_widget.Initialize()
        # Single deferred-refit timer owned for the widget's whole life; a
        # timer created only inside resizeEvent could still be pending when
        # the window closes, firing after Finalize() and crashing in GL.
        self._pending_refit = QTimer(self)
        self._pending_refit.setSingleShot(True)
        self._pending_refit.timeout.connect(self._complete_refit)
        self._finalized = False
        self._init_view_history()
        self._init_box_zoom()

        self._axes_marker = vtk.vtkOrientationMarkerWidget()
        axes = vtk.vtkAxesActor()
        axes.SetShaftTypeToCylinder()
        axes.SetTipTypeToCone()
        axes.SetXAxisLabelText("X")
        axes.SetYAxisLabelText("Y")
        axes.SetZAxisLabelText("Z")
        self._axes_marker.SetOrientationMarker(axes)
        self._axes_marker.SetViewport(0.0, 0.0, 0.22, 0.32)
        self._axes_marker.SetInteractor(self._interactor)
        self._axes_marker.SetDefaultRenderer(self.scene.renderer)
        self._axes_marker.EnabledOn()
        self._axes_marker.InteractiveOff()
        self._axes_marker.SetZoom(1.6)
        # Otherwise typing 'i' in the viewport switches the triad off.
        self._axes_marker.KeyPressActivationOff()
        # an empty document shows the default datum extent, not VTK's 1 mm default camera
        self.scene.reset_camera_iso()

    @property
    def input_widget(self) -> QWidget:
        """The embedded VTK widget that receives the mouse and keyboard events."""
        return self._vtk_widget

    @property
    def interaction_style(self) -> CadInteractorStyle:
        """The mouse style (its ``on_left_click`` / ``on_hover`` callbacks drive 3D picking)."""
        return self._style

    @property
    def camera_held(self) -> bool:
        """True while the camera is app/user controlled (resizes then keep it where it is)."""
        return self._style.user_manipulated

    @camera_held.setter
    def camera_held(self, value: bool) -> None:
        self._style.user_manipulated = value

    def frame_bounds(self, bounds: tuple[float, float, float, float, float, float]) -> None:
        """Isometric view fitted to ``bounds`` (for content that is not a model shape)."""
        self.scene.set_view("iso")
        self.scene.renderer.ResetCamera(*bounds)
        self.scene.refresh_clipping_range()
        self._style.user_manipulated = False
        self.render()

    # -- view history (上一個視角) -----------------------------------------------------------

    def _init_view_history(self) -> None:
        self._view_stack: list[tuple] = []
        self._view_restoring = False
        self._view_timer = QTimer(self)
        self._view_timer.setSingleShot(True)
        self._view_timer.setInterval(VIEW_SETTLE_MS)
        self._view_timer.timeout.connect(self._commit_view)
        self.scene.renderer.GetActiveCamera().AddObserver("ModifiedEvent", self._camera_changed)
        self._view_now: tuple | None = self._camera_state()

    def _camera_state(self) -> tuple:
        camera = self.scene.renderer.GetActiveCamera()
        return (
            tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()), tuple(camera.GetViewUp()),
            camera.GetParallelScale(), bool(camera.GetParallelProjection()),
        )

    @staticmethod
    def _same_state(a: tuple, b: tuple) -> bool:
        flat = lambda s: np.hstack([s[0], s[1], s[2], s[3]])  # noqa: E731
        return a[4] == b[4] and bool(np.allclose(flat(a), flat(b), rtol=1e-6, atol=1e-6))

    def _camera_changed(self, *_args) -> None:  # type: ignore[no-untyped-def]
        if not self._view_restoring and not self._finalized:
            self._view_timer.start()

    def _commit_view(self) -> None:
        """The camera rested: the state before it becomes a view to go back to."""
        if self._finalized:
            return
        state = self._camera_state()
        if self._view_now is None:
            self._view_now = state
        elif not self._same_state(state, self._view_now):
            self._view_stack.append(self._view_now)
            del self._view_stack[:-VIEW_HISTORY_LIMIT]
            self._view_now = state

    def can_go_back(self) -> bool:
        self._view_timer.stop()
        self._commit_view()
        return bool(self._view_stack)

    def previous_view(self) -> bool:
        """上一個視角: restore the camera state before the last view change."""
        if not self.can_go_back():
            return False
        position, focal, up, scale, parallel = self._view_stack.pop()
        camera = self.scene.renderer.GetActiveCamera()
        self._view_restoring = True
        try:
            camera.SetPosition(*position)
            camera.SetFocalPoint(*focal)
            camera.SetViewUp(*up)
            camera.SetParallelProjection(parallel)
            camera.SetParallelScale(scale)
            self.scene.refresh_clipping_range()
        finally:
            self._view_restoring = False
        self._view_now = self._camera_state()
        self._style.user_manipulated = True
        self.render()
        return True

    # -- view commands ---------------------------------------------------------------------------

    def set_display_style(self, style: str) -> None:
        """顯示樣式 (see ``scene.DISPLAY_STYLES``)."""
        self.scene.set_display_style(style)
        self.render()

    def view_normal_to(self, normal: tuple[float, float, float], up: tuple[float, float, float] | None = None) -> None:
        """正視於: look at a plane from its ``normal`` side."""
        self.scene.set_view_normal(normal, up)
        self._style.user_manipulated = False
        self.render()

    # -- box zoom (局部放大) ---------------------------------------------------------------------

    def _init_box_zoom(self) -> None:
        self._box_active = False
        self._box_start: tuple[float, float] | None = None
        self._box_actor: vtk.vtkActor2D | None = None

    @property
    def box_zoom_active(self) -> bool:
        return self._box_active

    def begin_box_zoom(self) -> None:
        """局部放大: the next left-button drag draws a rectangle that is zoomed to."""
        if self._box_active:
            return
        self._box_active = True
        self._box_start = None
        self._vtk_widget.installEventFilter(self)
        self._vtk_widget.setCursor(Qt.CursorShape.CrossCursor)

    def cancel_box_zoom(self) -> None:
        if not self._box_active:
            return
        self._box_active = False
        self._box_start = None
        self._vtk_widget.removeEventFilter(self)
        self._vtk_widget.unsetCursor()
        self._show_box(None)

    def zoom_to_rect(self, x0: float, y0: float, x1: float, y1: float) -> bool:
        """Zoom so the rectangle (device pixels, y from the bottom) fills the view."""
        renderer = self.scene.renderer
        width, height = renderer.GetRenderWindow().GetSize()
        rw, rh = abs(x1 - x0), abs(y1 - y0)
        if width <= 0 or height <= 0 or rw < 1 or rh < 1:
            return False
        camera = renderer.GetActiveCamera()
        pan(camera, renderer, width / 2.0 - (x0 + x1) / 2.0, height / 2.0 - (y0 + y1) / 2.0)
        zoom_at(camera, renderer, width / 2.0, height / 2.0, min(width / rw, height / rh))
        self.scene.refresh_clipping_range()
        self._style.user_manipulated = True
        self.render()
        return True

    def _show_box(self, rect: tuple[float, float, float, float] | None) -> None:
        renderer = self.scene.renderer
        if self._box_actor is not None:
            renderer.RemoveActor2D(self._box_actor)
            self._box_actor = None
        if rect is not None:
            x0, y0, x1, y1 = rect
            points = vtk.vtkPoints()
            for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
                points.InsertNextPoint(x, y, 0.0)
            lines = vtk.vtkCellArray()
            lines.InsertNextCell(5)
            for i in (0, 1, 2, 3, 0):
                lines.InsertCellPoint(i)
            poly = vtk.vtkPolyData()
            poly.SetPoints(points)
            poly.SetLines(lines)
            mapper = vtk.vtkPolyDataMapper2D()
            mapper.SetInputData(poly)
            self._box_actor = vtk.vtkActor2D()
            self._box_actor.SetMapper(mapper)
            self._box_actor.GetProperty().SetColor(1.0, 0.55, 0.0)
            self._box_actor.GetProperty().SetLineWidth(2.0)
            renderer.AddActor2D(self._box_actor)
        self.render()

    def _device_point(self, event) -> tuple[float, float]:  # type: ignore[no-untyped-def]
        widget = self._vtk_widget
        ratio = widget.devicePixelRatioF()
        position = event.position()
        return position.x() * ratio, (widget.height() - position.y() - 1) * ratio

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if not self._box_active or obj is not self._vtk_widget:
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._box_start = self._device_point(event)
            return True
        if kind == QEvent.Type.MouseMove and self._box_start is not None:
            x, y = self._device_point(event)
            self._show_box((self._box_start[0], self._box_start[1], x, y))
            return True
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            start, self._box_start = self._box_start, None
            if start is None:
                return True
            x, y = self._device_point(event)
            self.cancel_box_zoom()
            if abs(x - start[0]) >= BOX_ZOOM_MIN_PX and abs(y - start[1]) >= BOX_ZOOM_MIN_PX:
                self.zoom_to_rect(start[0], start[1], x, y)
            return True
        return False

    def show_shape(self, shape) -> None:  # type: ignore[no-untyped-def]
        self.scene.show_shape(shape)
        self.scene.reset_camera_iso()
        self._style.user_manipulated = False
        self.render()

    def set_shape(self, shape, *, fit: bool) -> None:  # type: ignore[no-untyped-def]
        """Replace the displayed shape (None clears); the camera moves only when ``fit``."""
        self.scene.clear()
        if shape is not None:
            self.scene.show_shape(shape)
        if fit:
            self.scene.reset_camera_iso()
            self._style.user_manipulated = False
        self.render()

    def set_preview(self, shape) -> None:  # type: ignore[no-untyped-def]
        """Translucent preview of a feature result (None removes it)."""
        self.scene.set_preview(shape)
        self.render()

    def clear(self) -> None:
        self.scene.clear()
        self.render()

    def set_view(self, name: str) -> None:
        """Show a standard view (front/back/left/right/top/bottom/iso)."""
        self.scene.set_view(name)
        self._style.user_manipulated = False
        self.render()

    def fit_all(self) -> None:
        """Zoom to contents, keeping the current view direction."""
        self.scene.fit()
        self._style.user_manipulated = False
        self.render()

    def iso_view(self) -> None:
        """Isometric view (Z up) fitted to contents."""
        self.scene.reset_camera_iso()
        self._style.user_manipulated = False
        self.render()

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        if self._finalized:
            return
        # One deferred callback owns post-resize work for both camera
        # states: the clipping range depends on the window aspect (the
        # frustum side planes used by camera.reset_clipping_range), so it
        # must be recomputed after the embedded render window has settled
        # at its new size, even when the camera is under user control.
        self._pending_refit.start(0)  # type: ignore[union-attr]

    def _complete_refit(self) -> None:
        if self._finalized:
            return
        if self._style.user_manipulated:
            # The camera stays where the user put it; only the clipping range
            # depends on the new aspect.
            self.scene.refresh_clipping_range()
        else:
            # Refit so the framing contract holds at the new aspect. Deferred
            # with a zero-timer: Qt may run the parent resizeEvent before the
            # QVTK render window observes its new size, which would compute
            # the framing from a stale aspect; the deferred call also
            # coalesces a resize burst into one refit.
            self.scene.fit()
        # Qt may already have painted with the old camera state.
        self.render()

    def set_axes_marker_visible(self, visible: bool) -> None:
        """Show or hide the corner orientation axes marker."""
        if visible:
            self._axes_marker.EnabledOn()
        else:
            self._axes_marker.EnabledOff()
        self.render()

    DATUM_KINDS = ("origin", "planes", "axes", "reference")

    def set_datum_visible(self, kind: str, visible: bool) -> None:
        """Toggle one datum display group ("reference": all reference geometry) and redraw."""
        if kind == "reference":
            self.scene.reference.set_master_visible(visible)
        else:
            self.scene.datum.set_visible(kind, visible)
        # Visibility changes alter which actors the near/far planes must
        # cover, so they are recomputed before drawing.
        self.scene.refresh_clipping_range()
        self.render()

    def is_datum_visible(self, kind: str) -> bool:
        """Visibility flag of one datum display group."""
        if kind == "reference":
            return self.scene.reference.master_visible
        return self.scene.datum.is_visible(kind)

    def render(self) -> None:
        if self._finalized:
            return
        self._vtk_widget.GetRenderWindow().Render()

    def finalize(self) -> None:
        """Release the VTK render window; safe to call more than once."""
        if self._finalized:
            return
        self._finalized = True
        self._pending_refit.stop()  # type: ignore[union-attr]
        self._view_timer.stop()
        # Qt still delivers input and paint events to the embedded VTK widget
        # (e.g. when the window is shown again) without going through this
        # class; acting on them after Finalize() is an access violation.
        self._interactor.Disable()
        self._interactor.EnableRenderOff()
        self._vtk_widget.Finalize()
