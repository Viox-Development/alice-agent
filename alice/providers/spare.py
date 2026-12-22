"""A connection opened before it is needed (issue #1600).

While the user still talks, the TCP and TLS handshakes to the model that will answer can be done already: the request then
starts with its own bytes. httpx has no call for this (a connection opens with the first request), so `Spare` sits where
httpcore opens its connections (its `NetworkBackend`), keeps one opened line per client and hands it over when the next
request asks for a new one. Nothing is sent on it before that: no request, no key, nothing the user said.

A spare line is used only while it is young and still open; anything unexpected (another httpx version, a proxy, a server
that is down) leaves the client as it is without one.
"""

from __future__ import annotations

import ipaddress
import socket
import ssl
import threading
import time
from typing import Any, Callable

import httpcore
import httpx

KEEP = 25.0  # s a line without a request is kept: servers drop silent ones, some after 30 s
RENEW = 10.0  # s: asked again after this long, a new line replaces it, so it lasts through a long sentence
CONNECT = 5.0  # s the early handshake may take


def _is_local(host: str) -> bool:
    """This computer: its connections open in no time, and a small local server may take only one at once."""
    if host.lower() in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _open(stream: Any) -> bool:
    """Is the line still up, with nothing on it? A read is the only sure way: after a TLS 1.3 handshake the socket is
    readable although the server has said nothing (its session tickets), and a closed one is readable too."""
    sock = stream.get_extra_info("socket")
    if not isinstance(sock, socket.socket):
        return False
    try:
        sock.settimeout(0)
        sock.recv(1)
    except (BlockingIOError, ssl.SSLWantReadError):
        return True
    except (OSError, ValueError):
        return False
    return False  # closed, or the server spoke first: not a line to start a request on


class _Ready(httpcore.NetworkStream):
    """What httpcore gets when it opens a connection: its TLS step is already done."""

    def __init__(self, stream: Any, context: ssl.SSLContext, host: str, again: Callable[[], Any]):
        self._stream, self._context, self._host, self._again = stream, context, host, again

    def start_tls(self, ssl_context: ssl.SSLContext, server_hostname: str | None = None,
                  timeout: float | None = None) -> Any:
        if ssl_context is not self._context or server_hostname != self._host:
            self._stream.close()  # made for other settings: never pass it off as these
            return self._again().start_tls(ssl_context, server_hostname=server_hostname, timeout=timeout)
        return self._stream

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(max_bytes, timeout)

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, timeout)

    def close(self) -> None:
        self._stream.close()

    def get_extra_info(self, info: str) -> Any:
        return self._stream.get_extra_info(info)


class Spare(httpcore.NetworkBackend):
    """The one spare line of an httpx client. `used_at`: when a request last started on it (monotonic, 0 = never)."""

    def __init__(self) -> None:
        self.used_at = 0.0
        self._real: Any = None
        self._line: tuple[Any, tuple[str, int], float, ssl.SSLContext | None] | None = None
        self._lock = threading.Lock()  # around _line
        self._opening = threading.Lock()  # one handshake at a time

    # ------------------------------------------------------------------ ahead of the request
    def prepare(self, client: httpx.Client, url: str) -> bool:
        """Open a line to `url`'s server for the next request of `client`. True when one is ready."""
        target = httpx.URL(url)
        host, secure = target.host, target.scheme == "https"
        if _is_local(host) or target.scheme not in ("http", "https"):
            return False
        pool = getattr(client._transport_for_url(target), "_pool", None)
        if type(pool) is not httpcore.ConnectionPool or getattr(pool, "_proxy", None) is not None:
            return False  # through a proxy the line would go to the proxy, not to the model
        key = (host, target.port or (443 if secure else 80))
        with self._opening:
            with self._lock:
                line = self._line
            if line is not None and line[1] == key and time.monotonic() - line[2] < RENEW:
                return True
            real = pool._network_backend if pool._network_backend is not self else self._real
            context = pool._ssl_context if secure else None
            if secure and context is None:
                return False  # httpcore would make its own for the request, and the two must be the same
            stream = real.connect_tcp(key[0], key[1], timeout=CONNECT, socket_options=pool._socket_options)
            if context is not None:
                context.set_alpn_protocols(["http/1.1", "h2"] if pool._http2 else ["http/1.1"])
                stream = stream.start_tls(context, server_hostname=host, timeout=CONNECT)
            self._real, pool._network_backend = real, self
            with self._lock:
                old, self._line = self._line, (stream, key, time.monotonic(), context)
        if old is not None:
            old[0].close()
        late = threading.Timer(KEEP, self._drop, (stream,))
        late.daemon = True
        late.start()
        return True

    def _drop(self, stream: Any) -> None:
        with self._lock:
            if self._line is None or self._line[0] is not stream:
                return
            self._line = None
        stream.close()

    def close(self) -> None:
        with self._lock:
            line, self._line = self._line, None
        if line is not None:
            line[0].close()

    # ------------------------------------------------------------------ what httpcore calls
    def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                    socket_options: Any = None) -> Any:
        def fresh() -> Any:
            return self._real.connect_tcp(host, port, timeout=timeout, local_address=local_address,
                                          socket_options=socket_options)

        with self._lock:
            line = self._line if self._line is not None and self._line[1] == (host, port) else None
            if line is not None:
                self._line = None
        if line is not None:
            stream, _key, since, context = line
            if time.monotonic() - since < KEEP and _open(stream):
                self.used_at = time.monotonic()
                return stream if context is None else _Ready(stream, context, host, fresh)
            stream.close()
        return fresh()

    def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options: Any = None) -> Any:
        return self._real.connect_unix_socket(path, timeout=timeout, socket_options=socket_options)

    def sleep(self, seconds: float) -> None:
        self._real.sleep(seconds)
