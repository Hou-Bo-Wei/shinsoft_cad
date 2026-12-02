"""Start-up splash window with a determinate progress bar and a status line.

It only needs QtWidgets, so it can be shown before VTK / OpenCASCADE are
imported.  Between two real progress reports the bar keeps creeping towards the
end of the current stage and the elapsed seconds are shown, so the user can see
the program has not frozen even while a single import takes seconds.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

PRODUCT_NAME = "ShinCAD"
TAGLINE = "三維機械設計軟體"
SPLASH_SIZE = (520, 300)
# The bar never reaches the end of a stage by itself: 1 - exp(-t/expected) is capped here.
_CREEP_LIMIT = 0.92
_TICK_MS = 40


def format_elapsed(seconds: float) -> str:
    return f"{seconds:.1f} 秒"


class StartupSplash(QWidget):
    """Frameless, always-on-top splash: logo, name, version, progress bar and stage text."""

    def __init__(self, version: str = "") -> None:
        super().__init__(
            None,
            Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(*SPLASH_SIZE)
        self.version = version
        self.status_text = ""
        self._fraction = 0.0
        self._stage_start = 0.0
        self._stage_end = 0.0
        self._stage_expected = 1.0
        self._stage_t0 = time.monotonic()
        self._t0 = self._stage_t0
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self.tick)

    # -- progress ------------------------------------------------------------------------

    @property
    def fraction(self) -> float:
        """Progress shown by the bar, 0..1; never decreases."""
        return self._fraction

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._t0

    def begin_stage(self, text: str, start: float, end: float, expected_seconds: float = 1.0) -> None:
        """Start a stage: the status line changes and the bar creeps from ``start`` towards ``end``."""
        self.status_text = text
        self._stage_start = max(self._fraction, start)
        self._stage_end = max(self._stage_start, end)
        self._stage_expected = max(0.05, expected_seconds)
        self._stage_t0 = time.monotonic()
        self._fraction = max(self._fraction, self._stage_start)
        self.update()

    def set_status(self, text: str) -> None:
        """Change only the status line (a sub-step of the running stage)."""
        self.status_text = text
        self.update()

    def set_fraction(self, value: float) -> None:
        self._fraction = max(self._fraction, min(1.0, value))
        self.update()

    def tick(self) -> None:
        """Advance the creep; called by the internal timer and by tests."""
        spent = time.monotonic() - self._stage_t0
        creep = min(_CREEP_LIMIT, 1.0 - math.exp(-spent / self._stage_expected))
        target = self._stage_start + (self._stage_end - self._stage_start) * creep
        if target > self._fraction:
            self._fraction = target
        self.update()

    def start(self) -> None:
        """Show centred on the primary screen and start the animation."""
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(area.center().x() - self.width() // 2, area.center().y() - self.height() // 2)
        self._t0 = self._stage_t0 = time.monotonic()
        self.show()
        self._timer.start()
        self.repaint()

    def finish(self) -> None:
        self._timer.stop()
        self.hide()
        self.close()

    # -- drawing -------------------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # type: ignore[no-untyped-def]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        gradient = QLinearGradient(0, 0, width, height)
        gradient.setColorAt(0.0, QColor("#1c2b44"))
        gradient.setColorAt(1.0, QColor("#0e1726"))
        painter.setBrush(gradient)
        painter.setPen(QPen(QColor("#3b5a8a"), 2))
        painter.drawRoundedRect(QRectF(1, 1, width - 2, height - 2), 10, 10)

        self._paint_logo(painter, QPointF(90, 112), 46)

        painter.setPen(QColor("#ffffff"))
        title_font = QFont(self.font())
        title_font.setPixelSize(40)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.drawText(QRectF(160, 62, width - 180, 54), Qt.AlignmentFlag.AlignVCenter, PRODUCT_NAME)
        sub_font = QFont(self.font())
        sub_font.setPixelSize(14)
        painter.setFont(sub_font)
        painter.setPen(QColor("#9fb6d8"))
        version_text = f"{TAGLINE}　版本 {self.version}" if self.version else TAGLINE
        painter.drawText(QRectF(162, 116, width - 180, 24), Qt.AlignmentFlag.AlignVCenter, version_text)

        bar = QRectF(36, 214, width - 72, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#243653"))
        painter.drawRoundedRect(bar, 6, 6)
        filled = QRectF(bar.left(), bar.top(), max(12.0, bar.width() * self._fraction), bar.height())
        fill = QLinearGradient(filled.left(), 0, filled.right(), 0)
        fill.setColorAt(0.0, QColor("#3d8bff"))
        fill.setColorAt(1.0, QColor("#5fd0ff"))
        painter.setBrush(fill)
        painter.drawRoundedRect(filled, 6, 6)

        status_font = QFont(self.font())
        status_font.setPixelSize(14)
        painter.setFont(status_font)
        painter.setPen(QColor("#dbe6f7"))
        painter.drawText(
            QRectF(36, 236, width - 200, 24), Qt.AlignmentFlag.AlignVCenter, self.status_text
        )
        painter.setPen(QColor("#8ba3c7"))
        painter.drawText(
            QRectF(width - 164, 236, 128, 24),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            f"{int(self._fraction * 100)}%　{format_elapsed(self.elapsed)}",
        )
        painter.end()

    @staticmethod
    def _paint_logo(painter: QPainter, centre: QPointF, size: float) -> None:
        """An isometric cube whose top face carries a dimensioned sketch square."""
        dx, dy = size * math.cos(math.radians(30)), size * 0.5

        def pt(x: float, y: float) -> QPointF:
            return QPointF(centre.x() + x, centre.y() + y)

        top = QPolygonF([pt(0, -size), pt(dx, -dy), pt(0, 0), pt(-dx, -dy)])
        left = QPolygonF([pt(-dx, -dy), pt(0, 0), pt(0, size), pt(-dx, dy)])
        right = QPolygonF([pt(dx, -dy), pt(0, 0), pt(0, size), pt(dx, dy)])
        painter.setPen(QPen(QColor("#0e1726"), 1.5))
        for polygon, colour in ((top, "#7fc4ff"), (left, "#3d8bff"), (right, "#2b62c4")):
            painter.setBrush(QColor(colour))
            painter.drawPolygon(polygon)
        painter.setPen(QPen(QColor("#ffffff"), 1.6, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        k = 0.55
        inner = QPolygonF(
            [pt(0, -dy - dy * k), pt(dx * k, -dy), pt(0, -dy + dy * k), pt(-dx * k, -dy)]
        )
        painter.drawPolygon(inner)
