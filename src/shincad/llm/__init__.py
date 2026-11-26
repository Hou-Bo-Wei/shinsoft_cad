"""High-level LLM access: config, Claude and gateway clients, key storage, message helpers.

GUI and other layers should import from here (``from shincad.llm import ...``);
never import Qt or VTK types into this subpackage. Importing it stays light:
the Anthropic SDK is loaded on the first Claude request.
"""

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
]
