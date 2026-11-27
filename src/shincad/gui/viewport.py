"""3D viewport widget embedding a VTK render window in Qt."""

from __future__ import annotations

from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget
import vtk

from shincad.gui.camera import CadInteractorStyle
from shincad.gui.scene import Scene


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
        # Qt still delivers input and paint events to the embedded VTK widget
        # (e.g. when the window is shown again) without going through this
        # class; acting on them after Finalize() is an access violation.
        self._interactor.Disable()
        self._interactor.EnableRenderOff()
        self._vtk_widget.Finalize()
