"""LLM configuration: endpoint, model, credentials, retry/timeout settings."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_DEFAULT_BASE_URL = "http://127.0.0.1:4000/v1"
_DEFAULT_MODEL = "dev-code"
_DEFAULT_API_KEY_ENV = "LITELLM_API_KEY"
_DEFAULT_TIMEOUT_CONNECT = 10.0
_DEFAULT_TIMEOUT_READ = 120.0
_DEFAULT_MAX_RETRIES = 2
_DEFAULT_RETRY_BACKOFF = 1.0
_MAX_TIMEOUT_SECONDS = 3600.0
_MAX_RETRY_BACKOFF = 3600.0
_MAX_TEMPERATURE = 2.0
_MAX_RETRIES = 10
_SECRET_HEADER_NAMES = {
    "authorization",
    "proxy-authorization",
    "x-api-key",
    "api-key",
    "x-litellm-api-key",
    "x-auth-token",
    "cookie",
}
_CLIENT_MANAGED_HEADER_NAMES = {"host", "content-length", "transfer-encoding", "connection"}


def _num(
    value: Any,
    name: str,
    typ: type,
    *,
    lo: float,
    hi: float,
    exclusive_lo: bool = False,
    whole: bool = False,
) -> float | int:
    """Validate a numeric config value against [lo, hi] and convert to `typ`."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"設定「{name}」必須是數字")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"設定「{name}」必須是有限的數字") from exc
    if not math.isfinite(number):
        raise ValueError(f"設定「{name}」必須是有限的數字")
    if exclusive_lo:
        if float(value) <= lo:
            raise ValueError(f"設定「{name}」必須大於 {lo:g}")
    elif float(value) < lo:
        raise ValueError(f"設定「{name}」不可小於 {lo:g}")
    if float(value) > hi:
        raise ValueError(f"設定「{name}」不可大於 {hi:g}")
    if whole and float(value) != int(value):
        raise ValueError(f"設定「{name}」必須是整數")
    return typ(value)


def _validate_base_url(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("設定「base_url」必須是非空字串")
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("網址必須使用 http 或 https")
        if not parsed.hostname:
            raise ValueError("網址缺少主機名稱")
        parsed.port  # noqa: B018 - accessing .port raises ValueError on bad ports
        if parsed.query or parsed.fragment:
            raise ValueError("網址不可包含查詢字串或片段")
    except ValueError as exc:
        raise ValueError(f"設定「base_url」網址無效：{exc}") from exc
    return value


def _validate_extra_headers(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise ValueError("設定「extra_headers」必須是字串對字串的物件")
    for name in value:
        lowered = name.strip().lower()
        if lowered in _SECRET_HEADER_NAMES:
            raise ValueError(
                f"設定「extra_headers」不可包含機密標頭「{name}」：金鑰應放在環境變數中"
            )
        if lowered in _CLIENT_MANAGED_HEADER_NAMES:
            raise ValueError(f"設定「extra_headers」不可包含由程式管理的標頭「{name}」")
    return dict(value)


def _mask_url_userinfo(url: Any) -> str:
    """Replace the userinfo portion of a URL with user:***@ so logs stay key-free."""
    if not isinstance(url, str):
        return str(url)
    head, sep, rest = url.partition("://")
    if not sep:
        return url
    user, at, host = rest.rpartition("@")
    if not at or not user:
        return url
    name, colon, _pw = user.partition(":")
    shown = f"{name}:***" if colon else "***"
    return f"{head}://{shown}@{host}"


@dataclass
class LlmConfig:
    """Settings for connecting to an OpenAI-compatible chat-completions server."""

    base_url: str = _DEFAULT_BASE_URL
    model: str = _DEFAULT_MODEL
    api_key: str | None = None
    api_key_env: str = _DEFAULT_API_KEY_ENV
    timeout_connect: float = _DEFAULT_TIMEOUT_CONNECT
    timeout_read: float = _DEFAULT_TIMEOUT_READ
    max_retries: int = _DEFAULT_MAX_RETRIES
    retry_backoff: float = _DEFAULT_RETRY_BACKOFF
    temperature: float | None = None
    max_tokens: int | None = None
    verify_tls: bool = True
    extra_headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.api_key is not None and not isinstance(self.api_key, str):
            raise ValueError("設定「api_key」必須是字串")
        if not isinstance(self.model, str) or not self.model:
            raise ValueError("設定「model」必須是非空字串")
        if not isinstance(self.verify_tls, bool):
            raise ValueError("設定「verify_tls」必須是布林值")
        self.base_url = _validate_base_url(self.base_url)
        self.timeout_connect = _num(
            self.timeout_connect,
            "timeout_connect",
            float,
            lo=0.0,
            hi=_MAX_TIMEOUT_SECONDS,
            exclusive_lo=True,
        )
        self.timeout_read = _num(
            self.timeout_read,
            "timeout_read",
            float,
            lo=0.0,
            hi=_MAX_TIMEOUT_SECONDS,
            exclusive_lo=True,
        )
        self.max_retries = int(
            _num(self.max_retries, "max_retries", int, lo=0, hi=_MAX_RETRIES, whole=True)
        )
        self.retry_backoff = _num(
            self.retry_backoff,
            "retry_backoff",
            float,
            lo=0.0,
            hi=_MAX_RETRY_BACKOFF,
            exclusive_lo=True,
        )
        if self.temperature is not None:
            self.temperature = _num(
                self.temperature, "temperature", float, lo=0.0, hi=_MAX_TEMPERATURE
            )
        if self.max_tokens is not None:
            self.max_tokens = int(
                _num(self.max_tokens, "max_tokens", int, lo=0, hi=math.inf, exclusive_lo=True, whole=True)
            )
        self.extra_headers = _validate_extra_headers(self.extra_headers)

    def resolve_api_key(self) -> str | None:
        """Explicit api_key wins, else read the environment variable; may return None."""
        if self.api_key:
            return self.api_key
        if self.api_key_env:
            value = os.environ.get(self.api_key_env)
            if value:
                return value
        return None

    @property
    def chat_completions_url(self) -> str:
        base = self.base_url.rstrip("/")
        return f"{base}/chat/completions"

    @property
    def models_url(self) -> str:
        return self.base_url.rstrip("/") + "/models"

    def __repr__(self) -> str:
        shown = "'***'" if self.api_key else "None"
        body = f"base_url={_mask_url_userinfo(self.base_url)!r}, model={self.model!r}, api_key={shown}"
        return f"LlmConfig({body})"

    __str__ = __repr__

    def to_dict(self, include_key: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "base_url": self.base_url,
            "model": self.model,
            "api_key_env": self.api_key_env,
            "timeout_connect": self.timeout_connect,
            "timeout_read": self.timeout_read,
            "max_retries": self.max_retries,
            "retry_backoff": self.retry_backoff,
            "verify_tls": self.verify_tls,
            "extra_headers": dict(self.extra_headers),
        }
        if self.temperature is not None:
            data["temperature"] = self.temperature
        if self.max_tokens is not None:
            data["max_tokens"] = self.max_tokens
        if include_key and self.api_key is not None:
            data["api_key"] = self.api_key
        return data

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> LlmConfig:
        if not isinstance(d, dict):
            raise ValueError("設定內容必須是 JSON 物件")
        known = {
            "base_url",
            "model",
            "api_key",
            "api_key_env",
            "timeout_connect",
            "timeout_read",
            "max_retries",
            "retry_backoff",
            "temperature",
            "max_tokens",
            "verify_tls",
            "extra_headers",
        }
        unknown = sorted(set(d) - known)
        if unknown:
            raise ValueError(f"設定包含未知鍵：{', '.join(unknown)}")
        model = d.get("model", _DEFAULT_MODEL)
        if not isinstance(model, str) or not model:
            raise ValueError("設定「model」必須是非空字串")
        api_key = d.get("api_key")
        if api_key is not None and not isinstance(api_key, str):
            raise ValueError("設定「api_key」必須是字串")
        api_key_env = d.get("api_key_env", _DEFAULT_API_KEY_ENV)
        if not isinstance(api_key_env, str):
            raise ValueError("設定「api_key_env」必須是字串")
        verify_tls = d.get("verify_tls", True)
        if not isinstance(verify_tls, bool):
            raise ValueError("設定「verify_tls」必須是布林值")
        return cls(
            base_url=d.get("base_url", _DEFAULT_BASE_URL),
            model=model,
            api_key=api_key,
            api_key_env=api_key_env,
            timeout_connect=d.get("timeout_connect", _DEFAULT_TIMEOUT_CONNECT),
            timeout_read=d.get("timeout_read", _DEFAULT_TIMEOUT_READ),
            max_retries=d.get("max_retries", _DEFAULT_MAX_RETRIES),
            retry_backoff=d.get("retry_backoff", _DEFAULT_RETRY_BACKOFF),
            temperature=d.get("temperature"),
            max_tokens=d.get("max_tokens"),
            verify_tls=verify_tls,
            extra_headers=d.get("extra_headers", {}),
        )


def default_config_path() -> Path:
    """Per-user config file location; SHINCAD_CONFIG_DIR overrides the folder."""
    override = os.environ.get("SHINCAD_CONFIG_DIR")
    if override:
        return Path(override) / "llm.json"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "ShinCAD" / "llm.json"
    return Path.home() / ".config" / "shincad" / "llm.json"


def _read_file(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise
    except UnicodeDecodeError as exc:
        raise ValueError(f"設定檔 {path} 不是有效的 UTF-8：{exc}") from exc
    except OSError as exc:
        raise ValueError(f"無法讀取設定檔 {path}：{exc}") from exc
    try:
        data = json.loads(text)
    except RecursionError as exc:
        raise ValueError(f"設定檔 {path} 的 JSON 巢狀結構過深，無法解析") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"設定檔 {path} 不是合法的 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"設定檔 {path} 的內容必須是 JSON 物件")
    return data


def load_config(path: str | Path | None = None) -> LlmConfig:
    """Load LlmConfig from a JSON file; missing file -> defaults, env vars override."""
    file_path = Path(path) if path is not None else default_config_path()
    try:
        data = _read_file(file_path)
    except FileNotFoundError:
        data = {}
    except ValueError:
        raise
    try:
        config = LlmConfig.from_dict(data)
    except ValueError as exc:
        raise ValueError(f"設定檔 {file_path} 內容錯誤：{exc}") from exc
    env_base = os.environ.get("SHINCAD_LLM_BASE_URL")
    if env_base:
        try:
            config.base_url = _validate_base_url(env_base)
        except ValueError as exc:
            raise ValueError(f"環境變數 SHINCAD_LLM_BASE_URL 無效：{exc}") from exc
    env_model = os.environ.get("SHINCAD_LLM_MODEL")
    if env_model:
        config.model = env_model
    return config


def save_config(config: LlmConfig, path: str | Path | None = None, *, include_key: bool = False) -> None:
    """Atomically write config; api_key is NOT saved unless include_key=True."""
    file_path = Path(path) if path is not None else default_config_path()
    data = config.to_dict(include_key=include_key)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=file_path.name + ".", suffix=".tmp", dir=str(file_path.parent))
    tmp_path = Path(tmp_name)
    fh = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, file_path)
    except BaseException:
        if fh is None or not fh.closed:
            try:
                os.close(fd)
            except OSError:
                pass
        tmp_path.unlink(missing_ok=True)
        raise
