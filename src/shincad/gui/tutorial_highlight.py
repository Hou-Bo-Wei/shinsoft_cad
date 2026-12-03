"""The pulsing outline that points at the target of a tutorial step.

One ``PulseRing`` per target: a small native child window of the main window (so it also shows above the OpenGL view) whose
shape is a ring around the target's rectangle; mouse clicks go straight through it. ``Highlighter`` keeps the rings in step
with the targets (they move when the window or a scroll area does) and pulses them.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QEvent, QObject, QRect, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QRegion
from PySide6.QtWidgets import QWidget

from shincad.gui.tutorial_targets import Resolved

__all__ = ["Highlighter", "PulseRing"]

#: Pixels between the target and the ring, and the ring's thickness range.
MARGIN = 3
MIN_THICK, MAX_THICK = 3, 6
PULSE_SECONDS = 1.1
TICK_MS = 60
COLOR_A, COLOR_B = QColor("#ff8c00"), QColor("#ffd24a")


class PulseRing(QWidget):
    """An orange ring around ``rect`` (window coordinates)."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setObjectName("tutorialPulseRing")
        self._color = COLOR_A
        self._thick = MIN_THICK
        self._target: QRect | None = None
        self.hide()

    @property
    def target_rect(self) -> QRect | None:
        return self._target

    def place(self, rect: QRect | None) -> None:
        """Move the ring around ``rect`` (None hides it)."""
        if rect is None:
            self._target = None
            self.hide()
            return
        self._target = QRect(rect)
        outer = rect.adjusted(-MARGIN - MAX_THICK, -MARGIN - MAX_THICK, MARGIN + MAX_THICK, MARGIN + MAX_THICK)
        if outer != self.geometry():
            self.setGeometry(outer)
        self._shape()
        if not self.isVisible():
            self.show()
        self.raise_()

    def pulse(self, phase: float) -> None:
        """``phase`` 0..1 around one pulse: the ring swells and changes colour."""
        wave = 0.5 - 0.5 * math.cos(2 * math.pi * phase)
        thick = MIN_THICK + round((MAX_THICK - MIN_THICK) * wave)
        mix = lambda a, b: round(a + (b - a) * wave)  # noqa: E731
        color = QColor(mix(COLOR_A.red(), COLOR_B.red()), mix(COLOR_A.green(), COLOR_B.green()), mix(COLOR_A.blue(), COLOR_B.blue()))
        if thick != self._thick or color != self._color:
            self._thick, self._color = thick, color
            self._shape()
            self.update()

    def _shape(self) -> None:
        """The ring: a hole MARGIN away from the target, surrounded by ``_thick`` pixels (it swells outwards)."""
        full = self.rect()
        hole = full.adjusted(MAX_THICK, MAX_THICK, -MAX_THICK, -MAX_THICK)
        outer = hole.adjusted(-self._thick, -self._thick, self._thick, self._thick)
        self.setMask(QRegion(outer).subtracted(QRegion(hole)))

    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._color)


class Highlighter(QObject):
    """Keeps one ring per resolved target and pulses them while any is shown."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.window = window
        self._targets: list[Resolved] = []
        self._rings: list[PulseRing] = []
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._started = time.monotonic()
        window.installEventFilter(self)

    # -- API --------------------------------------------------------------------------------------------------------

    def set_targets(self, targets: list[Resolved], reveal: bool = True) -> None:
        """Show rings around ``targets`` (after scrolling them into view when ``reveal``)."""
        self._targets = list(targets)
        if reveal:
            for resolved in self._targets:
                resolved.reveal()
        while len(self._rings) < len(self._targets):
            self._rings.append(PulseRing(self.window))
        self._tick()
        if self._targets:
            self._timer.start()
        else:
            self._timer.stop()

    def clear(self) -> None:
        self.set_targets([])

    @property
    def rings(self) -> list[PulseRing]:
        """The rings that are visible now."""
        return [ring for ring in self._rings if ring.isVisible()]

    def shutdown(self) -> None:
        self._timer.stop()
        for ring in self._rings:
            ring.hide()
            ring.deleteLater()
        self._rings = []
        self._targets = []

    # -- internals --------------------------------------------------------------------------------------------------

    def _tick(self) -> None:
        phase = ((time.monotonic() - self._started) % PULSE_SECONDS) / PULSE_SECONDS
        for index, ring in enumerate(self._rings):
            if index < len(self._targets):
                ring.place(self._targets[index].rect())
                ring.pulse(phase)
            else:
                ring.place(None)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self.window and event.type() in (QEvent.Type.Resize, QEvent.Type.Move) and self._targets:
            self._tick()
        return False
