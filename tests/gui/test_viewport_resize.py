"""Resize behavior of ViewportWidget around the framing contract.

Uses the default (real) Qt platform because the offscreen platform cannot
create the OpenGL render window required by QVTKRenderWindowInteractor.

(a) Before any user camera manipulation a resize triggers a refit: the most
extreme projected bounds corner lands back on FRAMING_FILL at the new size.
(b) After the camera was touched through CadInteractorStyle events a resize
must NOT move the camera (position/focal unchanged).
(c) A subsequent fit_all() re-enables refits: next resize reframes again.
(d) With a user-manipulated camera the resize still recomputes the clipping
range from the FINAL window aspect (deferred callback does it even when no
refit happens, so the range never goes stale).
(e) The deferred callback redraws in both camera states: Qt may already have
painted with the old range by the time it runs.

Widget sizes are logical pixels while the VTK window reports device pixels,
so expectations are scaled by the widget's device pixel ratio.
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


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window_with_events(qapp):
    window = MainWindow()
    window.viewport.show_shape(make_box(100.0, 60.0, 40.0))
    window.show()
    for _ in range(5):
        qapp.processEvents()
    return window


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


def _resize(qapp, viewport, size) -> None:
    viewport.resize(size[0], size[1])
    QTest.qWait(50)
    for _ in range(5):
        qapp.processEvents()
    QTest.qWait(30)


def _resize_by(qapp, viewport, dw: int, dh: int) -> tuple[int, int]:
    """Resize by logical deltas; returns the expected device-pixel size."""
    logical = (viewport.width() + dw, viewport.height() + dh)
    _resize(qapp, viewport, logical)
    ratio = viewport._vtk_widget.devicePixelRatioF()
    return (round(logical[0] * ratio), round(logical[1] * ratio))


def _clip_with_final_aspect(viewport) -> tuple[float, float]:
    """Clipping range recomputed at the current (final) window size."""
    camera = viewport.scene.renderer.GetActiveCamera()
    viewport.scene.refresh_clipping_range()
    return tuple(camera.GetClippingRange())


def test_resize_reframes_then_freezes_then_fit_restores(qapp):
    window = _window_with_events(qapp)
    try:
        viewport = window.viewport
        vtk_window = viewport._vtk_widget.GetRenderWindow()
        width, height = vtk_window.GetSize()
        assert (width, height) != (0, 0)

        # (a) No user interaction yet: growing the window must reframe so the
        # extreme projection returns to FRAMING_FILL (the demo box showed at
        # the initial window is smaller than FRAMING_FILL in the new size).
        camera = viewport.scene.renderer.GetActiveCamera()
        viewport.set_view("iso")
        pos_before = tuple(camera.GetPosition())
        focal_before = tuple(camera.GetFocalPoint())
        expected = _resize_by(qapp, viewport, 160, -40)
        new_w, new_h = vtk_window.GetSize()
        assert (new_w, new_h) == expected
        ndc = _projected_max_ndc(viewport, new_w, new_h)
        assert ndc == pytest.approx(FRAMING_FILL, abs=FILL_EPS), (
            f"resize did not reframe: max_ndc {ndc:.9f} != {FRAMING_FILL}"
        )

        # (b) Manipulate the camera through the interactor style (wheel), then
        # resize: position and focal point must survive untouched.
        viewport._style.user_manipulated = False
        interactor = vtk_window.GetInteractor()
        interactor.SetEventInformationFlipY(new_w // 2, new_h // 2)
        interactor.MouseWheelForwardEvent()
        for _ in range(3):
            qapp.processEvents()
        assert viewport._style.user_manipulated is True
        pos_after_wheel = tuple(camera.GetPosition())
        focal_after_wheel = tuple(camera.GetFocalPoint())
        assert pos_after_wheel != pos_before or focal_after_wheel != focal_before
        assert _resize_by(qapp, viewport, 120, 20) == vtk_window.GetSize()
        assert tuple(camera.GetPosition()) == pos_after_wheel
        assert tuple(camera.GetFocalPoint()) == focal_after_wheel

        # (c) fit_all() hands control back to the program: the next resize
        # must reframe again.
        viewport.fit_all()
        for _ in range(3):
            qapp.processEvents()
        assert viewport._style.user_manipulated is False
        expected = _resize_by(qapp, viewport, -80, 60)
        final_w, final_h = vtk_window.GetSize()
        assert (final_w, final_h) == expected
        ndc = _projected_max_ndc(viewport, final_w, final_h)
        assert ndc == pytest.approx(FRAMING_FILL, abs=FILL_EPS), (
            f"resize after fit_all did not reframe: max_ndc {ndc:.9f} != {FRAMING_FILL}"
        )
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()


def test_resize_clipping_range_uses_final_aspect_when_user_manipulated(qapp):
    """Resize with a user-owned camera must still refresh the clipping range.

    The frustum side planes depend on the window aspect, so at a fixed
    camera different aspect ratios bracket different geometry: a clipping
    range computed while the VTK child still had the old size is stale the
    moment the child settles at the final size. With a user-manipulated
    camera the deferred refit must therefore always recompute the range
    (no framing refit, no early return without a recompute).

    The landscape-vs-portrait scene (long thin box, iso, wheel zoom) is
    aspect-sensitive: the bracketed corner geometry differs between the
    two aspects, so a stale range is detectable.
    """
    window = _window_with_events(qapp)
    try:
        viewport = window.viewport
        vtk_window = viewport._vtk_widget.GetRenderWindow()
        width, height = vtk_window.GetSize()
        assert (width, height) != (0, 0)

        scene = viewport.scene
        scene.clear()
        scene.show_shape(make_box(2000.0, 20.0, 20.0))

        camera = scene.renderer.GetActiveCamera()
        interactor = vtk_window.GetInteractor()
        interactor.SetEventInformationFlipY(width // 2, height // 2)
        interactor.MouseWheelForwardEvent()
        for _ in range(3):
            qapp.processEvents()
        assert viewport._style.user_manipulated is True

        pos_before = tuple(camera.GetPosition())
        focal_before = tuple(camera.GetFocalPoint())

        # A real resize to a different aspect must not move the camera but
        # must leave the clipping range equal to a recompute at the final
        # (new aspect) window size.
        expected = _resize_by(qapp, viewport, -160, -40)
        assert vtk_window.GetSize() == expected
        fresh_at_final = _clip_with_final_aspect(viewport)
        assert tuple(camera.GetPosition()) == pos_before
        assert tuple(camera.GetFocalPoint()) == focal_before
        assert tuple(camera.GetClippingRange()) == pytest.approx(
            fresh_at_final, rel=1e-12
        ), (
            f"post-resize clipping stale: {tuple(camera.GetClippingRange())} "
            f"vs recomputed {fresh_at_final}"
        )

        # The deferred callback must also recover a range a missed recompute
        # left behind (what a stale side-plane computation would have
        # produced): a call while the camera is user-owned cannot early-out
        # without refreshing the range.
        camera.SetClippingRange(1.0, 2.0)
        stale = tuple(camera.GetClippingRange())
        viewport._complete_refit()
        assert tuple(camera.GetPosition()) == pos_before
        assert tuple(camera.GetFocalPoint()) == focal_before
        assert tuple(camera.GetClippingRange()) == pytest.approx(
            _clip_with_final_aspect(viewport), rel=1e-12
        ), f"deferred refit left a stale clipping range: {stale} kept"
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()


@pytest.mark.parametrize("user_owned", [True, False])
def test_deferred_refit_redraws_with_the_fresh_range(qapp, user_owned):
    window = _window_with_events(qapp)
    try:
        viewport = window.viewport
        vtk_window = viewport._vtk_widget.GetRenderWindow()
        if user_owned:
            width, height = vtk_window.GetSize()
            interactor = vtk_window.GetInteractor()
            interactor.SetEventInformationFlipY(width // 2, height // 2)
            interactor.MouseWheelForwardEvent()
        QTest.qWait(50)
        assert viewport._style.user_manipulated is user_owned

        camera = viewport.scene.renderer.GetActiveCamera()
        drawn: list[tuple[float, float]] = []
        # No event processing between here and the check, so only the
        # callback itself can produce a frame.
        tag = vtk_window.AddObserver(
            "EndEvent", lambda *_: drawn.append(tuple(camera.GetClippingRange()))
        )
        camera.SetClippingRange(1.0, 2.0)
        viewport._complete_refit()
        vtk_window.RemoveObserver(tag)

        assert drawn, "the deferred callback did not redraw"
        assert drawn[-1] == pytest.approx(_clip_with_final_aspect(viewport), rel=1e-12)
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()
