"""3D viewport widget embedding a VTK render window in Qt."""

from __future__ import annotations

from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from PySide6.QtWidgets import QVBoxLayout, QWidget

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
        self._vtk_widget.GetRenderWindow().GetInteractor().SetInteractorStyle(
            vtkInteractorStyleTrackballCamera()
        )
        self._vtk_widget.Initialize()

    def show_shape(self, shape) -> None:  # type: ignore[no-untyped-def]
        self.scene.show_shape(shape)
        self.scene.reset_camera_iso()
        self.render()

    def clear(self) -> None:
        self.scene.clear()
        self.render()

    def fit_all(self) -> None:
        """Zoom to contents, keeping the current view direction."""
        self.scene.renderer.ResetCamera()
        self.scene.renderer.ResetCameraClippingRange()
        self.render()

    def iso_view(self) -> None:
        """Isometric view (Z up) fitted to contents."""
        self.scene.reset_camera_iso()
        self.render()

    def render(self) -> None:
        self._vtk_widget.GetRenderWindow().Render()

    def finalize(self) -> None:
        """Release the VTK render window; safe to call more than once."""
        self._vtk_widget.Finalize()
