"""GUI test configuration.

Note: no QT_QPA_PLATFORM override here. The offscreen platform cannot create
the OpenGL context needed by QVTKRenderWindowInteractor, so main-window tests
run on the default platform with real windows. Scene/app tests use their own
offscreen vtkRenderWindow and are unaffected by the Qt platform.
"""

import os

import pytest

if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
    del os.environ["QT_QPA_PLATFORM"]

# View changes are instant in tests (deterministic camera); animation tests switch it on themselves.
os.environ.setdefault("SHINCAD_VIEW_ANIMATION", "0")


@pytest.fixture(scope="session", autouse=True)
def _windows_on_secondary_screen():
    """Keep real test windows off the monitor the developer is working on."""
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        yield
        return
    from screen_placement import install

    app = QApplication.instance() or QApplication([])
    install(app)
    yield
