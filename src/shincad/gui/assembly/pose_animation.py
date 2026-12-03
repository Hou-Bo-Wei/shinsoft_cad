"""Timer-driven glide of the drawn components from their present poses to other poses (the mate preview)."""

from __future__ import annotations

import os
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QElapsedTimer, QObject, QTimer, Signal

from shincad.assembly.keyframes import interpolate_pose
from shincad.gui.assembly.display import AssemblyDisplay

#: How long a glide takes (SolidWorks' mate preview is a quick slide, not a film).
GLIDE_MS = 320
FRAME_MS = 16


def ease_in_out(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def moving_ids(start: dict[str, np.ndarray], target: dict[str, np.ndarray], tol: float = 1e-7) -> list[str]:
    """Components whose pose differs between ``start`` and ``target``."""
    return [cid for cid, pose in target.items() if cid in start and not np.allclose(start[cid], pose, atol=tol)]


class PoseAnimator(QObject):
    """Moves ``display`` to target poses over a few hundred milliseconds without blocking the event loop.

    A new target while a glide runs starts from the poses drawn at that moment, so repeated changes (a mate type
    clicked after another) stay continuous. ``enabled`` False (tests, ``SHINCAD_VIEW_ANIMATION=0``) jumps instead.
    """

    #: A glide reached its target (the poses drawn are exactly the target).
    finished = Signal()

    def __init__(self, display: AssemblyDisplay, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.display = display
        self.enabled = os.environ.get("SHINCAD_VIEW_ANIMATION") != "0"
        self.duration_ms = GLIDE_MS
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self._clock = QElapsedTimer()
        self._start: dict[str, np.ndarray] = {}
        self._target: dict[str, np.ndarray] = {}
        self._moving: list[str] = []
        self._on_done: Callable[[], None] | None = None

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    @property
    def target(self) -> dict[str, np.ndarray]:
        return {cid: p.copy() for cid, p in self._target.items()}

    def animate(self, target: dict[str, np.ndarray], on_done: Callable[[], None] | None = None) -> bool:
        """Glide to ``target``; returns True when something moves (False: already there, ``on_done`` is not called)."""
        self.stop()
        start = self.display.poses()
        moving = moving_ids(start, target)
        if not moving:
            self.display.set_poses({**start, **target})
            return False
        if not self.enabled:
            self.display.set_poses({**start, **target})
            if on_done is not None:
                on_done()
            self.finished.emit()
            return True
        self._start, self._target, self._moving, self._on_done = start, {c: np.array(p) for c, p in target.items()}, moving, on_done
        self._clock.start()
        self._timer.start()
        self._tick()
        return True

    def stop(self) -> None:
        """Stop where it stands (the caller draws the poses it wants next)."""
        self._timer.stop()
        self._on_done = None
        self._moving = []

    def _tick(self) -> None:
        if not self._moving:
            self._timer.stop()
            return
        f = min(1.0, self._clock.elapsed() / max(1, self.duration_ms))
        eased = ease_in_out(f)
        poses = {cid: pose.copy() for cid, pose in self._start.items()}
        poses.update({cid: p.copy() for cid, p in self._target.items() if cid not in self._start})
        for cid in self._moving:
            poses[cid] = interpolate_pose(self._start[cid], self._target[cid], eased) if f < 1.0 else self._target[cid].copy()
        self.display.set_poses(poses)
        if f >= 1.0:
            done, self._on_done = self._on_done, None
            self._timer.stop()
            self._moving = []
            if done is not None:
                done()
            self.finished.emit()
