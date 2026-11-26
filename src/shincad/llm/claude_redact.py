"""Keeping API keys out of error messages, results and log records."""

from __future__ import annotations

import logging
import re
import threading
import urllib.parse
from typing import Any

_MASK = "***"
_ANTHROPIC_KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")
# Loggers of the SDK and its HTTP stack; any later-created child is picked up at request time.
_LOGGER_ROOTS = ("anthropic", "httpx2", "httpcore2")
_KNOWN_LOGGERS = (
    "anthropic",
    "anthropic._base_client",
    "anthropic._response",
    "anthropic._tracing",
    "anthropic._legacy_response",
    "anthropic.lib.middleware",
    "httpx2",
    "httpcore2.connection",
    "httpcore2.http11",
    "httpcore2.http2",
    "httpcore2.proxy",
    "httpcore2.socks",
)

_lock = threading.Lock()
_secrets: set[str] = set()


def _forms(value: str) -> set[str]:
    forms = {value, repr(value)[1:-1], urllib.parse.quote(value), urllib.parse.quote(value, safe="")}
    return {form for form in forms if form}


def scrub_text(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Mask the given secrets, every registered secret and anything shaped like an Anthropic key."""
    with _lock:
        values = set(secrets) | _secrets
    forms: set[str] = set()
    for value in values:
        forms |= _forms(value)
    # Longest first: one spelling can contain a shorter one.
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, _MASK)
    return _ANTHROPIC_KEY_RE.sub(_MASK, text)


class Secret:
    """A key wrapped so that reprs, tracebacks with locals and logs never show it."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def scrub(self, text: str) -> str:
        return scrub_text(text, (self._value,))

    def scrub_data(self, value: Any) -> Any:
        """Copy of a JSON-like value with the secret masked in every string."""
        if isinstance(value, str):
            return value.replace(self._value, _MASK)
        if isinstance(value, list):
            return [self.scrub_data(item) for item in value]
        if isinstance(value, dict):
            return {self.scrub_data(k): self.scrub_data(v) for k, v in value.items()}
        return value

    def __repr__(self) -> str:
        return "Secret('***')"


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a broken record must not leak through unformatted
            message = str(record.msg)
        cleaned = scrub_text(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = ()
        if record.exc_info:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
            # The live exception objects hold requests with headers; keep only the cleaned text.
            record.exc_info = None
        if record.exc_text:
            record.exc_text = scrub_text(record.exc_text)
        if record.stack_info:
            record.stack_info = scrub_text(record.stack_info)
        return True


_filter = _RedactingFilter()


def protect(secret: Secret) -> None:
    """Register a key and make sure the SDK's loggers mask it."""
    with _lock:
        _secrets.add(secret.reveal())
    names = set(_KNOWN_LOGGERS)
    for name in list(logging.Logger.manager.loggerDict):
        if name.split(".", 1)[0] in _LOGGER_ROOTS:
            names.add(name)
    for name in names:
        # addFilter ignores a filter that is already attached.
        logging.getLogger(name).addFilter(_filter)
