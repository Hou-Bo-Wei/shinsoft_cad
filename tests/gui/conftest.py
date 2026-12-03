"""GUI test configuration.

Note: no QT_QPA_PLATFORM override here. The offscreen platform cannot create
the OpenGL context needed by QVTKRenderWindowInteractor, so main-window tests
run on the default platform with real windows. Scene/app tests use their own
offscreen vtkRenderWindow and are unaffected by the Qt platform.
"""

import os
import sys
from pathlib import Path

import pytest

# assembly tests (engine and GUI) share their part builders
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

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


@pytest.fixture(autouse=True)
def _chat_panel_never_reads_real_settings(monkeypatch):
    """The AI chat panel must not look at the developer's real key, key file or config in any test."""
    try:
        from shincad.gui import chat_panel
    except ImportError:
        return
    monkeypatch.setattr(chat_panel, "_default_key_check", lambda: False)
    monkeypatch.setattr(chat_panel, "_default_model_name", lambda: "")


@pytest.fixture(autouse=True)
def _new_document_dialog_never_blocks(monkeypatch):
    """The 新建 dialog is modal; tests that trigger the new action get a part unless they choose otherwise."""
    try:
        from shincad.gui import windows
    except ImportError:
        return
    monkeypatch.setattr(windows, "ask_new_kind", lambda parent: "part")


@pytest.fixture(autouse=True)
def _user_data_folder_is_private(monkeypatch, tmp_path_factory):
    """Options, the recent-files list and the autosave folder live in a folder of their own in every test (never the real one)."""
    monkeypatch.setenv("SHINCAD_DATA_DIR", str(tmp_path_factory.mktemp("shincad_data")))
    yield
