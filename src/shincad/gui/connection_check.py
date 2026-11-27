"""A connection test of the LLM settings that runs off the GUI thread.

The worker thread touches no Qt object, so whoever started it may be closed or
destroyed at any time; the owner polls ``done`` from the GUI thread.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from shincad.llm import (
    PROVIDER_ANTHROPIC,
    ChatClient,
    LlmAuthError,
    LlmCancelled,
    LlmConfig,
    LlmError,
)

ClientFactory = Callable[[LlmConfig], ChatClient]

THREAD_NAME = "shincad-connection-check"
_ANTHROPIC_KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")


def scrub(text: str, secret: str = "") -> str:
    """Mask ``secret`` and anything shaped like an Anthropic key before showing ``text``."""
    if secret:
        text = text.replace(secret, "***")
    return _ANTHROPIC_KEY_RE.sub("***", text)


class CheckStatus(Enum):
    OK = "ok"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class CheckResult:
    status: CheckStatus
    message: str


CANCELLED_RESULT = CheckResult(CheckStatus.CANCELLED, "已取消連線測試。")


def _describe_failure(error: LlmError, provider: str) -> str:
    # The Claude client already explains an invalid key, with advice.
    already_explained = "無效或已過期" in error.message
    if isinstance(error, LlmAuthError) and error.status == 401 and not already_explained:
        advice = (
            "請建立新的金鑰，貼到「API 金鑰」欄位後再測試一次。"
            if provider == PROVIDER_ANTHROPIC
            else "請確認金鑰環境變數的內容是否正確。"
        )
        return f"連線失敗：API 金鑰無效或已過期。{advice}\n詳細訊息：{error.message}"
    return f"連線失敗：{error.message}"


class ConnectionCheck:
    """One ``ping`` with the given settings, on its own daemon thread."""

    def __init__(self, config: LlmConfig, client_factory: ClientFactory) -> None:
        self.cancel_event = threading.Event()
        self._result: CheckResult | None = None
        self._thread = threading.Thread(
            target=self._run, args=(config, client_factory), name=THREAD_NAME, daemon=True
        )
        self._thread.start()

    @property
    def done(self) -> bool:
        return not self._thread.is_alive()

    @property
    def result(self) -> CheckResult:
        """The outcome; only meaningful once ``done``."""
        if self.cancel_event.is_set():
            return CANCELLED_RESULT
        if self._result is None:
            return CheckResult(CheckStatus.FAILED, "連線失敗：測試意外中止。")
        return self._result

    def cancel(self) -> None:
        self.cancel_event.set()

    def join(self, timeout: float) -> bool:
        """Wait for the thread; returns whether it has finished."""
        self._thread.join(timeout)
        return self.done

    def _run(self, config: LlmConfig, client_factory: ClientFactory) -> None:
        status = CheckStatus.FAILED
        try:
            seconds = client_factory(config).ping(cancel=self.cancel_event)
            status = CheckStatus.OK
            message = f"連線成功（模型 {config.active_model}，耗時 {seconds:.1f} 秒）。"
        except LlmCancelled:
            self._result = CANCELLED_RESULT
            return
        except LlmError as error:
            message = _describe_failure(error, config.provider)
        except Exception as error:  # noqa: BLE001 - an unknown error's text might quote the request
            message = f"連線失敗：發生未預期的錯誤（{type(error).__name__}）。"
        self._result = CheckResult(status, scrub(message, config.api_key or ""))
