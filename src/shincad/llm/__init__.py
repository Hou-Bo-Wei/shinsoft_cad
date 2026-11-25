"""High-level LLM access: config, OpenAI-compatible client, message helpers, stream events.

GUI and other layers should import from here (``from shincad.llm import ...``);
never import Qt or VTK types into this subpackage.
"""

from .client import LlmClient
from .config import LlmConfig, default_config_path, load_config, save_config
from .errors import (
    LlmAuthError,
    LlmCancelled,
    LlmConnectionError,
    LlmError,
    LlmRateLimitError,
    LlmRequestError,
    LlmResponseError,
    LlmServerError,
    LlmTimeoutError,
    LlmTlsError,
)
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
    "LlmClient",
    "LlmConfig",
    "default_config_path",
    "load_config",
    "save_config",
    "LlmError",
    "LlmConnectionError",
    "LlmTimeoutError",
    "LlmAuthError",
    "LlmRateLimitError",
    "LlmServerError",
    "LlmRequestError",
    "LlmResponseError",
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
]
