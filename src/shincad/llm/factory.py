"""Choose the client for the configured provider."""

from __future__ import annotations

import threading
from typing import Any, Iterator, Protocol

from .claude_client import ClaudeClient
from .client import LlmClient
from .config import PROVIDER_ANTHROPIC, PROVIDER_OPENAI, LlmConfig, load_config
from .types import ChatResult, StreamEvent


class ChatClient(Protocol):
    """The interface both clients share."""

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        *,
        cancel: threading.Event | None = None,
        **overrides: Any,
    ) -> ChatResult: ...

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        *,
        cancel: threading.Event | None = None,
        **overrides: Any,
    ) -> Iterator[StreamEvent]: ...

    def list_models(self, *, cancel: threading.Event | None = None) -> list[str]: ...

    def ping(self, *, cancel: threading.Event | None = None) -> float: ...


def create_client(config: LlmConfig | None = None) -> ChatClient:
    """A client for ``config.provider``; loads the saved config when none is given."""
    if config is None:
        config = load_config()
    if config.provider == PROVIDER_ANTHROPIC:
        return ClaudeClient(config)
    if config.provider == PROVIDER_OPENAI:
        return LlmClient(config)
    raise ValueError("設定「provider」必須是 anthropic 或 openai")
