"""The Anthropic SDK client used for one request, and translation of its failures.

This module imports the SDK, so it is only imported when a request is about to be
made. The network layer under the SDK is replaced by non-blocking sockets that
poll a cancel event: on Windows a blocked ``connect``/``recv`` cannot be woken
from another thread.
"""

from __future__ import annotations

import errno
import ipaddress
import math
import select
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Iterator

import anthropic
import httpcore2
import httpx2

from .claude_redact import Secret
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

_TICK_SECONDS = 0.05
# Longest single wait before an SDK retry, whatever the server asks for.
_MAX_RETRY_WAIT = 60.0
_CONNECT_PENDING = {0, errno.EINPROGRESS, errno.EWOULDBLOCK, getattr(errno, "WSAEWOULDBLOCK", 10035)}
_MAX_DETAIL = 300


class _Abort(BaseException):
    """Not an Exception, so neither the SDK nor httpx wraps it or retries."""


class RequestCancelled(_Abort):
    """The caller's cancel event was set."""


class CertificateRejected(_Abort):
    """The server certificate failed verification."""


class DestinationBlocked(_Abort):
    """A request was about to go somewhere, or with credentials, it must not."""


def _check(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise RequestCancelled


def _deadline(timeout: float | None) -> float | None:
    return None if timeout is None else time.monotonic() + timeout


def _tick(deadline: float | None) -> float:
    if deadline is None:
        return _TICK_SECONDS
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("timed out")
    return min(_TICK_SECONDS, remaining)


def _wait_ready(sock: socket.socket, deadline: float | None, *, write: bool = False) -> None:
    select.select([] if write else [sock], [sock] if write else [], [], _tick(deadline))


def _wait_connected(sock: socket.socket, timeout: float) -> bool:
    # Windows reports a failed connect in the exceptional set.
    _, writable, failed = select.select([], [sock], [sock], timeout)
    return bool(writable or failed)


def _handshake_step(sock: ssl.SSLSocket) -> None:
    sock.do_handshake()


class _Stream(httpcore2.NetworkStream):
    def __init__(self, sock: socket.socket, cancel: threading.Event | None) -> None:
        self._sock = sock
        self._cancel = cancel

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        deadline = _deadline(timeout)
        try:
            while True:
                _check(self._cancel)
                try:
                    return self._sock.recv(max_bytes)
                except (BlockingIOError, ssl.SSLWantReadError):
                    _wait_ready(self._sock, deadline)
                except ssl.SSLWantWriteError:
                    _wait_ready(self._sock, deadline, write=True)
        except TimeoutError as exc:
            raise httpcore2.ReadTimeout("read timed out") from exc
        except (OSError, ValueError) as exc:
            raise httpcore2.ReadError(str(exc)) from exc

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        deadline = _deadline(timeout)
        view = memoryview(buffer)
        try:
            while view:
                _check(self._cancel)
                try:
                    view = view[self._sock.send(view) :]
                except (BlockingIOError, ssl.SSLWantWriteError):
                    _wait_ready(self._sock, deadline, write=True)
                except ssl.SSLWantReadError:
                    _wait_ready(self._sock, deadline)
        except TimeoutError as exc:
            raise httpcore2.WriteTimeout("write timed out") from exc
        except (OSError, ValueError) as exc:
            raise httpcore2.WriteError(str(exc)) from exc

    def close(self) -> None:
        self._sock.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore2.NetworkStream:
        sock: socket.socket = self._sock
        upgraded = False
        try:
            deadline = _deadline(timeout)
            sock = ssl_context.wrap_socket(
                sock, server_hostname=server_hostname, do_handshake_on_connect=False
            )
            sock.setblocking(False)
            while True:
                _check(self._cancel)
                try:
                    _handshake_step(sock)
                    break
                except ssl.SSLWantReadError:
                    _wait_ready(sock, deadline)
                except ssl.SSLWantWriteError:
                    _wait_ready(sock, deadline, write=True)
            upgraded = True
        except ssl.SSLCertVerificationError as exc:
            raise CertificateRejected(str(exc)) from None
        except TimeoutError as exc:
            raise httpcore2.ConnectTimeout("TLS handshake timed out") from exc
        except (OSError, ValueError) as exc:
            raise httpcore2.ConnectError(str(exc)) from exc
        finally:
            if not upgraded:
                sock.close()
        return _Stream(sock, self._cancel)

    def get_extra_info(self, info: str) -> Any:
        if info == "ssl_object" and isinstance(self._sock, ssl.SSLSocket):
            return self._sock._sslobj  # noqa: SLF001 - what httpcore's own stream returns
        if info == "client_addr":
            return self._sock.getsockname()
        if info == "server_addr":
            return self._sock.getpeername()
        if info == "socket":
            return self._sock
        if info == "is_readable":
            if self._sock.fileno() < 0:
                return True
            return bool(select.select([self._sock], [], [], 0)[0])
        return None


class _Backend(httpcore2.NetworkBackend):
    def __init__(self, cancel: threading.Event | None) -> None:
        self._cancel = cancel

    def _resolve(self, host: str, port: int, deadline: float | None) -> list[Any]:
        """getaddrinfo that stops waiting on cancel; names are looked up in a helper thread."""
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            return socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        done = threading.Event()
        found: list[Any] = []
        errors: list[OSError | UnicodeError] = []

        def lookup() -> None:
            try:
                found.extend(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM))
            except (OSError, UnicodeError) as exc:
                errors.append(exc)
            finally:
                done.set()

        threading.Thread(target=lookup, daemon=True, name="shincad-llm-dns").start()
        while not done.wait(_tick(deadline)):
            _check(self._cancel)
        if errors:
            raise OSError(f"name lookup failed: {errors[0]}")
        return found

    def _open_socket(
        self, info: Any, timeout: float | None, local_address: str | None, options: Any
    ) -> socket.socket:
        family, socktype, proto, _name, address = info
        sock = socket.socket(family, socktype, proto)
        connected = False
        try:
            sock.setblocking(False)
            if local_address is not None:
                sock.bind((local_address, 0))
            code = sock.connect_ex(address)
            if code not in _CONNECT_PENDING:
                raise OSError(code, "connect failed")
            deadline = _deadline(timeout)
            while True:
                _check(self._cancel)
                if _wait_connected(sock, _tick(deadline)):
                    break
            code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if code:
                raise OSError(code, "connect failed")
            for option in options or ():
                sock.setsockopt(*option)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connected = True
        finally:
            if not connected:
                sock.close()
        return sock

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore2.NetworkStream:
        _check(self._cancel)
        failure: Exception = httpcore2.ConnectError("no address to connect to")
        try:
            addresses = self._resolve(host, port, _deadline(timeout))
        except TimeoutError as exc:
            raise httpcore2.ConnectTimeout("name lookup timed out") from exc
        except (OSError, UnicodeError) as exc:
            raise httpcore2.ConnectError(str(exc)) from exc
        for info in addresses:
            try:
                sock = self._open_socket(info, timeout, local_address, socket_options)
            except TimeoutError:
                failure = httpcore2.ConnectTimeout("connect timed out")
            except OSError as exc:
                failure = httpcore2.ConnectError(str(exc))
            else:
                return _Stream(sock, self._cancel)
        raise failure

    def sleep(self, seconds: float) -> None:
        if self._cancel is None:
            time.sleep(seconds)
        elif self._cancel.wait(seconds):
            raise RequestCancelled


class GuardedTransport(httpx2.BaseTransport):
    """Last check before bytes leave: one origin, and only the app's own credential."""

    def __init__(self, inner: httpx2.BaseTransport, base_url: str, secret: Secret) -> None:
        base = httpx2.URL(base_url)
        self._inner = inner
        self._origin = (base.scheme, base.host, base.port)
        self._secret = secret

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        allowed = (
            (url.scheme, url.host, url.port) == self._origin
            and request.headers.get_list("authorization") == [f"Bearer {self._secret.reveal()}"]
            and "x-api-key" not in request.headers
        )
        if not allowed:
            raise DestinationBlocked
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


def proxy_for(base_url: str) -> str | None:
    """The system proxy for an HTTPS target (it only tunnels, so it never sees the key)."""
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    if urllib.request.proxy_bypass(parsed.hostname):
        return None
    proxy = urllib.request.getproxies().get("https")
    if not proxy:
        return None
    if "://" not in proxy:
        proxy = f"http://{proxy}"
    if not proxy.lower().startswith("http://"):
        raise LlmConnectionError("系統代理設定不支援：HTTPS 代理伺服器的網址必須是 http:// 開頭")
    return proxy


class _AppAnthropic(anthropic.Anthropic):
    def __init__(self, *, cancel: threading.Event | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        # The SDK layers ANTHROPIC_CUSTOM_HEADERS above its auth headers; drop them all.
        self._custom_headers = {}
        self._app_cancel = cancel

    def _sleep_for_retry(
        self, *, retries_taken: int, max_retries: int, options: Any, response: Any
    ) -> None:
        headers = response.headers if response is not None else None
        delay = self._calculate_retry_timeout(max_retries - retries_taken, options, headers)
        delay = min(max(delay, 0.0), _MAX_RETRY_WAIT)
        if self._app_cancel is None:
            time.sleep(delay)
        elif self._app_cancel.wait(delay):
            raise RequestCancelled


def open_client(
    *,
    secret: Secret,
    base_url: str,
    cancel: threading.Event | None,
    timeout_connect: float,
    timeout_read: float,
    max_retries: int,
) -> anthropic.Anthropic:
    """A client for a single request; closing it closes its sockets."""
    timeout = httpx2.Timeout(
        connect=timeout_connect, read=timeout_read, write=timeout_read, pool=timeout_connect
    )
    # TLS verification stays on whatever the gateway's verify_tls says.
    transport = httpx2.HTTPTransport(proxy=proxy_for(base_url))
    pool = transport._pool  # noqa: SLF001 - httpx offers no public hook for the network layer
    if not hasattr(pool, "_network_backend"):
        raise RuntimeError("unsupported httpx2/httpcore2 version")
    pool._network_backend = _Backend(cancel)  # noqa: SLF001
    http_client = httpx2.Client(
        transport=GuardedTransport(transport, base_url, secret),
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    )
    return _AppAnthropic(
        cancel=cancel,
        api_key=secret.reveal(),
        base_url=base_url,
        timeout=timeout,
        max_retries=max_retries,
        open_telemetry=False,
        http_client=http_client,
    )


def sse_events(response: Any) -> Iterator[tuple[str | None, str]]:
    """(event name, data) pairs of a streaming SDK response."""
    if "text/event-stream" not in response.headers.get("content-type", "").lower():
        raise LlmResponseError("Claude API 的回應不是事件串流")
    for event in anthropic.Stream.raw_events(response.http_response):
        yield event.event, event.data


def _retry_after(headers: Any) -> float | None:
    try:
        seconds = float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _status_error(exc: anthropic.APIStatusError, secret: Secret, model: str) -> LlmError:
    status = exc.status_code
    body = exc.body
    detail = body if isinstance(body, str) else ""
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            detail = error["message"]
    # Scrub before truncating so that no partial key survives.
    detail = secret.scrub(detail).strip()[:_MAX_DETAIL]
    suffix = f"伺服器訊息：{detail}" if detail else ""

    def make(cls: type[LlmError], message: str, **extra: Any) -> LlmError:
        return cls(message + suffix, status=status, **extra)

    if 300 <= status < 400:
        return make(LlmRequestError, f"Claude API 要求重新導向（HTTP {status}），為保護金鑰不自動跟隨。")
    if status == 401:
        return make(
            LlmAuthError,
            "Claude API 金鑰無效或已過期（HTTP 401）。請到「AI 助手設定」更新 API 金鑰。",
        )
    if status == 403:
        return make(
            LlmAuthError,
            "Claude API 拒絕存取（HTTP 403）：此金鑰沒有權限。請到「AI 助手設定」確認或更新 API 金鑰。",
        )
    if status == 402:
        return make(LlmRequestError, "Anthropic 帳戶的付款或額度有問題（HTTP 402）。")
    if status == 404:
        shown = secret.scrub(model)
        return make(
            LlmRequestError,
            f"找不到模型或資源（HTTP 404，模型：{shown}）。請在「AI 助手設定」確認模型名稱。",
        )
    if status == 408:
        return make(LlmTimeoutError, "Claude API 回報請求逾時（HTTP 408）。")
    if status == 409:
        return make(LlmServerError, "Claude API 暫時無法處理（HTTP 409），請稍後再試。")
    if status == 413:
        return make(LlmRequestError, "請求內容太大（HTTP 413），請縮短對話或附件。")
    if status == 429:
        return make(
            LlmRateLimitError,
            "超過 Claude API 的使用速率限制（HTTP 429），請稍後再試。",
            retry_after=_retry_after(exc.response.headers),
        )
    if status == 529:
        return make(LlmServerError, "Claude 伺服器目前過載（HTTP 529），請稍後再試。")
    if status >= 500:
        return make(LlmServerError, f"Claude 伺服器錯誤（HTTP {status}），請稍後再試。")
    return make(LlmRequestError, f"Claude API 拒絕了請求（HTTP {status}）。")


def translate(exc: BaseException, secret: Secret, model: str) -> LlmError | None:
    """A fresh or detached LlmError for ``exc``; None if it must propagate unchanged.

    The result never references the SDK exception, whose request holds the key.
    """
    if isinstance(exc, RequestCancelled):
        return LlmCancelled("請求已被使用者取消")
    if isinstance(exc, CertificateRejected):
        return LlmTlsError(f"TLS 憑證驗證失敗，沒有送出任何資料：{secret.scrub(str(exc))[:_MAX_DETAIL]}")
    if isinstance(exc, DestinationBlocked):
        return LlmRequestError("已阻擋一個要把 Claude 金鑰送往非預期目的地的請求")
    if isinstance(exc, LlmError):
        exc.__cause__ = None
        exc.__context__ = None
        return exc.with_traceback(None)
    if not isinstance(exc, Exception):
        return None
    if isinstance(exc, anthropic.APIStatusError):
        return _status_error(exc, secret, model)
    if isinstance(exc, (anthropic.APITimeoutError, httpx2.TimeoutException)):
        return LlmTimeoutError("等候 Claude API 回應逾時")
    if isinstance(exc, (anthropic.APIConnectionError, httpx2.TransportError)):
        reason = exc.__cause__ if isinstance(exc, anthropic.APIConnectionError) else exc
        detail = secret.scrub(str(reason or exc))[:_MAX_DETAIL]
        return LlmConnectionError(f"無法連上 Claude API 或連線中斷：{detail}")
    detail = secret.scrub(str(exc))[:_MAX_DETAIL]
    return LlmResponseError(f"呼叫 Claude API 時發生未預期的錯誤（{type(exc).__name__}）：{detail}")
