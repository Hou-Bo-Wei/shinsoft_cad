"""GUI test configuration.

Note: no QT_QPA_PLATFORM override here. The offscreen platform cannot create
the OpenGL context needed by QVTKRenderWindowInteractor, so main-window tests
run on the default platform with real windows. Scene/app tests use their own
offscreen vtkRenderWindow and are unaffected by the Qt platform.
"""

import os

if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
    del os.environ["QT_QPA_PLATFORM"]
