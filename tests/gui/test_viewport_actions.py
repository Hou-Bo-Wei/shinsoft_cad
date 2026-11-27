"""Action-level camera contracts pinned through the real ViewportWidget.

Uses the default (real) Qt platform (see conftest): QVTK needs OpenGL. Each
test first makes the state the action must repair stale or wrong, snapshots
the value immediately after the action, and only afterwards recomputes the
expectation - so a removed repair call keeps the stale snapshot and fails
instead of being masked by the assertion's own recompute.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402
from shincad.gui.scene import FRAMING_FILL  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402

FILL_EPS = 1e-6
MIN_BINDING_FILL = 0.60


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window(qapp):
    window = MainWindow()
    window.viewport.show_shape(make_box(100.0, 60.0, 40.0))
    window.show()
    for _ in range(5):
        qapp.processEvents()
    return window


def _close(qapp, window) -> None:
    window.close()
    for _ in range(3):
        qapp.processEvents()


def _wheel_at_center(qapp, viewport, vtk_window) -> None:
    width, height = vtk_window.GetSize()
    interactor = vtk_window.GetInteractor()
    interactor.SetEventInformationFlipY(width // 2, height // 2)
    interactor.MouseWheelForwardEvent()
    for _ in range(3):
        qapp.processEvents()


def _fresh_clip(viewport) -> tuple[float, float]:
    camera = viewport.scene.renderer.GetActiveCamera()
    viewport.scene.refresh_clipping_range()
    return tuple(camera.GetClippingRange())


def _projected_max_ndc(viewport, width: int, height: int) -> float:
    renderer = viewport.scene.renderer
    bounds = viewport.scene.model_bounds()
    assert bounds is not None
    max_ndc = 0.0
    for x in (bounds[0], bounds[1]):
        for y in (bounds[2], bounds[3]):
            for z in (bounds[4], bounds[5]):
                renderer.SetWorldPoint(x, y, z, 1.0)
                renderer.WorldToDisplay()
                px, py, _ = renderer.GetDisplayPoint()
                max_ndc = max(max_ndc, abs(2.0 * px / width - 1.0), abs(2.0 * py / height - 1.0))
    return max_ndc


def _bbox_fractions(viewport, width: int, height: int) -> tuple[float, float]:
    """Window fraction occupied by the projected bounds along x and y."""
    renderer = viewport.scene.renderer
    bounds = viewport.scene.model_bounds()
    assert bounds is not None
    min_x = max_x = min_y = max_y = None
    for x in (bounds[0], bounds[1]):
        for y in (bounds[2], bounds[3]):
            for z in (bounds[4], bounds[5]):
                renderer.SetWorldPoint(x, y, z, 1.0)
                renderer.WorldToDisplay()
                px, py, _ = renderer.GetDisplayPoint()
                min_x = px if min_x is None else min(min_x, px)
                max_x = px if max_x is None else max(max_x, px)
                min_y = py if min_y is None else min(min_y, py)
                max_y = py if max_y is None else max(max_y, py)
    return (max_x - min_x) / width, (max_y - min_y) / height


def test_set_datum_visible_recomputes_clipping_range(qapp):
    window = _window(qapp)
    try:
        viewport = window.viewport
        vtk_window = viewport._vtk_widget.GetRenderWindow()
        _wheel_at_center(qapp, viewport, vtk_window)
        assert viewport._style.user_manipulated is True
        camera = viewport.scene.renderer.GetActiveCamera()

        camera.SetClippingRange(1.0, 2.0)
        viewport.set_datum_visible("planes", False)
        hidden_clip = tuple(camera.GetClippingRange())
        assert hidden_clip == pytest.approx(_fresh_clip(viewport), rel=1e-12)

        viewport.set_datum_visible("planes", True)
        shown_clip = tuple(camera.GetClippingRange())
        assert shown_clip == pytest.approx(_fresh_clip(viewport), rel=1e-12)
        assert hidden_clip != shown_clip
    finally:
        _close(qapp, window)


def test_fit_recomputes_clipping_range(qapp):
    window = _window(qapp)
    try:
        viewport = window.viewport
        vtk_window = viewport._vtk_widget.GetRenderWindow()
        viewport.set_view("iso")
        _wheel_at_center(qapp, viewport, vtk_window)
        camera = viewport.scene.renderer.GetActiveCamera()
        pos_wheeled = tuple(camera.GetPosition())

        camera.SetClippingRange(1.0, 2.0)
        viewport.fit_all()
        observed = tuple(camera.GetClippingRange())
        assert observed == pytest.approx(_fresh_clip(viewport), rel=1e-12)
        assert tuple(camera.GetPosition()) != pos_wheeled
    finally:
        _close(qapp, window)


def test_update_datum_size_recomputes_clipping_range(qapp):
    window = _window(qapp)
    try:
        viewport = window.viewport
        scene = viewport.scene
        camera = scene.renderer.GetActiveCamera()

        camera.SetClippingRange(1.0, 2.0)
        scene.update_datum_size()
        assert tuple(camera.GetClippingRange()) == pytest.approx(
            _fresh_clip(viewport), rel=1e-12
        )

        scene.clear()
        camera.SetClippingRange(1.0, 2.0)
        scene.update_datum_size()
        assert tuple(camera.GetClippingRange()) == pytest.approx(
            _fresh_clip(viewport), rel=1e-12
        )
    finally:
        _close(qapp, window)


def test_i_key_keeps_the_axes_marker(qapp):
    """'i' is VTK's default activation key of interactor widgets; typing it in
    the viewport must not switch the corner axes triad off."""
    window = _window(qapp)
    try:
        viewport = window.viewport
        marker = viewport._axes_marker
        assert marker.GetEnabled()
        for key in ("i", "I"):
            QTest.keyClick(viewport._vtk_widget, key)
            for _ in range(3):
                qapp.processEvents()
            assert marker.GetEnabled(), f"pressing {key!r} hid the axes marker"
    finally:
        _close(qapp, window)


@pytest.mark.parametrize("action", ["set_view", "iso_view", "show_shape"])
def test_camera_ownership_actions_reset_user_manipulated(qapp, action):
    """Taking ownership back resets user_manipulated, so the next resize
    re-frames: the extreme projection returns to FRAMING_FILL at the new
    (different-aspect) window size."""
    window = _window(qapp)
    try:
        viewport = window.viewport
        vtk_window = viewport._vtk_widget.GetRenderWindow()
        _wheel_at_center(qapp, viewport, vtk_window)
        assert viewport._style.user_manipulated is True

        if action == "set_view":
            viewport.set_view("front")
        elif action == "iso_view":
            viewport.iso_view()
        else:
            viewport.show_shape(make_box(80, 80, 80))
        assert viewport._style.user_manipulated is False

        logical = (viewport.width() + 160, viewport.height() - 40)
        viewport.resize(*logical)
        QTest.qWait(50)
        for _ in range(5):
            qapp.processEvents()
        QTest.qWait(30)
        new_w, new_h = vtk_window.GetSize()
        # Widget sizes are logical pixels, the VTK window reports device pixels.
        ratio = viewport._vtk_widget.devicePixelRatioF()
        assert (new_w, new_h) == (round(logical[0] * ratio), round(logical[1] * ratio))
        ndc = _projected_max_ndc(viewport, new_w, new_h)
        assert ndc == pytest.approx(FRAMING_FILL, abs=FILL_EPS), (
            f"resize after {action} did not reframe: max_ndc {ndc:.9f} != {FRAMING_FILL}"
        )
    finally:
        _close(qapp, window)


@pytest.mark.parametrize("setup", ["demo", "tiny", "offset"])
def test_framing_fills_binding_direction_at_least_60(qapp, setup):
    """After any framing action the model must occupy at least 60% of the
    window along its most filled direction. A crushed tiny model fills only
    ~16% (the old 1.0 distance floor), so this also pins the framing floor
    behavior on the real widget path, not just offscreen."""
    window = _window(qapp)
    try:
        viewport = window.viewport
        if setup == "tiny":
            viewport.clear()
            viewport.show_shape(make_box(0.2, 0.2, 0.2))
        elif setup == "offset":
            viewport.clear()
            viewport.show_shape(make_box(80, 80, 80).translate((500.0, 0.0, 0.0)))
        else:
            viewport.set_view("iso")
        for _ in range(3):
            qapp.processEvents()
        vtk_window = viewport._vtk_widget.GetRenderWindow()
        width, height = vtk_window.GetSize()
        assert (width, height) != (0, 0)
        viewport.render()
        frac_x, frac_y = _bbox_fractions(viewport, width, height)
        filled = max(frac_x, frac_y)
        assert filled >= MIN_BINDING_FILL, (
            f"{setup}: binding direction fills only {filled:.3f} "
            f"(x={frac_x:.3f}, y={frac_y:.3f}), need >= {MIN_BINDING_FILL}"
        )
    finally:
        _close(qapp, window)
