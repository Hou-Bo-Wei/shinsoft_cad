"""The VTK classes the GUI uses, imported from their own modules instead of the ``vtk`` aggregator.

``import vtk`` loads every VTK module (web, volume rendering, ...), which costs start-up time and
~150 MB in the packaged build.  GUI files do ``from shincad.gui import vtk_api as vtk`` and use the
same names.  A class that is missing here shows up as an AttributeError (and in the selftest), so
add new classes to this list, not a new ``import vtk``.
"""

from __future__ import annotations

# Imported for their side effects: they register the OpenGL render window, the Windows
# interactor, the FreeType text renderer and the default interactor styles with VTK's object factory.
import vtkmodules.vtkInteractionStyle  # noqa: F401
import vtkmodules.vtkRenderingFreeType  # noqa: F401
import vtkmodules.vtkRenderingOpenGL2  # noqa: F401
import vtkmodules.vtkRenderingUI  # noqa: F401
from vtkmodules.vtkCommonCore import VTK_DOUBLE, VTK_UNSIGNED_CHAR, vtkFloatArray, vtkObject, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkImageData, vtkPolyData
from vtkmodules.vtkCommonMath import vtkMatrix4x4
from vtkmodules.vtkFiltersCore import vtkFeatureEdges, vtkPolyDataNormals, vtkTubeFilter
from vtkmodules.vtkFiltersSources import vtkSphereSource
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleUser
from vtkmodules.vtkInteractionWidgets import vtkOrientationMarkerWidget
from vtkmodules.vtkIOImage import vtkPNGWriter
from vtkmodules.vtkRenderingAnnotation import vtkAxesActor
from vtkmodules.vtkRenderingCore import (
    vtkActor,
    vtkActor2D,
    vtkBillboardTextActor3D,
    vtkCamera,
    vtkCoordinate,
    vtkLightKit,
    vtkPolyDataMapper,
    vtkPolyDataMapper2D,
    vtkRenderer,
    vtkRenderWindow,
    vtkRenderWindowInteractor,
    vtkTextActor,
    vtkTexture,
    vtkWindowToImageFilter,
)

# Wave AG (剖面視角, 評估 colour displays)
from vtkmodules.vtkCommonCore import vtkLookupTable, vtkUnsignedCharArray
from vtkmodules.vtkCommonDataModel import vtkPlane
from vtkmodules.vtkFiltersCore import vtkCleanPolyData, vtkCutter, vtkStripper
from vtkmodules.vtkFiltersGeneral import vtkContourTriangulator
from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor

__all__ = [
    "vtkCleanPolyData", "vtkContourTriangulator", "vtkCutter", "vtkLookupTable", "vtkPlane", "vtkScalarBarActor",
    "vtkStripper", "vtkUnsignedCharArray",
    "VTK_DOUBLE", "VTK_UNSIGNED_CHAR", "vtkActor", "vtkActor2D", "vtkAxesActor", "vtkBillboardTextActor3D",
    "vtkCamera", "vtkCellArray", "vtkCoordinate", "vtkTextActor", "vtkLightKit", "vtkFeatureEdges", "vtkFloatArray", "vtkImageData", "vtkInteractorStyleUser",
    "vtkMatrix4x4", "vtkObject", "vtkOrientationMarkerWidget", "vtkPNGWriter", "vtkPoints", "vtkPolyData",
    "vtkPolyDataMapper", "vtkPolyDataMapper2D", "vtkPolyDataNormals", "vtkRenderWindow",
    "vtkRenderWindowInteractor", "vtkRenderer", "vtkSphereSource", "vtkTexture", "vtkTubeFilter",
    "vtkWindowToImageFilter",
]
