"""3D viewport widget embedding a VTK render window in Qt."""

from __future__ import annotations

from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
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

    def show_shape(self, shape) -> None:  # type: ignore[no-untyped-def]
        self.scene.show_shape(shape)
        self.scene.reset_camera_iso()
        self.render()

    def clear(self) -> None:
        self.scene.clear()
        self.render()

    def set_view(self, name: str) -> None:
        """Show a standard view (front/back/left/right/top/bottom/iso)."""
        self.scene.set_view(name)
        self.render()

    def fit_all(self) -> None:
        """Zoom to contents, keeping the current view direction."""
        self.scene.fit()
        self.render()

    def iso_view(self) -> None:
        """Isometric view (Z up) fitted to contents."""
        self.scene.reset_camera_iso()
        self.render()

    def set_axes_marker_visible(self, visible: bool) -> None:
        """Show or hide the corner orientation axes marker."""
        if visible:
            self._axes_marker.EnabledOn()
        else:
            self._axes_marker.EnabledOff()
        self.render()

    DATUM_KINDS = ("origin", "planes", "axes")

    def set_datum_visible(self, kind: str, visible: bool) -> None:
        """Toggle one datum display group and redraw."""
        self.scene.datum.set_visible(kind, visible)
        self.render()

    def is_datum_visible(self, kind: str) -> bool:
        """Visibility flag of one datum display group."""
        return self.scene.datum.is_visible(kind)

    def render(self) -> None:
        self._vtk_widget.GetRenderWindow().Render()

    def finalize(self) -> None:
        """Release the VTK render window; safe to call more than once."""
        self._vtk_widget.Finalize()
