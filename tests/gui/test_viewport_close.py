"""Access violations after the viewport released its render window.

Runs MainWindow show→close→pump in a subprocess because a crash kills the
whole process, not just the failing test. Covers a refit queued around the
close, and input or a re-show reaching the embedded VTK widget afterwards
(those arrive from Qt directly and never consult the viewport's own flag).
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

SCRIPT = textwrap.dedent(
    """
    import sys
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication
    from shincad.gui.main_window import MainWindow

    mode = sys.argv[1]
    sys.path.insert(0, sys.argv[2])
    from screen_placement import install

    app = QApplication([])
    install(app)
    window = MainWindow()
    window.show()

    def pump():
        for _ in range(20):
            app.processEvents()

    def wheel(widget, delta):
        at = QPointF(widget.width() / 2, widget.height() / 2)
        app.sendEvent(widget, QWheelEvent(
            at, widget.mapToGlobal(at), QPoint(0, 0), QPoint(0, delta),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False))

    def drag(widget):
        middle, none = Qt.MouseButton.MiddleButton, Qt.MouseButton.NoButton
        for kind, at, button, held in (
            (QEvent.Type.MouseButtonPress, QPointF(50, 50), middle, middle),
            (QEvent.Type.MouseMove, QPointF(80, 90), none, middle),
            (QEvent.Type.MouseButtonRelease, QPointF(80, 90), middle, none),
        ):
            app.sendEvent(widget, QMouseEvent(
                kind, at, widget.mapToGlobal(at), button, held,
                Qt.KeyboardModifier.NoModifier))

    pump()
    child = window.viewport._vtk_widget
    if mode == "resize_before_close":
        window.viewport.resize(1400, 860)
        window.close()
    elif mode == "resize_after_close":
        window.close()
        window.viewport.resize(1400, 860)
    elif mode == "plain":
        window.close()
    elif mode == "wheel_after_close":
        window.close()
        pump()
        wheel(child, 120)
        wheel(child, -120)
    elif mode == "drag_after_close":
        window.close()
        pump()
        drag(child)
    elif mode == "reshow_after_close":
        window.close()
        pump()
        window.show()
        pump()
        window.resize(900, 700)
        pump()
        child.repaint()
        window.viewport.fit_all()
        window.viewport.set_axes_marker_visible(False)
        window.viewport.set_axes_marker_visible(True)
        window.close()
    elif mode == "reshow_then_input":
        window.close()
        pump()
        window.show()
        pump()
        wheel(child, 120)
        drag(child)
    elif mode == "off_after_close":
        # Disable() already blocks interactor.Render(), so no crash can tell
        # whether rendering was switched off too; read both flags.
        interactor = window.viewport._interactor
        window.close()
        assert not interactor.GetEnabled(), "interactor still enabled"
        assert not interactor.GetEnableRender(), "rendering still enabled"
    elif mode == "finalize_twice":
        window.viewport.finalize()
        window.viewport.finalize()
        wheel(child, 120)
        window.close()
    else:
        sys.exit("unknown mode " + mode)
    pump()
    print("survived", mode, flush=True)
    sys.exit(0)
    """
)

MODES = [
    "plain",
    "resize_before_close",
    "resize_after_close",
    "wheel_after_close",
    "drag_after_close",
    "reshow_after_close",
    "reshow_then_input",
    "off_after_close",
    "finalize_twice",
]


@pytest.mark.parametrize("mode", MODES)
def test_viewport_survives_events_around_close(mode, tmp_path):
    script = tmp_path / f"close_pump_{mode}.py"
    script.write_text(SCRIPT, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-X", "faulthandler", str(script), mode, str(Path(__file__).parent)],
        timeout=120,
        capture_output=True,
        text=True,
        errors="replace",
    )
    assert proc.returncode == 0, (
        f"exit code {proc.returncode} (0xC0000005 = 3221225477 access violation)\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert f"survived {mode}" in proc.stdout
