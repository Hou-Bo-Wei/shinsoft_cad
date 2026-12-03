"""The keyframe timeline widget of the 動作研究 panel: a ruler, key diamonds you can drag, and the play head."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

__all__ = ["TimelineWidget"]

_MARGIN = 14
_KEY_HIT = 8.0


class TimelineWidget(QWidget):
    """Seconds along x. Click or drag the empty ruler to move the play head; click a key to select it, drag it to retime."""

    #: The play head was moved by the user (seconds).
    time_changed = Signal(float)
    key_selected = Signal(str)
    #: A key was dropped at a new time (id, seconds).
    key_moved = Signal(str, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(False)
        self._keys: list[tuple[str, float, str]] = []
        self._time = 0.0
        self._selected: str | None = None
        self._span = 5.0
        self._dragging: str | None = None
        self._drag_time = 0.0
        self._scrubbing = False

    # -- model -----------------------------------------------------------------------------------------

    def set_keys(self, keys: list[tuple[str, float, str]], duration: float) -> None:
        self._keys = list(keys)
        self._span = max(5.0, math.ceil(duration * 1.25), math.ceil(self._time * 1.1))
        if self._selected not in {k[0] for k in keys}:
            self._selected = None
        self.update()

    def set_time(self, seconds: float) -> None:
        self._time = max(seconds, 0.0)
        self.update()

    @property
    def selected(self) -> str | None:
        return self._selected

    def select(self, key_id: str | None) -> None:
        self._selected = key_id
        self.update()

    def key_positions(self) -> dict[str, float]:
        """Current x pixel of every key (for tests that click on them)."""
        return {k[0]: self._x(k[1]) for k in self._keys}

    # -- geometry --------------------------------------------------------------------------------------

    def _x(self, seconds: float) -> float:
        return _MARGIN + (self.width() - 2 * _MARGIN) * seconds / self._span

    def _seconds(self, x: float) -> float:
        return min(max((x - _MARGIN) / max(self.width() - 2 * _MARGIN, 1) * self._span, 0.0), self._span)

    def _key_at(self, x: float) -> str | None:
        best, best_d = None, _KEY_HIT
        for key_id, seconds, _name in self._keys:
            d = abs(self._x(seconds) - x)
            if d <= best_d:
                best, best_d = key_id, d
        return best

    # -- painting --------------------------------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # type: ignore[no-untyped-def]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.base())
        text, line = palette.text().color(), palette.mid().color()
        base_y = self.height() - 16
        painter.setPen(QPen(line, 1))
        painter.drawLine(int(_MARGIN), base_y, int(self.width() - _MARGIN), base_y)
        step = 1.0 if self._span <= 12 else 5.0 if self._span <= 60 else 10.0
        t = 0.0
        while t <= self._span + 1e-9:
            x = self._x(t)
            painter.setPen(QPen(line, 1))
            painter.drawLine(int(x), base_y - 4, int(x), base_y + 3)
            painter.setPen(text)
            painter.drawText(QRectF(x - 20, base_y + 3, 40, 12), Qt.AlignmentFlag.AlignCenter, f"{t:g}")
            t += step
        for key_id, seconds, _name in self._keys:
            shown = self._drag_time if key_id == self._dragging else seconds
            self._diamond(painter, self._x(shown), base_y - 12, key_id == self._selected)
        head = self._x(self._time)
        painter.setPen(QPen(QColor("#d6362b"), 2))
        painter.drawLine(int(head), 4, int(head), base_y + 4)
        painter.end()

    @staticmethod
    def _diamond(painter: QPainter, x: float, y: float, selected: bool) -> None:
        r = 6.0
        polygon = QPolygonF([QPointF(x, y - r), QPointF(x + r, y), QPointF(x, y + r), QPointF(x - r, y)])
        painter.setPen(QPen(QColor("#ffffff"), 1))
        painter.setBrush(QColor("#2b6cb0" if selected else "#e8820c"))
        painter.drawPolygon(polygon)

    # -- mouse -----------------------------------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        key = self._key_at(x)
        if key is not None:
            self._selected = key
            self._dragging = key
            self._drag_time = next(k[1] for k in self._keys if k[0] == key)
            self.key_selected.emit(key)
        else:
            self._scrubbing = True
            self._time = self._seconds(x)
            self.time_changed.emit(self._time)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        x = event.position().x()
        if self._dragging is not None:
            self._drag_time = round(self._seconds(x), 2)
        elif self._scrubbing:
            self._time = self._seconds(x)
            self.time_changed.emit(self._time)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging is not None:
            key, seconds = self._dragging, self._drag_time
            self._dragging = None
            original = next((k[1] for k in self._keys if k[0] == key), seconds)
            if abs(seconds - original) > 1e-9:
                self.key_moved.emit(key, seconds)
        self._scrubbing = False
        self.update()
