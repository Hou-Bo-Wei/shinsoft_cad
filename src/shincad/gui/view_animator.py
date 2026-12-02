"""Time-driven camera animation for the viewport (SolidWorks animates view changes)."""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from shincad.gui.view_interp import ViewState, ease_in_out, interpolate, read_camera, same_state, write_camera

DEFAULT_DURATION_MS = 350
FRAME_MS = 15


class ViewAnimator(QObject):
    """Moves a camera from its current state to a target with an eased interpolation.

    ``after_frame`` runs after every camera write (reset the clipping range and render);
    ``finished`` runs once when the target was reached exactly.
    """

    def __init__(
        self,
        camera,  # vtkCamera
        after_frame: Callable[[], None],
        parent: QObject | None = None,
        *,
        duration_ms: int = DEFAULT_DURATION_MS,
    ) -> None:
        super().__init__(parent)
        self._camera = camera
        self._after_frame = after_frame
        self.duration_ms = duration_ms
        self.enabled = True
        self.on_finished: Callable[[], None] | None = None
        self.frames = 0  # frames drawn by the last/current animation (for tests)
        self._start: ViewState | None = None
        self._target: ViewState | None = None
        self._t0 = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._step)

    @property
    def running(self) -> bool:
        return self._target is not None

    @property
    def target(self) -> ViewState | None:
        return self._target

    def animate_to(self, target: ViewState) -> bool:
        """Start (or retarget) an animation from the camera's present state; False if nothing to animate."""
        start = read_camera(self._camera)
        if not self.enabled or self.duration_ms <= 0 or same_state(start, target):
            self.finish_now(target)
            return False
        self._timer.stop()
        self._start, self._target = start, target
        self._t0 = time.monotonic()
        self.frames = 0
        self._timer.start()
        return True

    def finish_now(self, target: ViewState | None = None) -> None:
        """Jump to the target (the running one when none is given) and stop."""
        final = target if target is not None else self._target
        self._timer.stop()
        self._start = self._target = None
        if final is not None:
            write_camera(self._camera, final)
            self._after_frame()
        self._notify()

    def cancel(self) -> None:
        """Stop where the camera is (the user took over)."""
        was_running = self.running
        self._timer.stop()
        self._start = self._target = None
        if was_running:
            self._notify()

    def _notify(self) -> None:
        if self.on_finished is not None:
            self.on_finished()

    def _step(self) -> None:
        if self._start is None or self._target is None:
            self._timer.stop()
            return
        fraction = (time.monotonic() - self._t0) * 1000.0 / self.duration_ms
        if fraction >= 1.0:
            self.finish_now()
            return
        write_camera(self._camera, interpolate(self._start, self._target, ease_in_out(fraction)))
        self.frames += 1
        self._after_frame()
