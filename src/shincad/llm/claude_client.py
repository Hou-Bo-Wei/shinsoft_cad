"""Claude API client with the same interface as the OpenAI-compatible ``LlmClient``.

The Anthropic SDK is not imported with this module. Importing it takes seconds, so it
happens on a background thread: at the first request, or earlier through
``ClaudeClient.preload_sdk``.
"""

from __future__ import annotations

import importlib
import math
import os
import threading
import time
import urllib.parse
from types import ModuleType
from typing import Any, Callable, Iterator, TypeVar

from .claude_messages import build_params
from .claude_redact import Secret, protect
from .claude_stream import ClaudeAccumulator
from .config import ANTHROPIC_BASE_URL, ANTHROPIC_KEY_PREFIX, MAX_CLAUDE_MAX_TOKENS, LlmConfig
from .errors import LlmAuthError, LlmCancelled, LlmRequestError, LlmResponseError
from .types import ChatResult, StreamDone, StreamEvent

_ALLOWED_OVERRIDES = {"model", "temperature", "max_tokens", "timeout_read"}
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MAX_MODEL_PAGES = 100
_IMPORT_TICK_SECONDS = 0.05

_T = TypeVar("_T")


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise LlmCancelled("請求已被使用者取消")


def _positive(value: Any, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise LlmRequestError(f"「{name}」設定無效：必須是正的有限數字")
    return float(value)


class _SdkImport:
    """One attempt to import ``claude_transport``, and with it the SDK, on its own thread.

    An import cannot be interrupted, so a cancelled caller only stops waiting for it.
    """

    def __init__(self) -> None:
        self.done = threading.Event()
        self.module: ModuleType | None = None
        self.failure = ""
        threading.Thread(target=self._run, daemon=True, name="shincad-llm-import").start()

    def _run(self) -> None:
        try:
            self.module = importlib.import_module(".claude_transport", __package__)
        except ImportError as exc:
            self.failure = f"無法載入 Claude SDK（缺少 {exc.name}）；請安裝 requirements.txt 的套件"
        except BaseException as exc:  # noqa: BLE001 - reported to whoever is waiting
            self.failure = f"無法載入 Claude SDK（{type(exc).__name__}）"
        finally:
            self.done.set()


_import_lock = threading.Lock()
_sdk_import: _SdkImport | None = None


def _start_import() -> _SdkImport:
    """The running or successful attempt; a failed one is followed by a new attempt."""
    global _sdk_import
    with _import_lock:
        if _sdk_import is None or (_sdk_import.done.is_set() and _sdk_import.module is None):
            _sdk_import = _SdkImport()
        return _sdk_import


def _transport(cancel: threading.Event | None) -> ModuleType:
    attempt = _start_import()
    while not attempt.done.wait(_IMPORT_TICK_SECONDS):
        _check_cancel(cancel)
    if attempt.module is None:
        raise LlmRequestError(attempt.failure)
    return attempt.module


def _key_problem(secret: Secret, config: LlmConfig) -> str | None:
    value = secret.reveal()
    if not value:
        return "尚未設定 Claude API 金鑰。請到「AI 助手設定」輸入 API 金鑰。"
    if not value.isascii() or not value.isprintable() or any(c.isspace() for c in value):
        return "Claude API 金鑰格式不正確（含有空白、換行或非半形字元）。請到「AI 助手設定」重新輸入。"
    if not value.startswith(ANTHROPIC_KEY_PREFIX):
        for name in {config.api_key_env, "LITELLM_API_KEY"}:
            if name and os.environ.get(name, "").strip() == value:
                return "這把金鑰是 OpenAI 相容閘道的金鑰，不會傳給 Anthropic。請到「AI 助手設定」輸入 Claude 金鑰。"
    return None


class ClaudeClient:
    """Chat with Claude. Safe to share between threads: each call has its own connection.

    The API key is looked up on every call, so a replaced key takes effect at once.
    Changes to ``config`` (model, effort, ...) also apply from the next call.
    """

    def __init__(self, config: LlmConfig, *, base_url: str | None = None) -> None:
        """``base_url`` exists for tests only and must be a loopback address."""
        if base_url is not None and base_url != ANTHROPIC_BASE_URL:
            parsed = urllib.parse.urlsplit(base_url)
            if parsed.scheme not in ("http", "https") or parsed.hostname not in _LOOPBACK_HOSTS:
                raise ValueError(
                    f"Claude 的網址固定為 {ANTHROPIC_BASE_URL}；base_url 參數只接受本機測試位址"
                )
        self.config = config
        self.base_url = base_url or ANTHROPIC_BASE_URL

    @staticmethod
    def preload_sdk() -> threading.Event:
        """Import the SDK in the background so that the first request does not wait for it.

        For application start-up: returns at once, is safe to repeat and sends nothing.
        The event is set when the attempt has finished. A failure is not raised here;
        the next request tries again and reports it.
        """
        return _start_import().done

    def _secret(self) -> Secret:
        secret = Secret((self.config.resolve_claude_key() or "").strip())
        problem = _key_problem(secret, self.config)
        if problem is not None:
            raise LlmAuthError(problem)
        protect(secret)
        return secret

    def _open(
        self,
        transport: ModuleType,
        secret: Secret,
        cancel: threading.Event | None,
        timeout_read: float,
    ) -> Any:
        return transport.open_client(
            secret=secret,
            base_url=self.base_url,
            cancel=cancel,
            timeout_connect=self.config.timeout_connect,
            timeout_read=timeout_read,
            max_retries=self.config.max_retries,
        )

    # ---------------------------------------------------------------- chat
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        *,
        cancel: threading.Event | None = None,
        **overrides: Any,
    ) -> ChatResult:
        """Return the complete reply (streamed internally)."""
        result: ChatResult | None = None
        for event in self.stream(messages, tools, tool_choice, cancel=cancel, **overrides):
            if isinstance(event, StreamDone):
                result = event.result
        if result is None:  # pragma: no cover - stream() ends with StreamDone or raises
            raise LlmResponseError("串流未產生任何結果")
        return result

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        *,
        cancel: threading.Event | None = None,
        **overrides: Any,
    ) -> Iterator[StreamEvent]:
        """Yield TextDelta/ReasoningDelta/ToolCallDelta events, then StreamDone.

        Overrides: model, max_tokens, timeout_read. ``temperature`` is accepted for
        interface compatibility but not sent (Claude takes no sampling settings).
        """
        _check_cancel(cancel)
        unknown = sorted(set(overrides) - _ALLOWED_OVERRIDES)
        if unknown:
            raise TypeError(f"不支援的參數：{', '.join(unknown)}")
        model = overrides.get("model")
        model = self.config.claude_model if model is None else model
        if not isinstance(model, str) or not model:
            raise LlmRequestError("「model」必須是非空字串")
        max_tokens = overrides.get("max_tokens")
        max_tokens = self.config.claude_max_tokens if max_tokens is None else max_tokens
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens <= 0:
            raise LlmRequestError("「max_tokens」必須是正整數")
        max_tokens = min(max_tokens, MAX_CLAUDE_MAX_TOKENS)
        timeout_read = overrides.get("timeout_read")
        timeout_read = self.config.timeout_read if timeout_read is None else timeout_read
        timeout_read = _positive(timeout_read, "timeout_read")
        secret = self._secret()
        params = build_params(
            messages, tools, tool_choice, model=model, max_tokens=max_tokens, effort=self.config.effort
        )
        transport = _transport(cancel)
        accumulator = ClaudeAccumulator(secret)
        failure: BaseException | None = None
        try:
            yield from self._receive(transport, params, secret, cancel, timeout_read, accumulator)
            result = accumulator.finish()
        except BaseException as exc:  # noqa: BLE001 - everything is translated or re-raised
            failure = transport.translate(exc, secret, model)
            if failure is None:
                raise
        # Raised outside the except block so the SDK exception is not chained to it.
        if failure is not None:
            raise failure
        _check_cancel(cancel)
        yield StreamDone(result=result)

    def _receive(
        self,
        transport: ModuleType,
        params: dict[str, Any],
        secret: Secret,
        cancel: threading.Event | None,
        timeout_read: float,
        accumulator: ClaudeAccumulator,
    ) -> Iterator[StreamEvent]:
        with self._open(transport, secret, cancel, timeout_read) as client:
            messages = client.beta.messages.with_streaming_response
            with messages.create(**params, stream=True) as response:
                for name, data in transport.sse_events(response):
                    for event in accumulator.feed(name, data):
                        _check_cancel(cancel)
                        yield event
                    _check_cancel(cancel)
                    if accumulator.done:
                        break

    # -------------------------------------------------------------- models
    def _query(
        self, run: Callable[[Any], _T], cancel: threading.Event | None, model: str
    ) -> _T:
        _check_cancel(cancel)
        timeout_read = _positive(self.config.timeout_read, "timeout_read")
        secret = self._secret()
        transport = _transport(cancel)
        failure: BaseException | None = None
        try:
            with self._open(transport, secret, cancel, timeout_read) as client:
                value = run(client)
        except BaseException as exc:  # noqa: BLE001 - everything is translated or re-raised
            failure = transport.translate(exc, secret, model)
            if failure is None:
                raise
        if failure is not None:
            raise failure
        _check_cancel(cancel)
        return value

    def list_models(self, *, cancel: threading.Event | None = None) -> list[str]:
        """Model ids available to the key (no token cost)."""

        def run(client: Any) -> list[str]:
            found: list[str] = []
            page = client.models.list(limit=1000)
            for _ in range(_MAX_MODEL_PAGES):
                data = getattr(page, "data", None)
                if not isinstance(data, list):
                    raise LlmResponseError("模型清單回應缺少 data 陣列")
                found += [m.id for m in data if isinstance(getattr(m, "id", None), str)]
                if not page.has_next_page():
                    break
                _check_cancel(cancel)
                page = page.get_next_page()
            return found

        return self._query(run, cancel, self.config.claude_model)

    def ping(self, *, cancel: threading.Event | None = None) -> float:
        """Check the key and the configured model (no token cost); return elapsed seconds."""
        model = self.config.claude_model

        def run(client: Any) -> None:
            info = client.models.retrieve(model)
            if not isinstance(getattr(info, "id", None), str):
                raise LlmResponseError("模型查詢的回應格式不正確")

        start = time.perf_counter()
        self._query(run, cancel, model)
        return time.perf_counter() - start
