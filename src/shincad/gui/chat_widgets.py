"""Building blocks of the chat panel: auto-sized text, bubbles, tool lines, notices."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.chat_markdown import markdown_to_html

TEXT_COLOR = "#1f2328"
RENDER_INTERVAL_MS = 60
DETAIL_LIMIT = 1500

_BUBBLE_STYLES = {
    "user": "background:#d9e8ff; border-radius:8px;",
    "assistant": "background:#ffffff; border:1px solid #d9dde2; border-radius:8px;",
}
_NOTICE_STYLES = {
    "error": "background:#fde2e2; border:1px solid #e5a3a3; border-radius:6px; color:#8a1c1c;",
    "warning": "background:#fff3cd; border:1px solid #e6cf85; border-radius:6px; color:#6b5200;",
    "info": "background:#eef0f2; border-radius:6px; color:#444;",
}


class AutoText(QTextBrowser):
    """A read-only rich-text view whose height follows its content (no inner scrolling)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.document().setDocumentMargin(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.setStyleSheet(f"background:transparent; color:{TEXT_COLOR};")
        self._fitting = False
        self.document().documentLayout().documentSizeChanged.connect(lambda _size: self._fit())

    def _fit(self) -> None:
        if self._fitting:
            return
        self._fitting = True
        try:
            width = self.viewport().width()
            if width > 0:
                self.document().setTextWidth(width)
            height = int(self.document().size().height()) + 2
            if height != self.height():
                self.setFixedHeight(height)
        finally:
            self._fitting = False

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        self._fit()

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().showEvent(event)
        self._fit()

    def minimumSizeHint(self):  # type: ignore[no-untyped-def]
        hint = super().minimumSizeHint()
        hint.setWidth(0)
        return hint


class Bubble(QFrame):
    """One chat message; the text is Markdown-lite for the assistant, plain for the user.

    ``append`` can be called many times while a reply streams in; the rendering is throttled.
    """

    def __init__(self, role: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.role = role
        self.setObjectName(f"bubble_{role}")
        self.setStyleSheet(f"QFrame#bubble_{role} {{ {_BUBBLE_STYLES[role]} }}")
        self._raw = ""
        self._dirty = False
        self.view = AutoText(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 5)
        layout.addWidget(self.view)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(RENDER_INTERVAL_MS)
        self._timer.timeout.connect(self.render)

    @property
    def text(self) -> str:
        return self._raw

    def set_text(self, text: str) -> None:
        self._raw = text
        self.render()

    def append(self, text: str) -> None:
        self._raw += text
        self._dirty = True
        if not self._timer.isActive():
            self._timer.start()

    def finish(self) -> None:
        self._timer.stop()
        self.render()

    def render(self) -> None:
        self._dirty = False
        if self.role == "assistant":
            self.view.setHtml(markdown_to_html(self._raw))
        else:
            self.view.setPlainText(self._raw)


class ToolLine(QWidget):
    """A compact line for one tool call: status, what it did, and expandable details."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ok: bool | None = None
        self._detail_text = ""
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 0, 0, 0)
        column.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.toggle = QToolButton(self)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setAutoRaise(True)
        self.toggle.setCheckable(True)
        self.toggle.setToolTip("顯示詳細內容")
        self.toggle.setFixedSize(16, 16)
        self.toggle.toggled.connect(self._toggled)
        self.label = QLabel(title, self)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label.setStyleSheet("color:#555;")
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.label, 1)
        column.addLayout(row)
        self.detail = QLabel(self)
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.setStyleSheet(
            "color:#444; background:#f6f7f8; font-family:Consolas,'Courier New',monospace; font-size:11px; padding:3px;"
        )
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.detail.hide()
        column.addWidget(self.detail)

    @property
    def text(self) -> str:
        return self.label.text()

    @property
    def details(self) -> str:
        return self._detail_text

    def finish(self, ok: bool, title: str, details: str) -> None:
        self.ok = ok
        self.label.setText(title)
        self.label.setStyleSheet("color:#2b6b2b;" if ok else "color:#a02020;")
        self._detail_text = details
        self.detail.setText(details)

    def _toggled(self, flag: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if flag else Qt.ArrowType.RightArrow)
        self.detail.setVisible(flag)


def shorten_json(value: Any, limit: int = DETAIL_LIMIT) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, indent=1)
    except (TypeError, ValueError):
        text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…（已截斷）"


class Notice(QFrame):
    """A system message (error, warning or info) with an optional action button."""

    def __init__(
        self,
        kind: str,
        text: str,
        button: tuple[str, Callable[[], None]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind
        self.setObjectName(f"notice_{kind}")
        self.setStyleSheet(f"QFrame#notice_{kind} {{ {_NOTICE_STYLES[kind]} }} QLabel {{ background:transparent; border:none; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 5, 8, 5)
        self.label = QLabel(text, self)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.label, 1)
        self.button: QPushButton | None = None
        if button is not None:
            self.button = QPushButton(button[0], self)
            callback = button[1]
            self.button.clicked.connect(lambda: (self.button.setEnabled(False), callback()))  # type: ignore[union-attr]
            row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)

    @property
    def text(self) -> str:
        return self.label.text()


class InputEdit(QPlainTextEdit):
    """Enter sends, Shift+Enter (or Ctrl+Enter) inserts a newline."""

    submitted = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
                self.insertPlainText("\n")
            else:
                self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)
