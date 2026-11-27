"""Keep windows opened by tests and probe scripts off the primary monitor.

The developer works on the primary monitor, so every top-level window is moved
to another screen before it appears and does not take keyboard focus. With a
single screen nothing changes.
"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEvent, QObject, QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

# Menus and tooltips position themselves relative to their parent.
_FOLLOW_PARENT = (Qt.WindowType.Popup, Qt.WindowType.ToolTip)
_MARGIN = 20
_GWL_EXSTYLE = -20
_WS_EX_NOACTIVATE = 0x08000000


def _refuse_activation(widget: QWidget) -> None:
    """Block activation natively; Qt's attribute alone is not enough with an embedded VTK view."""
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


def secondary_area() -> QRect | None:
    """Return the usable area of a non-primary screen, or None if there is none."""
    app = QApplication.instance()
    primary = app.primaryScreen()
    for screen in app.screens():
        if screen is not primary:
            return screen.availableGeometry()
    return None


def place(widget: QWidget) -> None:
    """Move a top-level widget that is about to be shown to the secondary screen."""
    if widget.windowType() in _FOLLOW_PARENT:
        return
    area = secondary_area()
    if area is None:
        return
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    _refuse_activation(widget)
    if not area.contains(widget.pos()):
        widget.move(area.left() + _MARGIN, area.top() + _MARGIN)


class _Placer(QObject):
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # The show event is delivered before the native window is mapped.
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            place(watched)
        return False


def install(app: QApplication) -> QObject:
    """Place every window this application shows from now on."""
    placer = _Placer(app)
    app.installEventFilter(placer)
    return placer
