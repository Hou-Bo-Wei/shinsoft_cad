"""Developer option: open every window of the application on a non-primary screen without taking focus.

Set the environment variable ``SHINCAD_SECONDARY_SCREEN=1`` before starting ShinCAD (source or the
packaged exe).  It is used for screenshots and smoke runs on a multi-monitor desk, so that nothing
pops up on the screen someone is working on.  With one screen it does nothing.
"""

from __future__ import annotations

import ctypes
import os
import sys

from PySide6.QtCore import QEvent, QObject, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

ENV_VAR = "SHINCAD_SECONDARY_SCREEN"
_MARGIN = 20
_GWL_EXSTYLE = -20
_WS_EX_NOACTIVATE = 0x08000000
_FOLLOW_PARENT = (Qt.WindowType.Popup, Qt.WindowType.ToolTip)


def _refuse_activation(widget: QWidget) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32")
    get_style = user32.GetWindowLongPtrW
    get_style.restype = ctypes.c_ssize_t
    get_style.argtypes = (ctypes.c_void_p, ctypes.c_int)
    set_style = user32.SetWindowLongPtrW
    set_style.restype = ctypes.c_ssize_t
    set_style.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t)
    handle = int(widget.winId())
    set_style(handle, _GWL_EXSTYLE, get_style(handle, _GWL_EXSTYLE) | _WS_EX_NOACTIVATE)


def _secondary_area(app: QApplication) -> QRect | None:
    primary = app.primaryScreen()
    for screen in app.screens():
        if screen is not primary:
            return screen.availableGeometry()
    return None


class _Placer(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._app = app

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self._place(watched)
        return False

    def _place(self, widget: QWidget) -> None:
        if widget.windowType() in _FOLLOW_PARENT:
            return
        area = _secondary_area(self._app)
        if area is None:
            return
        widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        _refuse_activation(widget)
        if not area.contains(widget.pos()):
            widget.move(area.left() + _MARGIN, area.top() + _MARGIN)


def install_if_requested(app: QApplication) -> bool:
    """Install the placement filter when ``SHINCAD_SECONDARY_SCREEN`` is set to a true value."""
    if os.environ.get(ENV_VAR, "").strip().lower() not in ("1", "true", "yes"):
        return False
    app.installEventFilter(_Placer(app))
    return True
