"""High-level LLM access: config, Claude and gateway clients, key storage, message helpers.

GUI and other layers should import from here (``from shincad.llm import ...``);
never import Qt or VTK types into this subpackage. Importing it stays light:
the Anthropic SDK is loaded on the first Claude request, and the modeling
assistant (which needs ``shincad.core`` and so cadquery) on first attribute
access such as ``shincad.llm.ModelingAssistant``.
"""

from typing import Any as _Any

from . import keystore
from .claude_client import ClaudeClient
from .client import LlmClient
from .config import (
    ANTHROPIC_BASE_URL,
    DEFAULT_CLAUDE_MODEL,
    EFFORT_LEVELS,
    PROVIDER_ANTHROPIC,
    PROVIDER_OPENAI,
    PROVIDERS,
    LlmConfig,
    default_config_path,
    load_config,
    save_config,
)
from .errors import (
    LlmAuthError,
    LlmCancelled,
    LlmConnectionError,
    LlmError,
    LlmRateLimitError,
    LlmRefusalError,
    LlmRequestError,
    LlmResponseError,
    LlmServerError,
    LlmTimeoutError,
    LlmTlsError,
)
from .factory import ChatClient, create_client
from .keystore import InvalidKeyError, KeyInfo, KeyStoreError
from .types import (
    ChatResult,
    ReasoningDelta,
    StreamDone,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolCallDelta,
    Usage,
    assistant_message,
    system_message,
    tool_result_message,
    user_message,
)

__all__ = [
    "ChatClient",
    "ClaudeClient",
    "LlmClient",
    "create_client",
    "LlmConfig",
    "default_config_path",
    "load_config",
    "save_config",
    "ANTHROPIC_BASE_URL",
    "DEFAULT_CLAUDE_MODEL",
    "EFFORT_LEVELS",
    "PROVIDER_ANTHROPIC",
    "PROVIDER_OPENAI",
    "PROVIDERS",
    "keystore",
    "KeyInfo",
    "KeyStoreError",
    "InvalidKeyError",
    "LlmError",
    "LlmConnectionError",
    "LlmTimeoutError",
    "LlmAuthError",
    "LlmRateLimitError",
    "LlmServerError",
    "LlmRequestError",
    "LlmResponseError",
    "LlmRefusalError",
    "LlmTlsError",
    "LlmCancelled",
    "ToolCall",
    "ChatResult",
    "Usage",
    "TextDelta",
    "ReasoningDelta",
    "ToolCallDelta",
    "StreamDone",
    "StreamEvent",
    "user_message",
    "system_message",
    "assistant_message",
    "tool_result_message",
    # modeling assistant (loaded lazily)
    "ModelingAssistant",
    "AssistantEvent",
    "AssistantText",
    "AssistantReasoning",
    "ToolStarted",
    "ToolFinished",
    "AssistantError",
    "RequestFinished",
    "TokenUsage",
    "SYSTEM_PROMPT",
    "ToolSet",
    "build_toolset",
    "summarize_document",
]

_LAZY = {
    "ModelingAssistant": "assistant",
    "AssistantEvent": "assistant",
    "AssistantText": "assistant",
    "AssistantReasoning": "assistant",
    "ToolStarted": "assistant",
    "ToolFinished": "assistant",
    "AssistantError": "assistant",
    "RequestFinished": "assistant",
    "TokenUsage": "assistant",
    "SYSTEM_PROMPT": "assistant",
    "ToolSet": "assistant_tools",
    "build_toolset": "assistant_tools",
    "summarize_document": "assistant_tools",
}


def __getattr__(name: str) -> _Any:
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(f"{__name__}.{module_name}"), name)
    globals()[name] = value
    return value
