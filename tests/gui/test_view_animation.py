"""Wave G: animated view changes (real Qt / VTK window on the secondary screen)."""

from __future__ import annotations

import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.view_interp import read_camera  # noqa: E402
from test_sketch_editor import _pump, _start  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    win = MainWindow(QSettings(str(tmp_path / "shincad.ini"), QSettings.Format.IniFormat))
    win.resize(1100, 760)
    win.show()
    _pump(qapp, 8)
    win.sketch_editor.confirm_discard = lambda: True
    sketch_id = add_sketch(win.controller, "top")
    add_extrude(win.controller, sketch_id, 10)
    _pump(qapp, 4)
    win.viewport.view_animation_enabled = True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def _wait_animation(qapp, viewport, timeout=3.0):
    end = time.monotonic() + timeout
    while viewport.view_animating and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    assert not viewport.view_animating


def _state(viewport):
    return read_camera(viewport.scene.renderer.GetActiveCamera())


def test_animation_is_off_by_default_in_tests_and_on_in_a_fresh_viewport(qapp, tmp_path, monkeypatch):
    monkeypatch.delenv("SHINCAD_VIEW_ANIMATION", raising=False)
    win = MainWindow(QSettings(str(tmp_path / "x.ini"), QSettings.Format.IniFormat))
    try:
        assert win.viewport.view_animation_enabled  # SolidWorks-like default
        assert win.view_animation_action.isChecked()
    finally:
        win.close()


def test_standard_view_animates_and_ends_exactly_at_the_target(qapp, window):
    vp = window.viewport
    vp.set_view("front")
    _wait_animation(qapp, vp)
    start = _state(vp)
    vp.set_view("top")
    assert vp.view_animating
    middle_frames = []
    end = time.monotonic() + 3
    while vp.view_animating and time.monotonic() < end:
        qapp.processEvents()
        middle_frames.append(_state(vp))
        time.sleep(0.01)
    final = _state(vp)
    assert vp.view_animator.frames >= 3
    # it really passed through different intermediate orientations
    directions = {tuple(np.round(s.direction, 2)) for s in middle_frames}
    assert len(directions) >= 3
    for s in middle_frames:
        assert abs(np.linalg.norm(s.up) - 1.0) < 1e-6 and np.all(np.isfinite(s.position))
    # the end state equals what an instant change gives
    vp.view_animation_enabled = False
    vp.set_view("front")
    vp.set_view("top")
    instant = _state(vp)
    np.testing.assert_allclose(final.position, instant.position, atol=1e-6)
    np.testing.assert_allclose(final.up, instant.up, atol=1e-6)
    assert not np.allclose(start.position, final.position)


def test_disabled_animation_applies_at_once(qapp, window):
    vp = window.viewport
    vp.view_animation_enabled = False
    vp.set_view("right")
    assert not vp.view_animating
    assert tuple(np.round(_state(vp).direction, 3)) == (-1.0, 0.0, 0.0)


def test_new_view_command_retargets_from_the_current_state(qapp, window):
    vp = window.viewport
    vp.set_view("front")
    _wait_animation(qapp, vp)
    vp.set_view("top")
    for _ in range(6):
        qapp.processEvents()
        time.sleep(0.02)
    midway = _state(vp)
    vp.set_view("right")
    assert vp.view_animating
    # no jump back to the "front" start: the first frame continues from where it was
    qapp.processEvents()
    assert np.linalg.norm(np.subtract(_state(vp).position, midway.position)) < np.linalg.norm(midway.position) * 0.6
    _wait_animation(qapp, vp)
    assert tuple(np.round(_state(vp).direction, 3)) == (-1.0, 0.0, 0.0)


def test_mouse_interaction_cancels_the_animation(qapp, window):
    vp = window.viewport
    vp.set_view("front")
    _wait_animation(qapp, vp)
    vp.set_view("back")
    qapp.processEvents()
    assert vp.view_animating
    seen = []
    vp.view_animation_finished.connect(lambda: seen.append(1))
    vp.interaction_style.on_camera_input()  # what a middle press or the wheel calls
    assert not vp.view_animating and seen
    stopped = _state(vp)
    time.sleep(0.1)
    qapp.processEvents()
    np.testing.assert_allclose(_state(vp).position, stopped.position)


def test_normal_to_selected_plane_animates_and_previous_view_goes_back_animated(qapp, window):
    vp = window.viewport
    vp.view_animation_enabled = False
    vp.set_view("iso")
    qapp.processEvents()
    time.sleep(0.4)
    _pump(qapp, 3)
    iso = _state(vp)
    vp.view_animation_enabled = True
    vp.view_normal_to((0.0, -1.0, 0.0), (0.0, 0.0, 1.0))
    assert vp.view_animating
    _wait_animation(qapp, vp)
    assert tuple(np.round(_state(vp).direction, 3)) == (0.0, 1.0, 0.0)
    time.sleep(0.4)
    _pump(qapp, 3)
    assert vp.previous_view()
    assert vp.view_animating
    _wait_animation(qapp, vp)
    np.testing.assert_allclose(_state(vp).direction, iso.direction, atol=1e-3)


def test_entering_and_leaving_a_sketch_animates(qapp, window):
    vp = window.viewport
    vp.set_view("iso")
    _wait_animation(qapp, vp)
    before = _state(vp)
    assert not before.parallel
    _start(window, "front")
    assert vp.view_animating  # turning to look at the plane
    _wait_animation(qapp, vp)
    sketching = _state(vp)
    assert sketching.parallel
    np.testing.assert_allclose(sketching.direction, (0.0, 1.0, 0.0), atol=1e-6)
    window.sketch_editor.cancel()
    assert vp.view_animating  # and back to where it was
    _wait_animation(qapp, vp)
    np.testing.assert_allclose(_state(vp).direction, before.direction, atol=1e-6)
    assert not _state(vp).parallel


def test_fit_and_zoom_commands_animate(qapp, window):
    vp = window.viewport
    vp.set_view("front")
    _wait_animation(qapp, vp)
    vp.interaction_style.on_camera_input()
    from shincad.gui.camera import zoom_at

    camera = vp.scene.renderer.GetActiveCamera()
    zoom_at(camera, vp.scene.renderer, 100, 100, 3.0)
    zoomed = _state(vp)
    vp.fit_all()
    assert vp.view_animating
    _wait_animation(qapp, vp)
    assert _state(vp) != zoomed


def test_menu_action_persists_the_setting(qapp, window, tmp_path):
    action = window.view_animation_action
    action.setChecked(True)  # the fixture switched animation on
    action.trigger()
    assert not window.viewport.view_animation_enabled
    settings = QSettings(str(tmp_path / "shincad.ini"), QSettings.Format.IniFormat)
    assert str(settings.value("view/animate")).lower() in ("false", "0")
    window.view_animation_action.trigger()
    assert window.viewport.view_animation_enabled
