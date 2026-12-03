"""The 「AI 助手」 panel: chat with Claude, which builds the model through the same Commands.

The panel owns the conversation widgets and one ``ModelingAssistant`` per document. The request
runs on a worker thread (``chat_runner``); every document change it makes runs on the GUI thread, so
the tree and the 3D view update live, and the whole request is one undo step 「AI：…」.
While a request runs the document is locked against user edits (``DocumentController.set_locked``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEventLoop, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.ai_selection import selection_text
from shincad.gui.chat_runner import AssistantRunner
from shincad.gui.chat_widgets import Bubble, InputEdit, Notice, ToolLine, shorten_json
from shincad.gui.document_controller import DocumentController
from shincad.gui.selection import SelectionModel

_logger = logging.getLogger("shincad.gui.chat")

LOCK_REASON = "AI 助手正在建模"
#: Conversations longer than this (characters, about a third of it in tokens) are compacted first.
COMPACT_CHARS = 120_000
KEEP_TURNS = 2
STOP_WAIT_MS = 5000
EMPTY_HINT = "用中文描述想建的零件，例如：\n「畫一個 100×60×20 的板子，四角各一個 M6 柱孔」"
DRAWING_HINT = "用中文描述想做的工程圖，例如：\n「放標準三視圖，匯入模型尺寸，再加一個通過中心的 A-A 剖面」"
ASSEMBLY_HINT = "用中文描述想做的組合件，例如：\n「插入底板和兩個接頭，從 J1 的腳位 1 拉一條紅線到 J2 的腳位 2」"
_STATUS = {"thinking": "思考中…", "writing": "回覆中…"}


def _short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def _safe(text: str) -> str:
    from shincad.llm.claude_redact import scrub_text

    return scrub_text(text)


def _default_key_check() -> bool:
    """Is a key configured? Looks only at whether one exists; it is never decrypted here."""
    import os

    from shincad.llm import PROVIDER_ANTHROPIC, keystore, load_config
    from shincad.llm import config as llm_config

    config = load_config()
    if config.provider != PROVIDER_ANTHROPIC:
        return True
    if config.api_key and config.api_key.strip():
        return True
    if keystore.is_supported() and keystore.key_store_path().exists():
        return True
    return bool((os.environ.get(llm_config.CLAUDE_API_KEY_ENV) or "").strip())


def _default_client_factory() -> Any:
    from shincad.llm import create_client

    return create_client()


def _default_model_name() -> str:
    from shincad.llm import load_config

    return load_config().active_model


def _fmt(n: int) -> str:
    return f"{n:,}"


def usage_text(usage: Any) -> str:
    """「輸入 1,234（快取 800）／輸出 56」 for a ``TokenUsage``."""
    cached = f"（快取讀取 {_fmt(usage.cache_read_tokens)}）" if usage.cache_read_tokens else ""
    return f"輸入 {_fmt(usage.prompt_tokens)}{cached}／輸出 {_fmt(usage.completion_tokens)}"


class ChatPanel(QWidget):
    """Conversation view, input box and the plumbing to the modeling assistant."""

    #: The user wants the 「AI 助手設定」 dialog.
    settings_requested = Signal()
    #: A request started or ended.
    busy_changed = Signal(bool)

    def __init__(
        self,
        controller: DocumentController,
        selection: SelectionModel | None = None,
        parent: QWidget | None = None,
        *,
        assembly: bool = False,
        drawing: bool = False,
        context_provider: Callable[[], str | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.selection = selection
        #: True in an assembly window: the assistant gets the assembly tools and prompt.
        self.assembly = assembly
        #: True in a drawing window: the assistant gets the drawing toolset and prompt.
        self.drawing = drawing
        self._context_provider = context_provider
        # Replaceable (tests use fakes): how to get a client, whether a key exists, the model name.
        self.client_factory: Callable[[], Any] = _default_client_factory
        self.key_check: Callable[[], bool] = _default_key_check
        self.model_name: Callable[[], str] = _default_model_name
        #: returns a reason when a request must not start now (sketch or feature form open), else None
        self.can_start: Callable[[], str | None] = lambda: None
        self.runner = AssistantRunner(self)
        self._assistant: Any = None
        self._assistant_session: Any = None
        self._stale = False  # settings changed while a request ran
        self._stream: Bubble | None = None
        self._tools: dict[str, ToolLine] = {}
        #: (kind, widget, what sits in the layout: the widget itself or a wrapper that indents it)
        self._entries: list[tuple[str, QWidget, QWidget]] = []
        self._hint: QLabel | None = None
        self._last_text = ""
        self._compactions = 0
        self._build()
        self.runner.event.connect(self._on_event)
        self.runner.failed.connect(self._on_failed)
        self.runner.busy_changed.connect(self._on_busy)
        controller.replaced.connect(self._on_document_replaced)
        if selection is not None:
            selection.changed.connect(self._update_selection_label)
        self._show_hint()
        self._update_controls()

    # -- construction -----------------------------------------------------------------------------

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)
        header = QHBoxLayout()
        self.model_label = QLabel(self)
        self.model_label.setToolTip("目前使用的模型（在「工具 → AI 助手設定」更改）")
        self.new_button = QPushButton("新對話", self)
        self.new_button.setToolTip("清除對話記錄，助理重新開始（模型不會被復原）")
        self.new_button.clicked.connect(self.new_conversation)
        header.addWidget(self.model_label, 1)
        header.addWidget(self.new_button, 0)
        root.addLayout(header)

        self.pages = QStackedWidget(self)
        root.addWidget(self.pages, 1)
        # page 0: the conversation
        self.scroll = QScrollArea(self.pages)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.StyledPanel)
        self.messages = QWidget()
        self.column = QVBoxLayout(self.messages)
        self.column.setContentsMargins(6, 6, 6, 6)
        self.column.setSpacing(6)
        self.column.addStretch(1)
        self.scroll.setWidget(self.messages)
        self.pages.addWidget(self.scroll)
        # page 1: no key yet
        self.no_key_page = QWidget(self.pages)
        box = QVBoxLayout(self.no_key_page)
        box.addStretch(1)
        self.no_key_label = QLabel(
            "尚未設定 Claude API 金鑰。\n\n要用 AI 助手建模，請先輸入金鑰（只存在這台電腦，以 Windows 帳號加密保存）。",
            self.no_key_page,
        )
        self.no_key_label.setWordWrap(True)
        self.no_key_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.settings_button = QPushButton("開啟「AI 助手設定」", self.no_key_page)
        self.settings_button.clicked.connect(self.settings_requested.emit)
        box.addWidget(self.no_key_label)
        box.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignCenter)
        box.addStretch(1)
        self.pages.addWidget(self.no_key_page)

        self.status_label = QLabel(self)
        self.status_label.setStyleSheet("color:#666;")
        self.usage_label = QLabel(self)
        self.usage_label.setStyleSheet("color:#666; font-size:11px;")
        self.usage_label.setWordWrap(True)
        self.selection_label = QLabel(self)
        self.selection_label.setStyleSheet("color:#666; font-size:11px;")
        root.addWidget(self.status_label)
        root.addWidget(self.usage_label)
        root.addWidget(self.selection_label)

        self.input = InputEdit(self)
        self.input.setPlaceholderText(f"描述想{'做的工程圖' if self.drawing else '做的組合件' if self.assembly else '建的零件'}…（Enter 送出，Shift+Enter 換行）")
        self.input.setFixedHeight(64)
        self.input.submitted.connect(self.submit)
        root.addWidget(self.input)
        buttons = QHBoxLayout()
        self.send_button = QPushButton("送出", self)
        self.send_button.setDefault(True)
        self.send_button.clicked.connect(self.submit)
        self.stop_button = QPushButton("停止", self)
        self.stop_button.setToolTip("停止目前的請求；已套用的變更保留，可用 Ctrl+Z 一次復原")
        self.stop_button.clicked.connect(self.stop)
        buttons.addStretch(1)
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.send_button)
        root.addLayout(buttons)
        self.setFocusProxy(self.input)

    # -- public API ----------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.runner.busy

    def transcript(self) -> list[tuple[str, str]]:
        """(kind, text) of every message so far: user, assistant, tool, usage, error, warning, info."""
        out = []
        for kind, widget, _ in self._entries:
            if isinstance(widget, (Bubble, ToolLine, Notice)):
                out.append((kind, widget.text))
            elif isinstance(widget, QLabel):
                out.append((kind, widget.text()))
        return out

    def tool_lines(self) -> list[ToolLine]:
        return [w for _, w, _ in self._entries if isinstance(w, ToolLine)]

    def refresh_state(self) -> None:
        """Re-read key and model: show the key prompt or the conversation."""
        try:
            has_key = bool(self.key_check())
        except Exception:  # noqa: BLE001
            _logger.exception("key check failed")
            has_key = False
        self.pages.setCurrentIndex(0 if has_key else 1)
        try:
            name = self.model_name()
        except Exception:  # noqa: BLE001
            name = ""
        self.model_label.setText(f"模型：{name}" if name else "模型：（未設定）")
        self._update_controls()

    def settings_changed(self) -> None:
        """The settings dialog saved: use the new key and model from the next request on."""
        if self.busy:
            self._stale = True
        else:
            self._drop_assistant("設定已變更，對話已重新開始。")
        self.refresh_state()

    def submit(self) -> None:
        """Send the text in the input box."""
        text = self.input.toPlainText().strip()
        if not text or self.busy or self.pages.currentIndex() != 0:
            return
        reason = self.can_start()
        if reason:
            self._add_notice("warning", reason)
            return
        if self._send(text):
            self.input.clear()

    def retry_last(self) -> None:
        if self._last_text and not self.busy and self.pages.currentIndex() == 0:
            self._send(self._last_text, show_user=False)

    def stop(self) -> None:
        if self.busy:
            self.status_label.setText("正在停止…")
            self.runner.cancel()

    def new_conversation(self) -> None:
        if self.busy:
            return
        self._drop_assistant(None)
        for _, _, holder in self._entries:
            holder.setParent(None)  # type: ignore[call-overload]
            holder.deleteLater()
        self._entries.clear()
        self._tools.clear()
        self._stream = None
        self._last_text = ""
        self._compactions = 0
        self.usage_label.clear()
        self.status_label.clear()
        self._show_hint()
        self._update_controls()

    def stop_and_wait(self, timeout_ms: int = STOP_WAIT_MS) -> bool:
        """Cancel a running request and wait (with the event loop running) until it has ended."""
        if not self.busy:
            return True
        loop = QEventLoop()

        def ended(flag: bool) -> None:
            if not flag:
                loop.quit()

        self.runner.busy_changed.connect(ended)
        QTimer.singleShot(timeout_ms, loop.quit)
        self.runner.cancel()
        if self.busy:
            loop.exec()
        self.runner.busy_changed.disconnect(ended)
        return not self.busy

    def shutdown(self) -> None:
        """Window is closing: end the request without leaving the document locked or a thread waiting."""
        self.stop_and_wait()
        self.runner.shutdown(1.0)
        self.controller.set_locked(None)

    # -- sending ------------------------------------------------------------------------------------

    def _send(self, text: str, *, show_user: bool = True) -> bool:
        assistant = self._ensure_assistant()
        if assistant is None:
            return False
        self._compact_if_long(assistant)
        if show_user:
            self._add_user(text)
        self._last_text = text
        self._stream = None
        self.status_label.setText(_STATUS["thinking"])
        self.controller.set_locked(LOCK_REASON)
        try:
            self.runner.start(assistant, text)
        except RuntimeError as exc:
            self.controller.set_locked(None)
            self._add_notice("error", _safe(str(exc)))
            return False
        return True

    def _ensure_assistant(self) -> Any:
        if self._assistant is not None and self._assistant_session is not self.controller.session:
            self._drop_assistant("已切換文件，對話重新開始。")
        if self._assistant is None:
            try:
                from shincad.llm import ModelingAssistant
                from shincad.llm.assistant import ASSEMBLY_SYSTEM_PROMPT, DRAWING_SYSTEM_PROMPT, SYSTEM_PROMPT
                from shincad.llm.assistant_tools import build_toolset

                client = self.client_factory()
                self._assistant = ModelingAssistant(
                    self.controller.session,
                    client,
                    executor=self.runner.executor,
                    context_provider=self._selection_context,
                    toolset=build_toolset(
                        self.controller.session.registry, include_assembly=self.assembly, include_drawing=self.drawing, lazy=True
                    ),
                    system_prompt=DRAWING_SYSTEM_PROMPT if self.drawing else ASSEMBLY_SYSTEM_PROMPT if self.assembly else SYSTEM_PROMPT,
                )
                self._assistant_session = self.controller.session
            except Exception as exc:  # noqa: BLE001 - shown to the user, never raised into the GUI
                _logger.exception("could not create the assistant")
                self._add_notice("error", f"無法啟動 AI 助手：{_safe(str(exc)) or type(exc).__name__}")
                return None
        return self._assistant

    def _selection_context(self) -> str | None:
        if self._context_provider is not None:
            return self._context_provider()
        if self.selection is None:
            return None
        return selection_text(self.controller, self.selection)

    def _drop_assistant(self, note: str | None) -> None:
        had = self._assistant is not None
        self._assistant = None
        self._assistant_session = None
        self._stale = False
        self.usage_label.clear()
        if had and note and self._entries:
            self._add_notice("info", note)

    def _compact_if_long(self, assistant: Any) -> None:
        try:
            if assistant.history_chars() <= COMPACT_CHARS:
                return
            changed = assistant.compact_history(KEEP_TURNS)
        except Exception:  # noqa: BLE001 - compaction is an optimisation
            _logger.exception("compacting the conversation failed")
            return
        if changed:
            self._compactions += 1
            self._add_notice(
                "info",
                f"對話已很長，為節省 token，已省略較舊的 {changed} 筆工具結果與模型狀態"
                f"（保留你的訊息、助理的回覆與最近 {KEEP_TURNS} 輪）。",
            )

    # -- events from the worker (GUI thread) -------------------------------------------------------------

    def _on_busy(self, flag: bool) -> None:
        if not flag:
            self.controller.set_locked(None)
            self.status_label.clear()
            if self._stale:
                self._drop_assistant("設定已變更，對話已重新開始。")
        self._update_controls()
        self.busy_changed.emit(flag)

    def _on_event(self, event: Any) -> None:
        from shincad.llm import (
            AssistantError,
            AssistantReasoning,
            AssistantText,
            RequestFinished,
            ToolFinished,
            ToolStarted,
        )

        if isinstance(event, AssistantText):
            if self._stream is None:
                self._stream = self._add_bubble("assistant")
            self._stream.append(event.text)
            self.status_label.setText(_STATUS["writing"])
            self._scroll_down()
        elif isinstance(event, AssistantReasoning):
            self.status_label.setText(_STATUS["thinking"])
        elif isinstance(event, ToolStarted):
            self._end_stream()
            self._tool_started(event)
        elif isinstance(event, ToolFinished):
            self._tool_finished(event)
        elif isinstance(event, AssistantError):
            self._end_stream()
            self._show_error(event)
        elif isinstance(event, RequestFinished):
            self._end_stream()
            self._request_finished(event)

    def _on_failed(self, message: str) -> None:
        self._end_stream()
        self._add_notice("error", f"請求失敗：{_safe(message)}", retry=True)

    def _tool_started(self, event: Any) -> None:
        title = f"… {self._tool_label(event.name, event.arguments)}"
        line = ToolLine(title)
        self._tools[event.call_id] = line
        self._add_widget("tool", line)
        self.status_label.setText(f"執行：{self._tool_label(event.name, event.arguments)}…")

    def _tool_finished(self, event: Any) -> None:
        line = self._tools.pop(event.call_id, None)
        if line is None:  # a call that never started (answered after an interruption)
            line = ToolLine("")
            self._add_widget("tool", line)
        label = self._tool_label(event.name, None)
        result = event.result if isinstance(event.result, dict) else {}
        if event.ok:
            title = f"✓ {self._tool_done_text(event.name, result)}"
        else:
            title = f"✗ {label}失敗：{_short(str(result.get('error', '未知原因')))}"
        line.finish(event.ok, title, shorten_json(result))

    def _show_error(self, event: Any) -> None:
        message = _safe(event.message)
        if event.kind == "cancelled":
            self._add_notice("info", "已停止。")
        elif event.kind in ("step_limit", "length"):
            self._add_notice("warning", message)
        elif event.kind == "refused":
            self._add_notice("error", f"模型拒絕回應：{message}")
        else:
            self._add_notice("error", message, retry=True)

    def _request_finished(self, event: Any) -> None:
        parts = []
        if event.usage.total_tokens:
            parts.append(f"本次 {usage_text(event.usage)} tokens")
        if event.changed:
            parts.append("變更可按 Ctrl+Z 一次復原")
        if parts:
            label = QLabel("｜".join(parts))
            label.setStyleSheet("color:#777; font-size:11px;")
            label.setWordWrap(True)
            self._add_widget("usage", label)
        total = event.conversation_usage
        self.usage_label.setText(
            f"對話累計：{usage_text(total)} tokens（{total.model_calls} 次模型呼叫）"
        )
        self._scroll_down()

    # -- tool descriptions -----------------------------------------------------------------------------

    def _spec_label(self, command: str) -> str:
        try:
            return self.controller.session.registry.get(command).label
        except KeyError:
            return command

    def _tool_label(self, name: str, arguments: dict[str, Any] | None) -> str:
        """What the tool does, in Chinese (「新增特徵 伸長填料」)."""
        from shincad.llm.assistant_tools import MODEL_STATE_TOOL, MORE_TOOLS_TOOL, VARIANT_SEPARATOR

        if name == MODEL_STATE_TOOL:
            return "讀取模型狀態"
        if name == MORE_TOOLS_TOOL:
            category = arguments.get("category") if isinstance(arguments, dict) else None
            return f"啟用更多工具 {category}" if isinstance(category, str) else "啟用更多工具"
        command, _, variant = name.partition(VARIANT_SEPARATOR)
        label = self._spec_label(command)
        if variant:
            try:
                from shincad.core.features import get_feature_type

                label = f"{label} {get_feature_type(variant).label}"
            except KeyError:
                label = f"{label} {variant}"
        return label

    def _tool_done_text(self, name: str, result: dict[str, Any]) -> str:
        label = self._tool_label(name, None)
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        feature = self._feature_name(data.get("feature_id"))
        if feature and name.startswith("feature_add"):
            return f"新增特徵 {feature}"
        if feature:
            return f"{label} {feature}"
        extra = data.get("name") or data.get("part_id")
        return f"{label} {extra}" if extra else label

    def _feature_name(self, feature_id: Any) -> str:
        part = self.controller.part
        if part is None or not isinstance(feature_id, str):
            return ""
        return next((f.name for f in part.features if f.id == feature_id), "")

    # -- widgets ----------------------------------------------------------------------------------

    def _add_widget(self, kind: str, widget: QWidget, *, left: int = 0, right: int = 0) -> None:
        if self._hint is not None:
            self._hint.setParent(None)  # type: ignore[call-overload]
            self._hint.deleteLater()
            self._hint = None
        holder = widget
        if left or right:
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(left, 0, right, 0)
            row.addWidget(widget)
        stick = self._at_bottom()
        self.column.insertWidget(self.column.count() - 1, holder)
        self._entries.append((kind, widget, holder))
        if stick:
            self._scroll_down()

    def _add_bubble(self, role: str) -> Bubble:
        bubble = Bubble(role)
        self._add_widget(role, bubble, left=28 if role == "user" else 0, right=0 if role == "user" else 14)
        return bubble

    def _add_user(self, text: str) -> None:
        self._add_bubble("user").set_text(text)

    def _add_notice(self, kind: str, text: str, *, retry: bool = False) -> None:
        button = ("重試", self.retry_last) if retry else None
        self._add_widget(kind, Notice(kind, text, button))

    def _show_hint(self) -> None:
        self._hint = QLabel(DRAWING_HINT if self.drawing else ASSEMBLY_HINT if self.assembly else EMPTY_HINT)
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color:#777; padding:12px;")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.column.insertWidget(0, self._hint)

    def _end_stream(self) -> None:
        if self._stream is not None:
            self._stream.finish()
            self._stream = None

    def _at_bottom(self) -> bool:
        bar = self.scroll.verticalScrollBar()
        return bar.value() >= bar.maximum() - 24

    def _scroll_down(self) -> None:
        QTimer.singleShot(0, self._do_scroll)

    def _do_scroll(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _update_controls(self) -> None:
        busy = self.busy
        ready = self.pages.currentIndex() == 0
        self.send_button.setEnabled(ready and not busy)
        self.stop_button.setEnabled(busy)
        self.new_button.setEnabled(not busy)
        self.input.setEnabled(ready)
        self._update_selection_label()

    def _update_selection_label(self) -> None:
        count = len(self.selection) if self.selection is not None else 0
        self.selection_label.setText(f"目前選取 {count} 個項目，會一併告訴助理" if count else "")

    def _on_document_replaced(self) -> None:
        if self._assistant is not None:
            self._drop_assistant("已切換文件，對話已重新開始。")

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().showEvent(event)
        self.refresh_state()
