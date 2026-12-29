"""This PC answers the user's other devices through their ALICE account server (#1050 step 6).

The PC signs in to the account (Settings → Connections → Cloud and phone) and dials out to the server's gateway, so it
needs no open port and works behind CGNAT; once the account server runs, this replaces the Cloudflare relay (relay.py).
Another device of the account (the phone) sends a request as a signed, end-to-end encrypted envelope
(alice/account/envelope.py); this PC opens it, checks that the sender is an approved device in the account's signed
device log, runs the request against its own phone server on 127.0.0.1 with the phone token, and sends the answer back
the same way. The server only passes envelopes along: it can't read a request, change it or send one of its own.

Off until the user turns it on (Settings → Connections → Cloud and phone), and every request is written to
~/.alice/gateway.log.

Payloads (JSON):
* request, kind "message": {"rid", "m": method, "p": path, "h": headers, "b": base64 body}
* answer, kind "reply": {"rid", "n": chunk number, "s": status and "h": headers (chunk 0), "b": base64 data,
  "end": true on the last chunk}. A long answer, and an event stream (relay.is_stream), comes in several chunks.
* cancel, kind "stop": {"rid"}
"""

from __future__ import annotations

import base64
import binascii
import http.client
import json
import os
import queue
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from alice.app.relay import is_stream
from alice.config import alice_home

METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")
CHUNK = 400 * 1024  # answer bytes per envelope: twice in base64 they stay under the phone's limit (AccountCrypto.unb64, 1 MB)
MAX_ANSWER = 64 * 1024 * 1024  # a plain answer longer than this is cut off
STREAM_FLUSH = 0.3  # seconds an event stream gathers data before it goes out
MAX_RUNNING = 16
POLL_WAIT = 20.0
IDLE = 15.0  # seconds between checks while off or signed out
REQUEST_HEADERS = ("accept", "accept-language", "content-type", "if-none-match", "last-event-id", "range",
                   "x-alice-client")  # the phone's page says that it is one
DROP_ANSWER_HEADERS = ("connection", "content-length", "set-cookie", "transfer-encoding", "keep-alive")

Forward = Callable[[str, str, dict[str, str], bytes, bool], tuple[int, dict[str, str], Iterator[bytes]]]


# ---------------------------------------------------------------------------------------------------- settings
def settings_path() -> Path:
    return alice_home() / "gateway.json"


def enabled() -> bool:
    try:
        return json.loads(settings_path().read_text(encoding="utf-8")).get("enabled") is True
    except (OSError, ValueError, AttributeError):
        return False


def set_enabled(on: bool) -> None:
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"enabled": bool(on)}, f)
    os.replace(tmp, p)


def log_path() -> Path:
    return alice_home() / "gateway.log"


def _log(line: str) -> None:
    p = log_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")
    except OSError:
        pass  # the log must not stop the PC from answering


def recent(lines: int = 50) -> list[str]:
    """The last requests other devices made, newest last, for Settings → Connections → Cloud and phone."""
    try:
        return log_path().read_text(encoding="utf-8").splitlines()[-lines:]
    except OSError:
        return []


# ----------------------------------------------------------------------------------------------------- requests
class BadRequest(Exception):
    pass


def parse_request(payload: bytes) -> tuple[str, str, str, dict[str, str], bytes]:
    """(rid, method, path, headers, body) from a request payload, or BadRequest. Only plain paths on this PC's own
    server: no scheme, host or "..", and only the headers in REQUEST_HEADERS."""
    try:
        d = json.loads(payload)
    except ValueError:
        raise BadRequest("not JSON") from None
    if not isinstance(d, dict):
        raise BadRequest("not an object")
    rid, method, path, headers, body = d.get("rid"), d.get("m"), d.get("p"), d.get("h") or {}, d.get("b") or ""
    if not isinstance(rid, str) or not 0 < len(rid) <= 64 or not rid.isprintable():
        raise BadRequest("bad rid")
    if method not in METHODS:
        raise BadRequest("bad method")
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or len(path) > 4096 \
            or not path.isprintable() or " " in path or ".." in path.split("?", 1)[0]:
        raise BadRequest("bad path")
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise BadRequest("bad headers")
    kept = {k: v for k, v in headers.items()
            if k.lower() in REQUEST_HEADERS and len(v) <= 1024 and "\r" not in v and "\n" not in v}
    if not isinstance(body, str):
        raise BadRequest("bad body")
    try:
        raw = base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest("bad body") from None
    return rid, method, path, kept, raw


def local_forward(port: int, token: Callable[[], str]) -> Forward:
    """Runs a request against this PC's phone server on 127.0.0.1, with the phone token added here."""

    def forward(method: str, path: str, headers: dict[str, str], body: bytes,
                stream: bool) -> tuple[int, dict[str, str], Iterator[bytes]]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=None if stream else 120)
        sent = dict(headers)
        sent["X-Alice-Token"] = token()
        sent["Host"] = f"127.0.0.1:{port}"
        conn.request(method, path, body=body or None, headers=sent)
        resp = conn.getresponse()
        stream = stream or is_stream(path, dict(resp.getheaders()))

        def chunks() -> Iterator[bytes]:
            try:
                while True:
                    data = resp.read1(CHUNK) if stream else resp.read(CHUNK)
                    if not data:
                        return
                    yield data
            finally:
                conn.close()

        return resp.status, dict(resp.getheaders()), chunks()

    return forward


class GatewayBridge:
    """Collects envelopes for this PC from the account server and answers them. client() gives the account client
    (or None while signed out); it is shared with Settings → Connections → Cloud and phone, which is why AccountClient
    locks its tokens."""

    def __init__(self, client: Callable[[], Any], forward: Forward, is_on: Callable[[], bool] = enabled,
                 log: Callable[[str], None] = _log, sleep: Callable[[float], Any] | None = None):
        self._client, self._forward, self._is_on, self._log = client, forward, is_on, log
        self._stop = threading.Event()
        self._sleep = sleep or self._stop.wait
        self._running: dict[tuple[str, str], threading.Event] = {}  # (sender, rid): set when cancelled
        self._lock = threading.Lock()
        self.connected = False
        self.thread = threading.Thread(target=self._loop, daemon=True, name="alice-gateway")

    def start(self) -> GatewayBridge:
        self.thread.start()
        return self

    def stop(self) -> None:
        global current
        if current is self:
            current = None
        self._stop.set()
        with self._lock:
            for cancelled in self._running.values():
                cancelled.set()

    # -------------------------------------------------------------------------------------------------- the loop
    def _ready(self) -> Any:
        if not self._is_on():
            return None
        c = self._client()
        if c is None or not getattr(c, "signed_in", False):
            return None
        if getattr(c, "state", "") == "pending":  # approved on another device since? the loop asks once per IDLE
            try:
                c.refresh_state()
            except Exception as e:  # noqa: BLE001 - offline or removed: stay idle, the panel shows why
                self._log(f"gateway: {e}")
        return c if getattr(c, "state", "") == "approved" else None

    def _loop(self) -> None:
        wait = 2.0
        while not self._stop.is_set():
            c = self._ready()
            if c is None:
                self.connected = False
                self._sleep(IDLE)
                continue
            if self.poll_once(c):
                wait = 2.0
            else:
                self.connected = False
                self._sleep(wait)
                wait = min(wait * 2, 120.0)

    def poll_once(self, c: Any, wait: float | None = None) -> bool:
        """One poll: handle what came. False when the server couldn't be reached."""
        try:
            got, refused = c.receive(wait=POLL_WAIT if wait is None else wait)
        except Exception as e:  # noqa: BLE001 - no internet, server down, signed out elsewhere: try again later
            self._log(f"gateway: {e}")
            return False
        self.connected = True
        if refused:
            self._log(f"refused {refused} message(s) that didn't check out")
        for opened in got:
            self.handle(c, opened)
        return True

    # ---------------------------------------------------------------------------------------------- one message
    def handle(self, c: Any, opened: Any) -> None:
        peer = c.peer(opened.sender)
        if peer is None:  # open_ already checked this; the log may have changed in between
            return
        who = f"{peer.kind} {opened.sender[4:12]}"
        if opened.kind == "stop":
            try:
                rid = str(json.loads(opened.payload).get("rid"))
            except (ValueError, AttributeError):
                return
            with self._lock:
                cancelled = self._running.get((opened.sender, rid))
            if cancelled is not None:
                cancelled.set()
            return
        if opened.kind != "message":
            return
        try:
            rid, method, path, headers, body = parse_request(opened.payload)
        except BadRequest as e:
            self._log(f"{who} bad request: {e}")
            return
        key = (opened.sender, rid)
        with self._lock:
            if key in self._running:
                return
            busy = len(self._running) >= MAX_RUNNING
            if not busy:
                self._running[key] = threading.Event()
        if busy:
            self._answer(c, opened.sender, rid, 0, 503, {"Content-Type": "application/json"},
                         json.dumps({"ok": False, "error": "busy"}).encode(), True)
            return
        threading.Thread(target=self._run, args=(c, opened.sender, who, rid, method, path, headers, body),
                         daemon=True, name="alice-gateway-req").start()

    def _answer(self, c: Any, to: str, rid: str, n: int, status: int | None, headers: dict[str, str] | None,
                data: bytes, end: bool) -> bool:
        out: dict[str, Any] = {"rid": rid, "n": n, "b": base64.b64encode(data).decode("ascii"), "end": end}
        if n == 0:
            out["s"], out["h"] = status, headers or {}
        try:
            c.send(to, "reply", json.dumps(out).encode())
            return True
        except Exception as e:  # noqa: BLE001 - the answer can't go out; the device will time out
            self._log(f"answer {rid} not sent: {e}")
            return False

    def _run(self, c: Any, to: str, who: str, rid: str, method: str, path: str, headers: dict[str, str],
             body: bytes) -> None:
        with self._lock:
            cancelled = self._running[(to, rid)]
        stream = is_stream(path)
        status = 0
        try:
            try:
                status, got_headers, chunks = self._forward(method, path, headers, body, stream)
            except Exception as e:  # noqa: BLE001 - the local server didn't answer
                status = 502
                self._answer(c, to, rid, 0, 502, {"Content-Type": "application/json"},
                             json.dumps({"ok": False, "error": f"computer: {e}"}).encode(), True)
                return
            stream = stream or is_stream(path, got_headers)
            kept = {k: v for k, v in got_headers.items() if k.lower() not in DROP_ANSWER_HEADERS}
            self._send_answer(c, to, rid, status, kept, chunks, stream, cancelled)
        finally:
            with self._lock:
                self._running.pop((to, rid), None)
            self._log(f"{who} {method} {path.split('?', 1)[0]} {status}")

    def _send_answer(self, c: Any, to: str, rid: str, status: int, headers: dict[str, str], chunks: Iterator[bytes],
                     stream: bool, cancelled: threading.Event) -> None:
        n, total, pending, last = 0, 0, b"", time.monotonic()
        if stream:
            chunks = _with_pauses(chunks, STREAM_FLUSH)
        try:
            for data in chunks:
                if cancelled.is_set():
                    return
                total += len(data)
                if not stream and total > MAX_ANSWER:
                    break
                pending += data
                if len(pending) >= CHUNK or (stream and pending and time.monotonic() - last >= STREAM_FLUSH):
                    if not self._answer(c, to, rid, n, status, headers, pending[:CHUNK], False):
                        return
                    n, pending, last = n + 1, pending[CHUNK:], time.monotonic()
            self._answer(c, to, rid, n, status, headers, pending, True)
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                close()


def _with_pauses(chunks: Iterator[bytes], pause: float) -> Iterator[bytes]:
    """The chunks as they come, and b"" after each pause without one. An event stream is quiet for as long as nothing
    happens, and the end of an answer used to wait in _send_answer for the next event or keep-alive (#1835). A thread
    of its own reads: a read can't be given up halfway."""
    got: queue.Queue[bytes | BaseException | None] = queue.Queue(maxsize=64)
    left = threading.Event()

    def put(item: bytes | BaseException | None) -> bool:
        while not left.is_set():
            try:
                got.put(item, timeout=1.0)
                return True
            except queue.Full:
                pass  # the server takes the answer more slowly than it comes
        return False

    def read() -> None:
        end: BaseException | None = None
        try:
            for data in chunks:
                if not put(data):
                    return
        except Exception as e:  # noqa: BLE001 - raised again where the answer is sent
            end = e
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                close()
            put(end)

    threading.Thread(target=read, daemon=True, name="alice-gateway-read").start()
    try:
        while True:
            try:
                item = got.get(timeout=pause)
            except queue.Empty:
                item = b""
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        left.set()  # the reader ends at the next event or keep-alive


current: GatewayBridge | None = None  # the running bridge, for Settings → Connections → Cloud and phone


def start_for(port: int, client: Callable[[], Any], token: Callable[[], str]) -> GatewayBridge:
    global current
    current = GatewayBridge(client, local_forward(port, token)).start()
    return current
