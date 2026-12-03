"""Keep every top-level window and dialog inside the usable area of its screen.

One application-wide event filter: when a window or dialog is about to be shown it is shrunk to the screen's
``availableGeometry`` (taskbar excluded) and moved back on screen. Windows that already fit are left alone, and a
saved geometry that does not fit the current screens is therefore corrected too. ``install`` is idempotent.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QApplication, QWidget

#: Window decoration allowance (px) used until the real frame is known.
FRAME_W, FRAME_H = 16, 40
_SKIP = (Qt.WindowType.Popup, Qt.WindowType.ToolTip, Qt.WindowType.SplashScreen)
_KEY = "_shincad_window_fit"


def screen_of(widget: QWidget) -> QScreen:
    """The screen a window is on (by its position); the widget's own screen when that is unknown."""
    screen = QGuiApplication.screenAt(widget.frameGeometry().center())
    return screen or widget.screen() or QGuiApplication.primaryScreen()


def fitted_geometry(frame: QRect, area: QRect) -> QRect:
    """``frame`` shrunk to ``area`` if larger and moved so that it lies inside it."""
    width, height = min(frame.width(), area.width()), min(frame.height(), area.height())
    left = min(max(frame.left(), area.left()), area.right() - width + 1)
    top = min(max(frame.top(), area.top()), area.bottom() - height + 1)
    return QRect(left, top, width, height)


def fit_to_screen(widget: QWidget) -> bool:
    """Shrink and move ``widget`` into its screen's available area; True if anything changed."""
    area = screen_of(widget).availableGeometry()
    frame = widget.frameGeometry()
    extra = QSize(max(frame.width() - widget.width(), 0) or FRAME_W, max(frame.height() - widget.height(), 0) or FRAME_H)
    size = QSize(min(widget.width(), area.width() - extra.width()), min(widget.height(), area.height() - extra.height()))
    changed = size != widget.size()
    if changed:
        widget.resize(size)
    wanted = fitted_geometry(QRect(widget.pos(), size + extra), area)
    if wanted.topLeft() != widget.pos():
        widget.move(wanted.topLeft())
        changed = True
    return changed


class _Fitter(QObject):
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            if watched.windowType() not in _SKIP and not watched.isMinimized() and not watched.isMaximized():
                fit_to_screen(watched)
                # the real frame (title bar, borders) is known only once the window is mapped
                QTimer.singleShot(0, lambda w=watched: _refit(w))
        return False


def _refit(widget: QWidget) -> None:
    try:
        if widget.isVisible() and not widget.isMaximized() and not widget.isFullScreen():
            area = screen_of(widget).availableGeometry()
            frame = widget.frameGeometry()
            if frame.bottom() > area.bottom() or frame.right() > area.right():
                widget.resize(
                    widget.width() - max(frame.right() - area.right(), 0), widget.height() - max(frame.bottom() - area.bottom(), 0)
                )
            frame = widget.frameGeometry()
            if frame.top() < area.top() or frame.left() < area.left():
                widget.move(max(frame.left(), area.left()), max(frame.top(), area.top()))
    except RuntimeError:  # the window was deleted meanwhile
        pass


def install(app: QApplication | None = None) -> QObject | None:
    """Install the filter once per application."""
    app = app or QApplication.instance()
    if app is None:
        return None
    existing = app.property(_KEY)
    if existing is not None:
        return None
    fitter = _Fitter(app)
    app.installEventFilter(fitter)
    app.setProperty(_KEY, True)
    return fitter
