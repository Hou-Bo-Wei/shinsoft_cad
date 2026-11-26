"""OpenAI-compatible chat-completions client (stdlib HTTP, cancellable, retrying).

Response bodies are read from the raw socket with short tick timeouts and our
own HTTP framing parser, so a cancel event interrupts promptly even while the
server stalls (on Windows a blocked recv cannot be woken by closing the socket
from another thread).
"""

from __future__ import annotations

import codecs
import http.client
import json
import math
import re
import socket
import ssl
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterator

try:
    import shincad
except ImportError:  # pragma: no cover - package always importable in tests
    shincad = None

from .config import ANTHROPIC_KEY_PREFIX, LlmConfig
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
    CLAUDE_BLOCKS_KEY,
    ChatResult,
    ReasoningDelta,
    StreamDone,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolCallDelta,
    Usage,
)

_MAX_ERROR_MESSAGE = 300
_MAX_STREAM_ERROR_LINE = 100
# SSE end-of-stream marker; built from parts on purpose (some serving proxies strip this literal from model output).
_SSE_DONE = "[" + "DONE" + "]"
_RETRY_CAP = 30.0
_MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_MAX_SSE_LINE_BYTES = 4 * 1024 * 1024
_UTF8_BOM = b"\xef\xbb\xbf"
_TICK_SECONDS = 0.05
_RECV_SIZE = 65536
_MAX_HEAD_BYTES = 65536
_ALLOWED_OVERRIDES = {"model", "temperature", "max_tokens", "timeout_read"}
_CLAUDE_ONLY_KEYS = frozenset({CLAUDE_BLOCKS_KEY, "is_error"})
_STATUS_RE = re.compile(r"^HTTP/\d(?:\.\d)?\s+(\d{3})(?:\s+.*$)?")


def _tool_payload(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not tools:
        return None
    return tools


def _key_forms(key: str) -> list[str]:
    """Spellings the key may take in text: raw, stripped, escaped repr, percent-encoded."""
    forms = [key, key.strip()]
    repr_quoted = repr(key)
    if len(repr_quoted) > 2:
        forms.append(repr_quoted[1:-1])
    forms.append(urllib.parse.quote(key))
    quoted_strict = urllib.parse.quote(key, safe="")
    if quoted_strict != urllib.parse.quote(key):
        forms.append(quoted_strict)
    unique: list[str] = []
    for form in forms:
        if form and form not in unique:
            unique.append(form)
    return unique


def _hide_key(text: str, key: str | None) -> str:
    if not key:
        return text
    # Replace longer spellings first: a long variant can contain a shorter one.
    for form in sorted(_key_forms(key), key=len, reverse=True):
        text = text.replace(form, "***")
    return text


def _make_error(
    cls: type[LlmError],
    message: str,
    *,
    key: str | None = None,
    exc: BaseException | None = None,
    **kwargs: Any,
) -> LlmError:
    """Build an LlmError with the API key scrubbed; cause only when key-free."""
    error = cls(_hide_key(message, key), **kwargs)
    if exc is not None and not key:
        error.__cause__ = exc
    return error


def _safe_close(conn: http.client.HTTPConnection) -> None:
    try:
        conn.close()
    except Exception:  # noqa: BLE001 - closing a half-ready connection
        pass


def _tcp_open_socket(
    host: str,
    port: int,
    timeout: float,
    source_address: tuple[str, int] | None = None,
    on_created: Callable[[socket.socket | None], None] | None = None,
) -> socket.socket:
    """Mirror stdlib socket.create_connection, but publish each candidate socket
    to on_created *before* the blocking connect.

    connect() is the longest uninterruptible blocking call in the TCP phase
    (DNS may add time too); publishing the socket first lets another thread
    close() it when the user cancels, which unblocks a connect stuck in the
    kernel, then our foreground loop raises LlmCancelled promptly.
    """
    host = host.strip("[]")  # IPv6 literals
    addrinfo = socket.getaddrinfo(
        host, port, 0, socket.SOCK_STREAM, socket.IPPROTO_TCP
    )
    if not addrinfo:
        raise OSError("getaddrinfo returns an empty list")
    last_exc: OSError | None = None
    sock: socket.socket | None = None
    try:
        for res in addrinfo:
            af, socktype, proto, _canonname, sa = res
            candidate: socket.socket | None = None
            try:
                sock = candidate = socket.socket(af, socktype, proto)
                if on_created is not None:
                    try:
                        on_created(candidate)
                    except BaseException:  # noqa: BLE001 - introspection hooks only
                        pass
                if timeout is not None and timeout > 0:
                    candidate.settimeout(timeout)
                if source_address is not None:
                    candidate.bind(source_address)
                candidate.connect(sa)
                return candidate
            except OSError as exc:
                last_exc = exc
                if candidate is not None:
                    try:
                        candidate.close()
                    except OSError:
                        pass
                    if on_created is not None:
                        on_created(None)
                sock = None
        if last_exc is not None:
            raise last_exc
        raise OSError("getaddrinfo returns an empty list")
    except BaseException:
        # never leak a half-open socket; on_created already got None if it failed
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        raise


def _read_body(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _extract_error_message(body_text: str) -> str | None:
    if not body_text.strip():
        return None
    try:
        data = json.loads(body_text)
    except (ValueError, RecursionError):
        return None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            return err["message"]
        if isinstance(err, str):
            return err
        if isinstance(data.get("message"), str):
            return data["message"]
    return None


class _RetrySignal(Exception):
    """Internal marker for a retriable failure; the caller converts it to the real error on the last attempt."""

    def __init__(self, inner: Exception, retry_after: float | None = None) -> None:
        super().__init__(str(inner))
        self.inner = inner
        self.retry_after = retry_after


class _BodyError(Exception):
    """Body framing failure (truncated content-length or invalid chunked framing)."""


class _PendingSocketState:
    """Tracks whether the connect-phase helper still owes a socket flush.

    A second connect() (e.g. after a redirect-then-reconnect) must not let a
    stale published socket linger: state resets at the start of each attempt.
    """

    def __init__(self) -> None:
        self.pending = False

    def reset(self) -> None:
        self.pending = False


def _http_tcp_connect(
    conn: http.client.HTTPConnection,
    state: _PendingSocketState,
) -> None:
    """Open the TCP socket for `conn`, publishing it before the blocking connect.

    Shared by the cancellable plain/TLS connection classes; the worker thread
    running conn.connect() blocks here, while cancel handling outside closes
    the published socket to break the kernel wait.
    """
    state.reset()
    sock = _tcp_open_socket(
        conn.host,
        conn.port,
        conn.timeout,
        source_address=getattr(conn, "source_address", None),
        on_created=lambda s: _publish_pending_sock(conn, state, s),
    )
    conn.sock = sock
    state.pending = False


def _publish_pending_sock(
    conn: http.client.HTTPConnection, state: _PendingSocketState, sock: socket.socket | None
) -> None:
    """Assign the in-progress socket to conn.sock so closes from other threads reach it.

    Runs on the connect worker thread. If a later failure discards the socket,
    on_created(None) clears the stale reference (the socket object itself is
    closed by _tcp_open_socket before that callback).
    """
    try:
        conn.sock = sock
        state.pending = sock is not None
    except Exception:  # noqa: BLE001 - hook must never break the connect loop
        pass


class _CancellableHTTPConnection(http.client.HTTPConnection):
    """Plain HTTP connection whose TCP open is externally closable mid-flight."""

    _pending_state: _PendingSocketState

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pending_state = _PendingSocketState()

    def connect(self) -> None:
        _http_tcp_connect(self, self._pending_state)


class _CancellableHTTPSConnection(http.client.HTTPSConnection):
    """TLS connection whose TCP open *and* handshake are externally closable.

    stdlib wrap_socket blocks inside the SSL handshake with the fd already
    detached into the new SSLSocket, so no outside handle reaches it; instead
    we wrap in non-blocking mode (wrap returns immediately) and drive
    do_handshake() in ticks, closing the socket between ticks when the user
    cancels. The final socket stored on conn.sock is the SSLSocket, so post-
    connect code sees a normal TLS socket.
    """

    _pending_state: _PendingSocketState

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pending_state = _PendingSocketState()

    def connect(self) -> None:
        state = self._pending_state
        _http_tcp_connect(self, state)
        assert self.sock is not None
        tcp = self.sock
        wrapped = False
        try:
            tcp.setblocking(False)
            server_hostname = getattr(self, "server_hostname", None) or self.host
            tls = self._context.wrap_socket(
                tcp,
                server_hostname=server_hostname,
                do_handshake_on_connect=False,
            )
            wrapped = True
            self.sock = tls
            # the tcp object is now just a wrapper whose fd lives in tls;
            # keep publishing the live one so cancel can always close it
            _publish_pending_sock(self, state, tls)
            deadline = time.monotonic() + self.timeout if self.timeout else None
            while True:
                try:
                    tls.do_handshake()
                    break
                except ssl.SSLWantReadError:
                    pass
                except ssl.SSLWantWriteError:
                    pass
                except ssl.SSLError as exc:
                    if getattr(exc, "args", [None])[0] not in (
                        ssl.SSL_ERROR_WANT_READ,
                        ssl.SSL_ERROR_WANT_WRITE,
                    ):
                        raise
                if deadline is not None and time.monotonic() >= deadline:
                    raise socket.timeout()
                time.sleep(_TICK_SECONDS)
        except BaseException:
            state.pending = False
            if not wrapped:
                _safe_close(self)
            raise


def _net_failure_reason(exc: BaseException) -> str:
    """Short reason for a network failure without echoing the low-level message."""
    if isinstance(exc, _BodyError):
        return "回應內容傳輸不完整"
    return type(exc).__name__


class _HttpSession:
    """An owned, connected, request-already-sent connection; raw-socket reads only."""

    def __init__(self, conn: http.client.HTTPConnection) -> None:
        self._conn = conn
        self.sock = conn.sock
        self.closed = False

    def recv(self, size: int) -> bytes:
        assert self.sock is not None
        return self.sock.recv(size)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        _safe_close(self._conn)


class _IdleWatch:
    """Raises LlmCancelled/LlmTimeoutError when a ticked read loop exceeds its bounds."""

    def __init__(
        self,
        *,
        cancel: threading.Event | None,
        timeout_read: float,
        timeout_message: str,
        cancel_message: str,
    ) -> None:
        self._cancel = cancel
        self._timeout_read = timeout_read
        self._timeout_message = timeout_message
        self._cancel_message = cancel_message
        self.last_activity = time.monotonic()

    def stamp(self) -> None:
        self.last_activity = time.monotonic()

    def check(self) -> None:
        if self._cancel is not None and self._cancel.is_set():
            raise LlmCancelled(self._cancel_message)
        if time.monotonic() - self.last_activity > self._timeout_read:
            raise LlmTimeoutError(self._timeout_message)

    def recv(self, session: _HttpSession, size: int = _RECV_SIZE) -> bytes:
        """Receive with tick timeouts looping internally; real bounds enforced by check()."""
        # re-arm once around the actual server wait: the time the consumer
        # spends processing between pulls is not server idle, only the wait
        # for the next byte is
        self.stamp()
        while True:
            self.check()
            try:
                return session.recv(size)
            except socket.timeout:
                continue  # tick expiry is not idle; check() decides when it is
            except OSError:
                self.check()  # cancel/timeout wins over a simultaneous socket error
                raise


def _line_from(session: _HttpSession, pending: bytes, watch: _IdleWatch) -> tuple[bytes, bytes]:
    """Read one \\n-terminated line; returns (line without EOL, remaining buffer)."""
    while True:
        idx = pending.find(b"\n")
        if idx >= 0:
            line, rest = pending[:idx], pending[idx + 1 :]
            return line.rstrip(b"\r"), rest
        data = watch.recv(session)
        if data == b"":
            raise _BodyError("chunked 連線在讀到大小前被關閉")
        pending += data


def _exact_from(
    session: _HttpSession, pending: bytes, want: int, watch: _IdleWatch, reason: str
) -> tuple[bytes, bytes]:
    """Read exactly `want` bytes; raises _BodyError on EOF."""
    parts: list[bytes] = []
    while want > 0:
        if pending:
            take = min(want, len(pending))
            parts.append(pending[:take])
            pending = pending[take:]
            want -= take
            continue
        data = watch.recv(session)
        if data == b"":
            raise _BodyError(f"{reason}（還缺 {want} 位元組）")
        pending = data
    return b"".join(parts), pending


def _chunked_chunks(session: _HttpSession, pending: bytes, watch: _IdleWatch) -> Iterator[bytes]:
    while True:
        line, pending = _line_from(session, pending, watch)
        try:
            size = int(line.split(b";")[0].strip(), 16)
        except ValueError as exc:
            raise _BodyError("chunked 大小行無效") from exc
        if size > _MAX_RESPONSE_BYTES:
            raise _oversight_error(size)
        if size == 0:
            while True:
                trailer, pending = _line_from(session, pending, watch)
                if trailer == b"":
                    return
        data, pending = _exact_from(session, pending, size + 2, watch, "chunked 內容被截斷")
        if not data.endswith(b"\r\n"):
            raise _BodyError("chunked 資料缺少結尾換行")
        yield data[:-2]


def _oversight_error(declared: int) -> LlmResponseError:
    return LlmResponseError(
        f"回應內容過大（宣告 {declared} 位元組，超過 {_MAX_RESPONSE_BYTES} 位元組上限）"
    )


def _length_chunks(session: _HttpSession, pending: bytes, length: int, watch: _IdleWatch) -> Iterator[bytes]:
    if length <= 0:
        return
    if length > _MAX_RESPONSE_BYTES:
        raise _oversight_error(length)
    data, _ = _exact_from(session, pending, length, watch, "回應內容被截斷")
    yield data


def _eof_chunks(session: _HttpSession, pending: bytes, watch: _IdleWatch) -> Iterator[bytes]:
    while True:
        if pending:
            data, pending = pending, b""
        else:
            data = watch.recv(session)
            if data == b"":
                return
        yield data


def _body_chunks(
    session: _HttpSession, headers: dict[str, str], pending: bytes, *, watch: _IdleWatch
) -> Iterator[bytes]:
    transfer = (headers.get("transfer-encoding") or "").lower()
    if "chunked" in [part.strip() for part in transfer.split(",")]:
        yield from _chunked_chunks(session, pending, watch)
        return
    raw_length = headers.get("content-length")
    if raw_length is not None:
        try:
            length = int(raw_length)
            if length < 0:
                raise ValueError
        except ValueError as exc:
            raise _BodyError("Content-Length 無效") from exc
        if length > _MAX_RESPONSE_BYTES:
            raise _oversight_error(length)
        yield from _length_chunks(session, pending, length, watch)
        return
    yield from _eof_chunks(session, pending, watch)


def _read_response_head(session: _HttpSession, *, watch: _IdleWatch) -> tuple[int, dict[str, str], bytes]:
    buf = b""
    while True:
        if b"\r\n\r\n" in buf:
            break
        if len(buf) > _MAX_HEAD_BYTES:
            raise LlmResponseError("回應標頭過大")
        try:
            data = watch.recv(session)
        except OSError as exc:
            raise _RetrySignal(
                _make_error(LlmConnectionError, f"連線在回應前中斷：{type(exc).__name__}", exc=exc)
            ) from exc
        if data == b"":
            raise _RetrySignal(_make_error(LlmConnectionError, "連線在回應前中斷：伺服器關閉連線"))
        buf += data
    head, leftover = buf.split(b"\r\n\r\n", 1)
    if len(head) > _MAX_HEAD_BYTES:
        raise LlmResponseError("回應標頭過大")
    head_text = head.decode("latin-1")
    status_match = _STATUS_RE.match(head_text)
    if status_match is None:
        raise LlmResponseError("回應狀態行無效")
    status = int(status_match.group(1))
    headers: dict[str, str] = {}
    last_name: str | None = None
    for line in head_text.split("\r\n")[1:]:
        if not line:
            continue
        if line[0] in " \t" and last_name is not None:
            headers[last_name] = headers[last_name] + " " + line.strip()
            continue
        name, sep, value = line.partition(":")
        if not sep:
            last_name = None
            continue
        lowered = name.strip().lower()
        headers[lowered] = value.strip()
        last_name = lowered
    return status, headers, leftover


def _sanitize_retry_after(seconds: float | None) -> float | None:
    """Clamp a parsed Retry-After delay: negative -> 0, nan/inf/huge -> capped."""
    if seconds is None:
        return None
    if math.isnan(seconds) or math.isinf(seconds):
        return None
    if seconds > _RETRY_CAP:
        return _RETRY_CAP
    if seconds < 0:
        return 0.0
    return seconds


def parse_retry_after(headers: Any) -> float | None:
    """Read a Retry-After value (delay-seconds or HTTP-date) from headers."""
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return None
    value = getter("Retry-After")
    if value is None:
        value = getter("retry-after")
    if not value:
        return None
    text = str(value).strip()
    try:
        return _sanitize_retry_after(float(text))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    seconds = (when - datetime.now(timezone.utc)).total_seconds()
    if seconds < 0:
        seconds = 0.0
    return _sanitize_retry_after(seconds)


def _read_all_bounded(iterable: Iterator[bytes]) -> bytes:
    """Join body chunks while enforcing the non-streaming response size cap."""
    parts: list[bytes] = []
    total = 0
    for chunk in iterable:
        if chunk:
            total += len(chunk)
            if total > _MAX_RESPONSE_BYTES:
                raise LlmResponseError(
                    f"回應內容過大（超過 {_MAX_RESPONSE_BYTES} 位元組上限）"
                )
            parts.append(chunk)
    return b"".join(parts)


def _redirect_failure(
    status: int, headers: dict[str, str], *, key: str | None
) -> LlmRequestError:
    """A 3xx reply we do not follow: report it, with the Location header scrubbed."""
    location = headers.get("location")
    detail = f"，Location：{_hide_key(location, key)}" if location else ""
    return _make_error(
        LlmRequestError,
        f"伺服器要求重新導向（HTTP {status}），不自動跟隨{detail}",
        key=key,
        status=status,
    )


def _status_failure(
    status: int, headers: dict[str, str], body_text: str, *, key: str | None
) -> Exception | _RetrySignal:
    """Build the failure for a >=400 status; _RetrySignal when retryable."""
    server_message = _extract_error_message(body_text)
    if server_message is not None:
        detail = f"：{_hide_key(server_message, key)[:_MAX_ERROR_MESSAGE]}"
    elif body_text.strip():
        detail = f"（內容前 {_MAX_ERROR_MESSAGE} 字：{_hide_key(body_text, key)[:_MAX_ERROR_MESSAGE]}）"
    else:
        detail = ""
    if status == 429:
        inner = _make_error(
            LlmRateLimitError,
            f"伺服器限流（HTTP 429）{detail}",
            key=key,
            status=429,
            retry_after=parse_retry_after(headers),
        )
        return _RetrySignal(inner, retry_after=inner.retry_after)
    if status >= 500:
        inner = _make_error(
            LlmServerError, f"伺服器錯誤（HTTP {status}）{detail}", key=key, status=status
        )
        return _RetrySignal(inner, retry_after=parse_retry_after(headers))
    if status in (401, 403):
        return _make_error(LlmAuthError, f"授權失敗（HTTP {status}）{detail}", key=key, status=status)
    return _make_error(LlmRequestError, f"請求被拒絕（HTTP {status}）{detail}", key=key, status=status)


class _SseParser:
    """Incremental SSE parser: bytes in, "data:" payload lines out."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._lines: list[str] = []
        self._buf = bytearray()
        self._started = False

    def feed(self, chunk: bytes) -> list[str]:
        payloads: list[str] = []
        scan_from = len(self._buf)  # earlier bytes are known to contain no newline
        self._buf.extend(chunk)
        if not self._started and len(self._buf) >= len(_UTF8_BOM):
            self._started = True
            if self._buf.startswith(_UTF8_BOM):
                del self._buf[: len(_UTF8_BOM)]
                scan_from = 0
        pos = 0
        while True:
            idx = self._buf.find(b"\n", max(pos, scan_from))
            if idx < 0:
                break
            line_bytes = bytes(self._buf[pos:idx])
            pos = idx + 1
            if line_bytes.endswith(b"\r"):
                line_bytes = line_bytes[:-1]
            payload = self._feed_line_bytes(line_bytes)
            if payload is not None:
                payloads.append(payload)
        if pos:
            del self._buf[:pos]
        if len(self._buf) > _MAX_SSE_LINE_BYTES:
            raise LlmResponseError(f"串流中單一事件行過長（超過 {_MAX_SSE_LINE_BYTES} 位元組上限）")
        return payloads

    def flush(self) -> list[str]:
        if not self._buf:
            return []
        line_bytes, self._buf = bytes(self._buf), bytearray()
        payload = self._feed_line_bytes(line_bytes, final=True)
        return [payload] if payload is not None else []

    def _feed_line_bytes(self, line_bytes: bytes, *, final: bool = False) -> str | None:
        line = self._decoder.decode(line_bytes, final=final)
        return self._feed_line_text(line)

    def _feed_line_text(self, line: str) -> str | None:
        if not line or line.startswith(":"):
            return None
        if line.startswith("data"):
            rest = line[4:]
            if rest.startswith(":"):
                rest = rest[1:]
            elif rest.startswith(" "):
                rest = rest[1:]
            else:
                return None
            return rest
        return None


class _StreamAccumulator:
    """Accumulates stream deltas into a ChatResult, merging tool calls by index."""

    def __init__(self) -> None:
        self.content_parts: list[str] = []
        self.reasoning_parts: list[str] = []
        self.calls: dict[int, dict[str, str]] = {}
        self._order: list[int] = []
        self.finish_reason: str | None = None
        self.usage: Usage | None = None
        self.model: str | None = None
        self.events_seen = 0

    def received_chars(self) -> int:
        """Characters received so far across content, reasoning and tool-call arguments."""
        return (
            sum(len(part) for part in self.content_parts)
            + sum(len(part) for part in self.reasoning_parts)
            + sum(len(call["args"]) for call in self.calls.values())
        )

    def add_delta(self, delta: dict[str, Any]) -> list[StreamEvent]:
        events: list[StreamEvent] = []
        content = delta.get("content")
        if isinstance(content, str) and content:
            self.content_parts.append(content)
            events.append(TextDelta(content))
        reasoning = delta.get("reasoning_content")
        if reasoning is None:
            reasoning = delta.get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            self.reasoning_parts.append(reasoning)
            events.append(ReasoningDelta(reasoning))
        raw_calls = delta.get("tool_calls")
        if isinstance(raw_calls, list):
            for raw in raw_calls:
                if not isinstance(raw, dict):
                    continue
                fn = raw.get("function")
                name = ""
                args_fragment = ""
                call_id = ""
                if isinstance(fn, dict):
                    fn_name = fn.get("name")
                    if isinstance(fn_name, str):
                        name = fn_name
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        args_fragment = args
                    elif isinstance(args, dict):
                        args_fragment = json.dumps(args, ensure_ascii=False)
                raw_id = raw.get("id")
                if isinstance(raw_id, str):
                    call_id = raw_id
                index = raw.get("index")
                if not isinstance(index, int) or isinstance(index, bool):
                    # Some servers omit "index": a fragment with an id starts a new call,
                    # one without an id continues the most recent call.
                    if call_id or not self._order:
                        index = max(self.calls, default=-1) + 1
                    else:
                        index = self._order[-1]
                if index not in self.calls:
                    self.calls[index] = {"id": call_id or f"call_{len(self._order)}", "name": name, "args": ""}
                    self._order.append(index)
                else:
                    entry = self.calls[index]
                    if call_id and not entry["id"]:
                        entry["id"] = call_id
                    if name and not entry["name"]:
                        entry["name"] = name
                if args_fragment:
                    self.calls[index]["args"] += args_fragment
                events.append(
                    ToolCallDelta(
                        index=index,
                        id=self.calls[index]["id"],
                        name=self.calls[index]["name"],
                        arguments_fragment=args_fragment,
                    )
                )
        return events

    def finish(self) -> ChatResult:
        tool_calls: list[ToolCall] = []
        for n, i in enumerate(sorted(self.calls)):
            if not self.calls[i]["name"]:
                raise LlmResponseError("串流的 tool call 缺少 name")
            tool_calls.append(
                ToolCall(
                    id=self.calls[i]["id"] or f"call_{n}",
                    name=self.calls[i]["name"],
                    arguments_json=self.calls[i]["args"] or "{}",
                )
            )
        tool_calls = _unique_call_ids(tool_calls)
        if self.finish_reason == "tool_calls" and not tool_calls:
            raise LlmResponseError("伺服器回報要呼叫工具（tool_calls），但串流中沒有任何完整的 tool call")
        return ChatResult(
            content="".join(self.content_parts),
            reasoning="".join(self.reasoning_parts),
            tool_calls=tool_calls,
            finish_reason=self.finish_reason,
            usage=self.usage,
            raw_model=self.model,
        )


def _is_non_sse_content(headers: dict[str, str]) -> bool:
    """True when the reply declares a Content-Type other than an event stream."""
    content_type = headers.get("content-type", "").lower()
    return bool(content_type) and "text/event-stream" not in content_type


def _unique_call_ids(calls: list[ToolCall]) -> list[ToolCall]:
    """Make tool-call ids unique: the 2nd and later duplicates get a "-2", "-3"... suffix."""
    seen: dict[str, int] = {}
    used = {call.id for call in calls}
    result: list[ToolCall] = []
    for call in calls:
        count = seen.get(call.id, 0) + 1
        seen[call.id] = count
        if count == 1:
            result.append(call)
            continue
        suffix = count
        new_id = f"{call.id}-{suffix}"
        while new_id in used:
            suffix += 1
            new_id = f"{call.id}-{suffix}"
        used.add(new_id)
        result.append(ToolCall(id=new_id, name=call.name, arguments_json=call.arguments_json))
    return result


def _stream_error_of(event: Any, *, key: str | None) -> LlmError | None:
    """Convert an in-stream ``{"error": ...}`` event into the matching exception."""
    if not isinstance(event, dict) or event.get("error") is None:
        return None
    if isinstance(event.get("choices"), list) and event["choices"]:
        return None
    err = event["error"]
    message: str | None = None
    code: Any = None
    if isinstance(err, dict):
        if isinstance(err.get("message"), str):
            message = err["message"]
        code = err.get("code")
    elif isinstance(err, str):
        message = err
    text = _hide_key((message or "伺服器回報錯誤（未附訊息）"), key)[:_MAX_ERROR_MESSAGE]
    status: int | None = None
    if isinstance(code, int) and not isinstance(code, bool):
        status = code
    elif isinstance(code, str) and code.isascii() and code.isdigit() and len(code) <= 4:
        status = int(code)
    full = f"伺服器在串流中回報錯誤：{text}"
    if status in (401, 403):
        return _make_error(LlmAuthError, full, key=key, status=status)
    if status == 429:
        return _make_error(LlmRateLimitError, full, key=key, status=429)
    if status is not None and 400 <= status < 500:
        return _make_error(LlmRequestError, full, key=key, status=status)
    return _make_error(LlmServerError, full, key=key, status=status)


def _ingest_sse_event(event: Any, accumulator: _StreamAccumulator) -> list[StreamEvent]:
    if not isinstance(event, dict):
        return []
    accumulator.events_seen += 1
    events: list[StreamEvent] = []
    if accumulator.model is None and isinstance(event.get("model"), str):
        accumulator.model = event["model"]
    choices = event.get("choices")
    if isinstance(choices, list) and choices:
        choice = choices[0]
        if isinstance(choice, dict):
            delta = choice.get("delta")
            if isinstance(delta, dict):
                events = accumulator.add_delta(delta)
            fr = choice.get("finish_reason")
            if isinstance(fr, str):
                accumulator.finish_reason = fr
    usage = event.get("usage")
    if isinstance(usage, dict):
        u = Usage.from_dict(usage)
        if u.prompt_tokens or u.completion_tokens or u.total_tokens:
            accumulator.usage = u
    return events


def _events_from_lines(
    accumulator: _StreamAccumulator, lines: list[str], *, key: str | None
) -> tuple[list[StreamEvent], bool, Exception | None]:
    """Consume SSE payload lines; returns (events, done_seen, failure_to_raise)."""
    events: list[StreamEvent] = []
    for line in lines:
        if line.strip() == _SSE_DONE:
            return events, True, None
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError) as exc:
            return (
                events,
                False,
                _make_error(
                    LlmResponseError,
                    f"串流事件不是合法的 JSON（行前 {_MAX_STREAM_ERROR_LINE} 字："
                    f"{_hide_key(line, key)[:_MAX_STREAM_ERROR_LINE]}）",
                    key=key,
                    exc=exc,
                ),
            )
        stream_error = _stream_error_of(event, key=key)
        if stream_error is not None:
            return events, False, stream_error
        for ev in _ingest_sse_event(event, accumulator):
            events.append(ev)
    return events, False, None


def _parse_chat_response(data: Any) -> ChatResult:
    if not isinstance(data, dict) or not isinstance(data.get("choices"), list) or not data["choices"]:
        raise LlmResponseError("回應缺少 choices 或 choices 為空", status=None)
    choice = data["choices"][0]
    if not isinstance(choice, dict):
        raise LlmResponseError("回應的 choice 格式錯誤")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise LlmResponseError("回應缺少 message")
    finish_reason = choice.get("finish_reason")
    content = message.get("content")
    if content is None:
        content = ""
    if not isinstance(content, str):
        raise LlmResponseError("回應的 content 必須是字串或 null")
    reasoning = message.get("reasoning_content")
    if reasoning is None:
        reasoning = message.get("reasoning")
    if reasoning is None:
        reasoning = ""
    if not isinstance(reasoning, str):
        raise LlmResponseError("回應的 reasoning_content 必須是字串或 null")
    tool_calls: list[ToolCall] = []
    raw_calls = message.get("tool_calls")
    if raw_calls is not None:
        if not isinstance(raw_calls, list):
            raise LlmResponseError("回應的 tool_calls 必須是陣列")
        for n, raw in enumerate(raw_calls):
            if not isinstance(raw, dict) or not isinstance(raw.get("function"), dict):
                raise LlmResponseError("回應的 tool_calls 項目格式錯誤")
            fn = raw["function"]
            name = fn.get("name")
            if not isinstance(name, str) or not name:
                raise LlmResponseError("回應的 tool_calls 項目缺少 name")
            call_id = raw.get("id")
            if not isinstance(call_id, str) or not call_id:
                call_id = f"call_{n}"
            arguments = fn.get("arguments")
            if arguments is None:
                arguments_json = "{}"
            elif isinstance(arguments, str):
                arguments_json = arguments or "{}"
            elif isinstance(arguments, dict):
                arguments_json = json.dumps(arguments, ensure_ascii=False)
            else:
                raise LlmResponseError("回應的 function.arguments 格式錯誤")
            tool_calls.append(ToolCall(id=call_id, name=name, arguments_json=arguments_json))
    usage = Usage.from_dict(data.get("usage"))
    raw_model = data.get("model") if isinstance(data.get("model"), str) else None
    return ChatResult(
        content=content,
        reasoning=reasoning if isinstance(reasoning, str) else "",
        tool_calls=_unique_call_ids(tool_calls),
        finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        usage=usage if (usage.prompt_tokens or usage.completion_tokens or usage.total_tokens) else None,
        raw_model=raw_model,
    )


class LlmClient:
    """Client for an OpenAI-compatible /chat/completions endpoint (thread-safe-ish)."""

    def __init__(self, config: LlmConfig) -> None:
        self.config = config

    # ------------------------------------------------------------- helpers
    def _check_cancel(self, cancel: threading.Event | None, where: str) -> None:
        if cancel is not None and cancel.is_set():
            raise LlmCancelled(f"{where}前被使用者取消")

    def _api_key(self) -> str | None:
        """The gateway key; also keeps Anthropic keys and gateway traffic apart."""
        host = urllib.parse.urlsplit(self.config.base_url).hostname or ""
        try:
            # Resolve look-alike spellings (e.g. full-width letters) the way the lookup would.
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            pass
        host = host.rstrip(".")
        if host == "anthropic.com" or host.endswith(".anthropic.com"):
            raise LlmRequestError(
                "OpenAI 相容模式不可連到 Anthropic 主機；要使用 Claude 請把 provider 設為 anthropic"
            )
        key = (self.config.resolve_gateway_key() or "").strip()
        if key.startswith(ANTHROPIC_KEY_PREFIX):
            key = ""  # keep it out of the traceback's locals
            raise LlmAuthError(
                "拒絕把 Anthropic API 金鑰傳給閘道伺服器；要使用 Claude 請把 provider 設為 anthropic"
            )
        return key or None

    @staticmethod
    def _merge_header(headers: dict[str, str], name: str, value: str) -> None:
        """Case-insensitive replace: delete any duplicate, then set the winning casing."""
        lowered = name.lower()
        for existing in [n for n in headers if n.lower() == lowered]:
            del headers[existing]
        headers[name] = value

    def _headers(self, *, stream: bool, key: str | None) -> dict[str, str]:
        headers: dict[str, str] = {}
        merge = self._merge_header
        merge(headers, "Content-Type", "application/json")
        merge(headers, "Accept", "text/event-stream" if stream else "application/json")
        if key:
            merge(headers, "Authorization", f"Bearer {key}")
        for name, value in self.config.extra_headers.items():
            merge(headers, name, value)
        if not any(name.lower() == "user-agent" for name in headers):
            merge(headers, "User-Agent", f"ShinCAD/{getattr(shincad, '__version__', '0.1.0')}")
        return headers

    def _check_timeout(self, value: Any, name: str) -> float:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or float(value) <= 0
        ):
            raise LlmRequestError(f"「{name}」設定無效：必須是正的有限數字")
        return float(value)

    def _validate_overrides(self, overrides: dict[str, Any]) -> None:
        unknown = sorted(set(overrides) - _ALLOWED_OVERRIDES)
        if unknown:
            raise TypeError(f"不支援的參數：{', '.join(unknown)}")

    def _effective_timeout_read(self, overrides: dict[str, Any]) -> float:
        value = overrides.get("timeout_read")
        if value is None:
            value = self.config.timeout_read
        return self._check_timeout(value, "timeout_read")

    def _retry_delay(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            if math.isnan(retry_after) or math.isinf(retry_after):
                return min(self.config.retry_backoff * (2**attempt), _RETRY_CAP)
            return min(retry_after, _RETRY_CAP)
        return min(self.config.retry_backoff * (2**attempt), _RETRY_CAP)

    def _sleep_backoff(self, cancel: threading.Event | None, attempt: int, retry_after: float | None) -> None:
        delay = self._retry_delay(attempt, retry_after)
        if delay <= 0:
            return
        if cancel is None:
            time.sleep(delay)
        elif cancel.wait(delay):
            raise LlmCancelled("等待重試時被使用者取消")

    def _connect_cancellable(
        self,
        conn: http.client.HTTPConnection,
        *,
        cancel: threading.Event | None,
        timeout_connect: float,
    ) -> None:
        """Run conn.connect() in a helper thread so cancel can break the wait.

        The connect phase blocks on TCP/TLS with no cancel hook; a helper
        thread owns the blocking call while the caller polls cancel and
        closes the socket from outside to unblock it (our connection
        subclasses publish `conn.sock` before every blocking step, so the
        close always reaches the kernel fd).
        """
        done = threading.Event()
        failures: list[BaseException] = []

        def attempt() -> None:
            try:
                conn.connect()
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller thread
                failures.append(exc)
            finally:
                done.set()

        worker = threading.Thread(target=attempt, daemon=True, name="shincad-llm-connect")
        worker.start()
        start = time.monotonic()
        while not done.wait(timeout=_TICK_SECONDS):
            if cancel is not None and cancel.is_set():
                _safe_close(conn)  # unblocks a connect/upgrade wedged in the kernel
                raise LlmCancelled("請求送出前被使用者取消")
            if time.monotonic() - start > timeout_connect + 5.0:
                break  # defensive: let the normal timeout path report it
        if not done.is_set():
            _safe_close(conn)
            done.wait(timeout=1.0)
        if not done.is_set():
            raise LlmConnectionError("無法連上伺服器：連線輔助執行緒未結束")
        if failures:
            raise failures[0]
        if cancel is not None and cancel.is_set():
            _safe_close(conn)
            raise LlmCancelled("請求送出前被使用者取消")

    def _new_connection(
        self, *, host: str, port: int, timeout: float, context: ssl.SSLContext | None
    ) -> http.client.HTTPConnection:
        if context is not None:
            return _CancellableHTTPSConnection(host, port, timeout=timeout, context=context)
        return _CancellableHTTPConnection(host, port, timeout=timeout)

    def _open(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        payload: bytes | None,
        *,
        cancel: threading.Event | None,
        key: str | None,
    ) -> _HttpSession:
        self._check_cancel(cancel, "連線")
        timeout_connect = self._check_timeout(self.config.timeout_connect, "timeout_connect")
        host = ""
        port = 80
        target = "/"
        is_https = False
        try:
            parsed = urllib.parse.urlsplit(url)
            is_https = parsed.scheme == "https"
            if parsed.scheme not in ("http", "https"):
                raise ValueError("網址必須使用 http 或 https")
            host = parsed.hostname or ""
            port = parsed.port or (443 if is_https else 80)
            target = parsed.path or "/chat/completions"
            if parsed.query:
                target += "?" + parsed.query
        except ValueError as exc:
            raise _make_error(LlmRequestError, f"網址無效：{type(exc).__name__}", exc=exc) from exc
        if not host:
            raise LlmRequestError("網址缺少主機名稱")
        for label in host.split("."):
            if len(label) > 63:
                raise LlmRequestError("主機名稱標籤超過 63 字元")
        context: ssl.SSLContext | None = None
        if is_https:
            context = ssl.create_default_context()
            if not self.config.verify_tls:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
        conn = self._new_connection(host=host, port=port, timeout=timeout_connect, context=context)
        try:
            self._connect_cancellable(
                conn, cancel=cancel, timeout_connect=timeout_connect
            )
        except ssl.SSLCertVerificationError as exc:
            _safe_close(conn)
            raise _make_error(
                LlmTlsError,
                "TLS 憑證驗證失敗（可在設定中關閉 verify_tls 再試）",
                exc=exc,
            ) from exc
        except socket.timeout as exc:
            _safe_close(conn)
            raise LlmTimeoutError(f"連線逾時（{timeout_connect:g} 秒）") from exc
        except (ssl.SSLError, OSError, UnicodeError) as exc:
            _safe_close(conn)
            raise _RetrySignal(
                _make_error(LlmConnectionError, f"無法連上伺服器：{type(exc).__name__}", exc=exc)
            ) from exc
        if cancel is not None and cancel.is_set():
            _safe_close(conn)
            raise LlmCancelled("請求送出前被使用者取消")
        sock = conn.sock
        if sock is None:
            raise LlmConnectionError("無法連上伺服器：連線未建立")
        try:
            sock.settimeout(_TICK_SECONDS)
        except (ValueError, OverflowError) as exc:
            _safe_close(conn)
            raise LlmRequestError(f"逾時設定無效：{type(exc).__name__}") from exc
        header_failure: Exception | None = None
        send_failure: _RetrySignal | None = None
        try:
            conn.putrequest(method, target, skip_accept_encoding=True)
            for name, value in headers.items():
                conn.putheader(name, value)
            if payload is not None:
                conn.putheader("Content-Length", str(len(payload)))
            conn.endheaders()
            if payload:
                conn.send(payload)
        except (ValueError, UnicodeError, http.client.HTTPException) as exc:
            # putheader errors echo the offending header value; keep key away.
            header_failure = _make_error(
                LlmRequestError, f"請求標頭無效：{type(exc).__name__}", key=key, exc=exc
            )
        except OSError as exc:
            send_failure = _RetrySignal(
                _make_error(LlmConnectionError, f"無法連上伺服器：{type(exc).__name__}", exc=exc)
            )
        if header_failure is not None:
            _safe_close(conn)
            raise header_failure
        if send_failure is not None:
            _safe_close(conn)
            raise send_failure
        return _HttpSession(conn)

    def _drain_status_body(
        self,
        session: _HttpSession,
        headers: dict[str, str],
        leftover: bytes,
        watch: _IdleWatch,
        status: int,
        *,
        key: str | None,
        retriable_body: bool,
    ) -> Exception:
        """Read the >=400 response body; returns _RetrySignal (retryable) or LlmError (final)."""
        try:
            body_text = _read_body(b"".join(_body_chunks(session, headers, leftover, watch=watch)))
        except (_BodyError, OSError) as exc:
            if retriable_body:
                return _RetrySignal(
                    _make_error(
                        LlmConnectionError, f"連線在回應前中斷：{_net_failure_reason(exc)}", exc=exc
                    )
                )
            return _make_error(
                LlmConnectionError, f"讀取回應失敗：{_net_failure_reason(exc)}", exc=exc
            )
        return _status_failure(status, headers, body_text, key=key)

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
        """Non-streaming chat completion; returns the full ChatResult."""
        self._check_cancel(cancel, "發送請求")
        self._validate_overrides(overrides)
        timeout_read = self._effective_timeout_read(overrides)
        key = self._api_key()
        attempts = max(1, self.config.max_retries + 1)
        for attempt in range(attempts):
            result = self._chat_once(
                messages, tools, tool_choice, cancel=cancel, key=key, timeout_read=timeout_read,
                **{name: value for name, value in overrides.items() if name != "timeout_read"},
            )
            if not isinstance(result, _RetrySignal):
                return result
            if attempt == attempts - 1:
                raise result.inner
            self._sleep_backoff(cancel, attempt, result.retry_after)
        raise LlmConnectionError("無法完成請求")  # pragma: no cover - unreachable

    def _build_body(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: Any,
        stream: bool,
        overrides: dict[str, Any],
    ) -> dict[str, Any]:
        # Claude-only keys mean nothing to (and may be rejected by) the gateway.
        if isinstance(messages, list) and any(
            isinstance(m, dict) and not _CLAUDE_ONLY_KEYS.isdisjoint(m) for m in messages
        ):
            messages = [
                {k: v for k, v in m.items() if k not in _CLAUDE_ONLY_KEYS}
                if isinstance(m, dict)
                else m
                for m in messages
            ]
        body: dict[str, Any] = {
            "model": overrides.get("model", self.config.model),
            "messages": messages,
            "stream": stream,
        }
        if stream:
            body["stream_options"] = {"include_usage": True}
        payload_tools = _tool_payload(tools)
        if payload_tools:
            body["tools"] = payload_tools
            if tool_choice is not None:
                body["tool_choice"] = tool_choice
        temperature = overrides.get("temperature")
        if temperature is None and self.config.temperature is not None:
            temperature = self.config.temperature
        if temperature is not None:
            body["temperature"] = temperature
        max_tokens = overrides.get("max_tokens")
        if max_tokens is None and self.config.max_tokens is not None:
            max_tokens = self.config.max_tokens
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        return body

    def _encode_payload(self, body: dict[str, Any], *, key: str | None) -> bytes:
        failure: Exception | None = None
        try:
            return json.dumps(body, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
            failure = _make_error(
                LlmRequestError, f"請求內容無法轉成 JSON：{type(exc).__name__}", key=key, exc=exc
            )
        raise failure

    def _chat_once(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: Any,
        *,
        cancel: threading.Event | None,
        key: str | None,
        timeout_read: float,
        **overrides: Any,
    ) -> ChatResult | _RetrySignal:
        body = self._build_body(messages, tools, tool_choice, stream=False, overrides=overrides)
        payload = self._encode_payload(body, key=key)
        headers = self._headers(stream=False, key=key)
        try:
            session = self._open(
                "POST", self.config.chat_completions_url, headers, payload, cancel=cancel, key=key
            )
        except _RetrySignal as exc:
            return exc
        watch = _IdleWatch(
            cancel=cancel,
            timeout_read=timeout_read,
            timeout_message=f"讀取逾時（{timeout_read} 秒）",
            cancel_message="等待回應被使用者取消",
        )
        signal: _RetrySignal | None = None
        failure: Exception | None = None
        result: ChatResult | None = None
        try:
            # Close-EOF before any header is retriable, but it escapes as a raise.
            try:
                status, resp_headers, leftover = _read_response_head(session, watch=watch)
            except _RetrySignal as exc:
                signal = exc
                status = -1
            if status < 0:
                pass
            elif 300 <= status < 400:
                failure = _redirect_failure(status, resp_headers, key=key)
            elif status >= 400:
                drain_failure = self._drain_status_body(
                    session, resp_headers, leftover, watch, status, key=key, retriable_body=False
                )
                if isinstance(drain_failure, _RetrySignal):
                    signal = drain_failure
                else:
                    failure = drain_failure
            else:
                raw: bytes | None = None
                try:
                    raw = _read_all_bounded(_body_chunks(session, resp_headers, leftover, watch=watch))
                except (_BodyError, OSError) as exc:
                    failure = _make_error(
                        LlmConnectionError, f"讀取回應失敗：{_net_failure_reason(exc)}", exc=exc
                    )
                if failure is None and raw is not None:
                    text = _read_body(raw)
                    try:
                        data = json.loads(text) if text.strip() else None
                    except (ValueError, RecursionError) as exc:
                        failure = _make_error(
                            LlmResponseError,
                            f"回應不是合法的 JSON（前 {_MAX_STREAM_ERROR_LINE} 字："
                            f"{_hide_key(text, key)[:_MAX_STREAM_ERROR_LINE]}）",
                            key=key,
                            exc=exc,
                        )
                    if failure is None:
                        result = _parse_chat_response(data)
        finally:
            session.close()
        if signal is not None:
            return signal
        if failure is not None:
            raise failure
        if result is None:  # pragma: no cover - unreachable
            raise LlmResponseError("回應缺少 choices 或 choices 為空")
        return result

    # -------------------------------------------------------------- stream
    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        *,
        cancel: threading.Event | None = None,
        **overrides: Any,
    ) -> Iterator[StreamEvent]:
        """Streaming chat completion; yields TextDelta/ReasoningDelta/ToolCallDelta then StreamDone."""
        self._check_cancel(cancel, "發送請求")
        self._validate_overrides(overrides)
        timeout_read = self._effective_timeout_read(overrides)
        key = self._api_key()
        attempts = max(1, self.config.max_retries + 1)
        prepared: StreamEvent | None = None
        gen: Iterator[StreamEvent] | None = None
        final_error: Exception | None = None
        for attempt in range(attempts):
            gen = self._stream_attempt(
                messages, tools, tool_choice, cancel=cancel, key=key, timeout_read=timeout_read,
                **{name: value for name, value in overrides.items() if name != "timeout_read"},
            )
            try:
                prepared = next(gen, None)
            except _RetrySignal as exc:
                prepared = None
                if attempt == attempts - 1:
                    final_error = exc.inner
                    break
                self._sleep_backoff(cancel, attempt, exc.retry_after)
                continue
            if prepared is None:
                raise LlmResponseError("串流未產生任何事件")
            break
        if final_error is not None:
            raise final_error
        if gen is None or prepared is None:  # pragma: no cover - unreachable
            raise LlmConnectionError("串流結束但未取得任何資料")
        yield prepared
        yield from gen

    def _non_stream_reply(
        self,
        session: _HttpSession,
        resp_headers: dict[str, str],
        leftover: bytes,
        watch: _IdleWatch,
        *,
        key: str | None,
    ) -> Iterator[StreamEvent]:
        """A 2xx reply that is a plain JSON body rather than an event stream: deliver it as one result."""
        body_failure: Exception | None = None
        json_failure: Exception | None = None
        raw: bytes | None = None
        try:
            raw = _read_all_bounded(_body_chunks(session, resp_headers, leftover, watch=watch))
        except (_BodyError, OSError) as exc:
            body_failure = _make_error(
                LlmConnectionError,
                f"讀取回應內容時連線中斷：{_net_failure_reason(exc)}",
                key=key,
                exc=exc,
            )
        data: Any = None
        if body_failure is None and raw is not None:
            try:
                data = json.loads(_read_body(raw))
            except (ValueError, RecursionError):
                json_failure = _make_error(
                    LlmResponseError, "伺服器回應不是事件串流，也不是合法的 JSON", key=key
                )
        if body_failure is not None:
            raise body_failure
        if json_failure is not None:
            raise json_failure
        stream_error = _stream_error_of(data, key=key)
        if stream_error is not None:
            raise stream_error
        result = _parse_chat_response(data)
        if result.reasoning:
            yield ReasoningDelta(result.reasoning)
        if result.content:
            yield TextDelta(result.content)
        for index, call in enumerate(result.tool_calls):
            yield ToolCallDelta(index=index, id=call.id, name=call.name, arguments_fragment=call.arguments_json)
        yield StreamDone(result=result)

    def _stream_attempt(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: Any,
        *,
        cancel: threading.Event | None,
        key: str | None,
        timeout_read: float,
        **overrides: Any,
    ) -> Iterator[StreamEvent]:
        body = self._build_body(messages, tools, tool_choice, stream=True, overrides=overrides)
        payload = self._encode_payload(body, key=key)
        headers = self._headers(stream=True, key=key)
        session = self._open(
            "POST", self.config.chat_completions_url, headers, payload, cancel=cancel, key=key
        )
        watch = _IdleWatch(
            cancel=cancel,
            timeout_read=timeout_read,
            timeout_message=f"伺服器超過 {timeout_read:.1f} 秒未回傳資料",
            cancel_message="串流中被使用者取消",
        )
        accumulator = _StreamAccumulator()
        parser = _SseParser()
        got_data = False
        failure: Exception | None = None
        try:
            status, resp_headers, leftover = _read_response_head(session, watch=watch)
            if status >= 400:
                failure = self._drain_status_body(
                    session, resp_headers, leftover, watch, status, key=key, retriable_body=True
                )
            elif 300 <= status < 400:
                failure = _redirect_failure(status, resp_headers, key=key)
            elif not 200 <= status < 300 or status in (204, 205):
                raise LlmResponseError(f"伺服器回應不是事件串流（HTTP {status}）", status=status)
            elif _is_non_sse_content(resp_headers):
                yield from self._non_stream_reply(session, resp_headers, leftover, watch, key=key)
                return
            else:
                done = False
                try:
                    for chunk in _body_chunks(session, resp_headers, leftover, watch=watch):
                        got_data = True
                        watch.stamp()
                        try:
                            lines = parser.feed(chunk)
                        except UnicodeDecodeError as exc:
                            failure = _make_error(LlmResponseError, "串流事件不是有效的 UTF-8", key=key, exc=exc)
                            break
                        events, done, batch_error = _events_from_lines(accumulator, lines, key=key)
                        for event in events:
                            yield event
                        if batch_error is not None:
                            failure = batch_error
                            break
                        if done:
                            break
                except (_BodyError, OSError) as exc:
                    if got_data:
                        received = accumulator.received_chars()
                        failure = _make_error(
                            LlmConnectionError,
                            f"串流中斷（已收到 {received} 字）且不重試：{_net_failure_reason(exc)}",
                            key=key,
                            exc=exc,
                        )
                    else:
                        failure = _RetrySignal(
                            _make_error(
                                LlmConnectionError,
                                f"連線在回應前中斷：{_net_failure_reason(exc)}",
                                exc=exc,
                            )
                        )
                if failure is None:
                    try:
                        tail_lines = parser.flush()
                    except UnicodeDecodeError as exc:
                        failure = _make_error(LlmResponseError, "串流事件不是有效的 UTF-8", key=key, exc=exc)
                    else:
                        events, tail_done, batch_error = _events_from_lines(accumulator, tail_lines, key=key)
                        done = done or tail_done
                        for event in events:
                            yield event
                        if batch_error is not None:
                            failure = batch_error
                if failure is not None:
                    raise failure
                if cancel is not None and cancel.is_set():
                    raise LlmCancelled("串流中被使用者取消")
                if accumulator.events_seen == 0:
                    raise LlmResponseError("伺服器回應不是事件串流，或串流中沒有任何事件")
                if not done and accumulator.finish_reason is None:
                    raise _make_error(
                        LlmConnectionError,
                        f"串流中斷：伺服器沒有送出結束標記或 finish_reason"
                        f"（已收到 {accumulator.received_chars()} 字）且不重試",
                        key=key,
                    )
                result = accumulator.finish()
                if result.finish_reason is None:
                    result.finish_reason = "stop"
                yield StreamDone(result=result)
            if failure is not None:
                raise failure
        finally:
            session.close()

    # -------------------------------------------------------------- extras
    def list_models(self, *, cancel: threading.Event | None = None) -> list[str]:
        """GET {base_url}/models and return data[*].id (for the settings panel); no retry loop."""
        self._check_cancel(cancel, "發送請求")
        key = self._api_key()
        timeout_read = self._check_timeout(self.config.timeout_read, "timeout_read")
        headers = self._headers(stream=False, key=key)
        session: _HttpSession | None = None
        failure: Exception | None = None
        try:
            session = self._open("GET", self.config.models_url, headers, None, cancel=cancel, key=key)
        except _RetrySignal as exc:
            failure = exc.inner
        if session is None:
            if failure is None:  # pragma: no cover - unreachable
                raise LlmConnectionError("無法連上伺服器")
            raise failure
        watch = _IdleWatch(
            cancel=cancel,
            timeout_read=timeout_read,
            timeout_message=f"讀取逾時（{timeout_read} 秒）",
            cancel_message="等待回應被使用者取消",
        )
        raw: bytes | None = None
        try:
            try:
                status, resp_headers, leftover = _read_response_head(session, watch=watch)
            except _RetrySignal as signal:
                # list_models has no retry loop: surface the real error, never the signal
                raise signal.inner from signal.inner.__cause__
            if 300 <= status < 400:
                raise _redirect_failure(status, resp_headers, key=key)
            if status >= 400:
                drain_failure = self._drain_status_body(
                    session, resp_headers, leftover, watch, status, key=key, retriable_body=False
                )
                if isinstance(drain_failure, _RetrySignal):
                    drain_failure = drain_failure.inner
                raise drain_failure
            try:
                raw = _read_all_bounded(_body_chunks(session, resp_headers, leftover, watch=watch))
            except (_BodyError, OSError) as exc:
                failure = _make_error(
                    LlmConnectionError, f"讀取回應失敗：{_net_failure_reason(exc)}", exc=exc
                )
        finally:
            session.close()
        if failure is not None:
            raise failure
        assert raw is not None
        text = _read_body(raw)
        parse_failure: Exception | None = None
        try:
            data = json.loads(text)
        except (ValueError, RecursionError) as exc:
            parse_failure = _make_error(
                LlmResponseError,
                f"回應不是合法的 JSON（前 {_MAX_STREAM_ERROR_LINE} 字："
                f"{_hide_key(text, key)[:_MAX_STREAM_ERROR_LINE]}）",
                key=key,
                exc=exc,
            )
        if parse_failure is not None:
            raise parse_failure
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise LlmResponseError("模型清單回應缺少 data 陣列")
        models: list[str] = []
        for item in data["data"]:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                models.append(item["id"])
        return models

    def ping(self, *, cancel: threading.Event | None = None) -> float:
        """Minimal non-streaming round-trip; returns elapsed seconds."""
        start = time.perf_counter()
        self.chat([{"role": "user", "content": "ping"}], cancel=cancel, max_tokens=1)
        return time.perf_counter() - start
