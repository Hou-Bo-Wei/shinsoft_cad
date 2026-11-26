"""Exceptions shared by the LLM clients."""

from __future__ import annotations


class LlmError(Exception):
    """Base class for all LLM-layer errors; messages are zh-TW, key-free."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status

    def __str__(self) -> str:
        return self.message


class LlmConnectionError(LlmError):
    """Could not reach the server (DNS failure, refused, reset, broken stream)."""


class LlmTimeoutError(LlmError):
    """Connect or read timeout."""


class LlmAuthError(LlmError):
    """HTTP 401/403."""


class LlmRateLimitError(LlmError):
    """HTTP 429."""

    def __init__(self, message: str, *, status: int | None = 429, retry_after: float | None = None) -> None:
        super().__init__(message, status=status)
        self.retry_after = retry_after


class LlmServerError(LlmError):
    """HTTP 5xx."""


class LlmRequestError(LlmError):
    """Other 4xx client errors (e.g. 400 context too long)."""


class LlmResponseError(LlmError):
    """Response is not valid JSON/SSE or is missing required fields."""


class LlmRefusalError(LlmResponseError):
    """The model declined to answer (Claude ``stop_reason: "refusal"``)."""

    def __init__(self, message: str, *, category: str | None = None, usage: object = None) -> None:
        super().__init__(message)
        self.category = category
        self.usage = usage


class LlmTlsError(LlmError):
    """TLS certificate verification failed (non-retriable)."""


class LlmCancelled(LlmError):
    """The operation was cancelled by the caller."""
