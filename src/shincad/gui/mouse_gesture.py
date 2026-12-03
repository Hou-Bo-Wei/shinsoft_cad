"""滑鼠手勢: hold the right mouse button and drag; a wheel of 4 or 8 commands shows around the start and the one in the drag's
direction runs on release (SolidWorks' mouse gestures). A short right click still opens the context menu."""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from shincad.core.shortcuts import DIRECTION_LABELS, gesture_direction, gesture_directions

__all__ = ["GestureController", "GestureWheel"]

RADIUS = 92
MIN_DRAG_PX = 28
#: Where the label of each direction sits (unit vector, y down).
_VECTORS = {
    "up": (0.0, -1.0), "up_right": (0.7071, -0.7071), "right": (1.0, 0.0), "down_right": (0.7071, 0.7071),
    "down": (0.0, 1.0), "down_left": (-0.7071, 0.7071), "left": (-1.0, 0.0), "up_left": (-0.7071, -0.7071),
}


class GestureWheel(QWidget):
    """The overlay: a ring with the command names; a top-level, click-through window so it never takes the mouse or the focus."""

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setObjectName("gesture_wheel")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        size = 2 * RADIUS + 170
        self.resize(size, size)
        self.mode = 4
        self.labels: dict[str, str] = {}
        self.enabled: dict[str, bool] = {}
        self.highlight: str | None = None

    def configure(self, mode: int, items: dict[str, tuple[str, bool]]) -> None:
        """``items``: direction -> (label, enabled)."""
        self.mode = mode
        self.labels = {d: text for d, (text, _enabled) in items.items()}
        self.enabled = {d: on for d, (_text, on) in items.items()}
        self.highlight = None
        self.update()

    def set_highlight(self, direction: str | None) -> None:
        if direction != self.highlight:
            self.highlight = direction
            self.update()

    def show_at(self, global_pos: QPoint) -> None:
        self.move(global_pos - QPoint(self.width() // 2, self.height() // 2))
        self.show()

    def paintEvent(self, _event) -> None:  # type: ignore[no-untyped-def]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        centre = QPointF(self.width() / 2, self.height() / 2)
        painter.setPen(QPen(QColor(70, 90, 120, 200), 1.5))
        painter.setBrush(QColor(250, 252, 255, 215))
        painter.drawEllipse(centre, 22, 22)
        painter.setPen(QPen(QColor(120, 140, 170, 170), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(centre, RADIUS - 22, RADIUS - 22)
        font = QFont(self.font())
        font.setPointSizeF(9.5)
        painter.setFont(font)
        for direction in gesture_directions(self.mode):
            dx, dy = _VECTORS[direction]
            text = self.labels.get(direction, "")
            anchor = QPointF(centre.x() + dx * RADIUS, centre.y() + dy * RADIUS)
            box = QRectF(anchor.x() - 38, anchor.y() - 14, 76, 28)
            active = direction == self.highlight and bool(text)
            enabled = self.enabled.get(direction, bool(text))
            fill = QColor(38, 115, 255, 235) if active else QColor(250, 252, 255, 230)
            painter.setPen(QPen(QColor(70, 90, 120, 220), 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(box, 6, 6)
            painter.setPen(QColor("white") if active else QColor(40, 50, 65) if enabled else QColor(150, 155, 165))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text or "—")
        if self.highlight is not None:
            dx, dy = _VECTORS[self.highlight]
            painter.setPen(QPen(QColor(38, 115, 255, 220), 3))
            painter.drawLine(centre, QPointF(centre.x() + dx * (RADIUS - 40), centre.y() + dy * (RADIUS - 40)))
        painter.end()


class _WidgetDragSource(QObject):
    """Right-button drags on a plain Qt widget (the drawing window's sheet view), reported like the 3D viewport's."""

    def __init__(self, widget: QWidget, callback: Callable[[float, float, bool], None]) -> None:
        super().__init__(widget)
        self.widget = widget
        self._callback = callback
        self._press: QPoint | None = None
        self._dragged = False
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # type: ignore[no-untyped-def]
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.RightButton:
            self._press, self._dragged = event.globalPosition().toPoint(), False
        elif kind == QEvent.Type.MouseMove and self._press is not None and event.buttons() & Qt.MouseButton.RightButton:
            delta = event.globalPosition().toPoint() - self._press
            self._dragged = self._dragged or math.hypot(delta.x(), delta.y()) >= MIN_DRAG_PX
            if self._dragged:
                self._callback(delta.x(), delta.y(), False)
                return True
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.RightButton and self._press is not None:
            delta = event.globalPosition().toPoint() - self._press
            dragged, self._press = self._dragged, None
            if dragged:
                self._callback(delta.x(), delta.y(), True)
                return True
        elif kind == QEvent.Type.ContextMenu and self._dragged:
            self._dragged = False  # the menu that follows a gesture is not wanted
            return True
        return False

    def detach(self) -> None:
        self.widget.removeEventFilter(self)


class GestureController:
    """Connects a right-drag (the 3D viewport's, or a plain widget's) to the wheel and runs the chosen command.

    ``bindings()`` returns ``(mode, {direction: QAction or None})`` for the present context; it is asked at the start of every
    drag, so a sketch that was just opened has its own commands.
    """

    def __init__(
        self, bindings: Callable[[], tuple[int, dict[str, QAction | None]]], viewport=None, widget: QWidget | None = None,  # type: ignore[no-untyped-def]
    ) -> None:
        self.viewport = viewport
        self._bindings = bindings
        self._source: _WidgetDragSource | None = None
        self._ratio = 1.0
        self.wheel = GestureWheel()
        self.active = False
        self.enabled = True
        self._mode = 4
        self._actions: dict[str, QAction | None] = {}
        #: Direction chosen by the last finished gesture (None: cancelled), for tests and probes.
        self.last_direction: str | None = None
        if viewport is not None:
            viewport.interaction_style.on_right_drag = self.on_drag
        if widget is not None:
            self._source = _WidgetDragSource(widget, self.on_drag)

    def on_drag(self, dx: float, dy: float, final: bool) -> None:
        if not self.enabled:
            return
        distance = math.hypot(dx, dy)
        if not self.active:
            if distance < MIN_DRAG_PX and not final:
                return
            if distance < MIN_DRAG_PX:
                return
            self._mode, self._actions = self._bindings()
            self.active = True
            self.wheel.configure(self._mode, {d: (self._text(a), a is not None and a.isEnabled()) for d, a in self._actions.items()})
            ratio = self.viewport.input_widget.devicePixelRatioF() if self.viewport is not None else 1.0
            self.wheel.show_at(QCursor.pos() - QPoint(round(dx / ratio), round(dy / ratio)))  # centred where the drag started
        direction = gesture_direction(dx, dy, self._mode, MIN_DRAG_PX)
        self.wheel.set_highlight(direction)
        if final:
            self.finish(direction)

    @staticmethod
    def _text(action: QAction | None) -> str:
        return "" if action is None else action.text().replace("&", "").replace("…", "")

    def finish(self, direction: str | None) -> None:
        """End the gesture: run the command of ``direction`` when it has an enabled one."""
        self.active = False
        self.wheel.hide()
        self.last_direction = direction
        action = self._actions.get(direction) if direction else None
        if action is not None and action.isEnabled():
            action.trigger()

    def cancel(self) -> None:
        self.active = False
        self.wheel.hide()

    def close(self) -> None:
        self.wheel.hide()
        self.wheel.deleteLater()
        if self.viewport is not None and self.viewport.interaction_style.on_right_drag == self.on_drag:
            self.viewport.interaction_style.on_right_drag = None
        if self._source is not None:
            self._source.detach()


__all__ += ["DIRECTION_LABELS"]
