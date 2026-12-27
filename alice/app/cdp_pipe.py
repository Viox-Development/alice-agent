"""The way into a browser that ALICE runs: DevTools through a pipe, with a key in front of it.

A browser started with --remote-debugging-port lets every program on the computer drive it, commands in the sandbox
included. ALICE's own browsers are started with --remote-debugging-pipe: only this process holds the pipe's ends, and
when it ends, the browser does too. Several parts use one browser at the same time (each chat's Playwright, which is a
program of its own, and the panel), so they connect to a WebSocket here, on this computer only, and must send a key
that is never written down or put in an address.

The pipe is one connection. Each client gets a session of its own on it (the browser's, or a tab's), which it takes for
its whole connection: the numbers of its commands and the name of that session are changed on the way. The messages
themselves aren't taken apart: a picture of the screen is large, and what is needed stands at the beginning and the end."""

from __future__ import annotations

import hmac
import itertools
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
from concurrent.futures import Future
from typing import Any
from urllib.parse import unquote, urlsplit

KEY_HEADER = "X-Alice-Browser-Key"
_keys: dict[int, str] = {}  # port -> key, of the browsers this process runs

_ID = re.compile(rb'\{"id":(\d+)')
_SESSION = re.compile(rb',"sessionId":"([^"\\]+)"\}\Z')
_TELLS_SESSION = ("Target.attachToTarget", "Target.attachToBrowserTarget")
# Chromium takes the pipe as files 3 and 4 there. A small program puts them in place and becomes the browser: work
# between fork and exec isn't safe in a process with threads.
_POSIX_START = ("import os,sys,fcntl;a=[int(n) for n in sys.argv[1:3]];"
                "r,w=[fcntl.fcntl(n,fcntl.F_DUPFD,10) for n in a];[os.close(n) for n in a];"
                "os.dup2(r,3);os.dup2(w,4);os.close(r);os.close(w);os.execvp(sys.argv[3],sys.argv[3:])")


def headers(url: str) -> dict[str, str]:
    """What a client of one of these browsers has to send; {} for any other address."""
    try:
        key = _keys.get(urlsplit(url).port or 0)
    except ValueError:
        return {}
    return {KEY_HEADER: key} if key else {}


def connect(url: str) -> Any:
    from websockets.sync.client import connect as ws_connect

    return ws_connect(url, max_size=64 * 2**20, open_timeout=5, additional_headers=headers(url))


def _start(args: list[str]) -> tuple[subprocess.Popen, int, int]:
    """(the browser, the end ALICE reads, the end ALICE writes)"""
    from alice import procgroup, runtime

    theirs_in, ours_out = os.pipe()
    ours_in, theirs_out = os.pipe()
    kw: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    args = [*args[:-1], "--remote-debugging-pipe", args[-1]]
    try:
        if sys.platform == "win32":
            import msvcrt

            ends = [msvcrt.get_osfhandle(fd) for fd in (theirs_in, theirs_out)]
            for h in ends:
                os.set_handle_inheritable(h, True)
            args.insert(-1, f"--remote-debugging-io-pipes={ends[0]},{ends[1]}")
            kw["startupinfo"] = subprocess.STARTUPINFO(lpAttributeList={"handle_list": ends})  # these and no others
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            args = [str(runtime.console_python()), "-I", "-S", "-c", _POSIX_START, str(theirs_in), str(theirs_out), *args]
            kw["pass_fds"] = (theirs_in, theirs_out)
        return procgroup.popen(args, **kw), ours_in, ours_out
    except BaseException:
        os.close(ours_in)
        os.close(ours_out)
        raise
    finally:
        os.close(theirs_in)
        os.close(theirs_out)


class _Client:
    """A connection of one of ALICE's parts. A thread of its own sends to it, so that a slow one holds up no other."""

    def __init__(self, ws: Any, session: str):
        self.ws, self.session = ws, session
        self.out: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        threading.Thread(target=self._send, daemon=True, name="alice-browser-client").start()

    def _send(self) -> None:
        try:
            while (raw := self.out.get()) is not None:
                self.ws.send(raw.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 - it went away; the thread that reads from it cleans up
            pass
        self.ws.close()


class Browser:
    def __init__(self, args: list[str], wait: float = 15.0):
        """Start a browser: args[0] is the program, the last one the page. ConnectionError when it doesn't answer;
        it is ended then."""
        from websockets.sync.server import serve

        self.closed = False
        self._lock = threading.Lock()
        self._write = threading.Lock()
        self._ids = itertools.count(1)
        self._waiting: dict[int, tuple[_Client | Future, int, str, str]] = {}  # who asked, its number, method, tab
        self._sessions: dict[str, tuple[_Client, str]] = {}  # session -> whose it is, and which tab
        self._recent: list[str] = []  # tabs, the one last opened or brought to the front first
        self.proc, self._in, self._out = _start(args)
        self._server = serve(self._serve, "127.0.0.1", 0, process_request=self._check, compression=None, max_size=None)
        self.port = int(self._server.socket.getsockname()[1])
        self._key = _keys[self.port] = secrets.token_urlsafe(32)
        for run, name in ((self._read, "read"), (self._server.serve_forever, "serve")):
            threading.Thread(target=run, daemon=True, name=f"alice-browser-{name}").start()
        try:
            self.command("Target.setDiscoverTargets", {"discover": True}, timeout=wait)
        except OSError:
            self.proc.kill()
            self.close()
            raise

    @property
    def endpoint(self) -> str:
        return f"ws://127.0.0.1:{self.port}/browser"

    def close(self) -> None:
        """Let go of the pipe: a browser that still runs ends itself."""
        with self._write:
            if self.closed:
                return
            self.closed = True
            os.close(self._out)
        _keys.pop(self.port, None)
        self._server.shutdown()
        with self._lock:
            waiting, self._waiting = list(self._waiting.values()), {}
            clients = {c for c, _tab in self._sessions.values()}
        for who, *_rest in waiting:
            if isinstance(who, Future):
                who.set_exception(ConnectionError("the browser closed"))
        for c in clients:
            c.out.put(None)

    # -------------------------------------------------------------------------------------------- the browser's side
    def _read(self) -> None:
        begun: list[bytes] = []
        try:
            while chunk := os.read(self._in, 1 << 18):
                *whole, last = chunk.split(b"\0")
                for part in whole:
                    self._from_browser(b"".join([*begun, part]))
                    begun = []
                begun.append(last)
        except OSError:
            pass  # it ended
        finally:
            os.close(self._in)
            self.close()

    def _from_browser(self, raw: bytes) -> None:
        if not raw.startswith((b'{"id":', b'{"method":')):  # never seen, but the order isn't promised
            msg = json.loads(raw)
            first = "id" if "id" in msg else "method"
            session = {"sessionId": msg.pop("sessionId")} if "sessionId" in msg else {}
            raw = json.dumps({first: msg.pop(first), **msg, **session}, separators=(",", ":")).encode()
        at = _SESSION.search(raw, max(0, len(raw) - 200))
        session = at[1].decode() if at else ""
        if number := _ID.match(raw):
            with self._lock:
                who, theirs, method, tab = self._waiting.pop(int(number[1]), (None, 0, "", ""))
            if isinstance(who, Future):
                who.set_result(json.loads(raw))
                return
            if who is None:
                return  # it left meanwhile
            if method in _TELLS_SESSION and (new := (json.loads(raw).get("result") or {}).get("sessionId")):
                self._sessions[new] = (who, tab)
        else:
            who = self._sessions.get(session, (None, ""))[0]
            if raw.startswith(b'{"method":"Target.'):
                self._target_event(json.loads(raw), who)
            if who is None:
                return
        if at and session == who.session:
            raw = raw[:at.start()] + b"}"
        who.out.put(b'{"id":%d' % theirs + raw[number.end():] if number else raw)

    def _target_event(self, msg: dict[str, Any], who: _Client | None) -> None:
        method, p = msg["method"], msg.get("params") or {}
        info = p.get("targetInfo") or {}
        if method == "Target.attachedToTarget" and who is not None:
            self._sessions[p["sessionId"]] = (who, info.get("targetId", ""))
        elif method == "Target.detachedFromTarget":
            gone = self._sessions.pop(p.get("sessionId", ""), None)
            if gone and gone[0].session == p.get("sessionId"):
                gone[0].out.put(None)  # its tab was closed
        elif method == "Target.targetCreated" and who is None:
            self._to_front(info.get("targetId", ""))
        elif method == "Target.targetDestroyed" and who is None and p.get("targetId") in self._recent:
            self._recent.remove(p["targetId"])

    def _to_front(self, tab: str) -> None:
        self._recent = [tab, *(t for t in self._recent if t != tab)]

    def _send(self, who: _Client | Future, msg: dict[str, Any]) -> None:
        method, p = str(msg.get("method") or ""), msg.get("params") or {}
        tab = str(p.get("targetId") or self._sessions.get(msg.get("sessionId", ""), (None, ""))[1])
        if method in ("Page.bringToFront", "Target.activateTarget"):
            self._to_front(tab)
        number = next(self._ids)
        with self._lock:
            self._waiting[number] = (who, msg.get("id", 0), method, tab)
        raw = memoryview(json.dumps({**msg, "id": number}).encode() + b"\0")
        with self._write:
            if self.closed:
                raise ConnectionError("the browser closed")
            try:
                while raw:
                    raw = raw[os.write(self._out, raw):]
            except OSError as e:  # Windows has another error for this than a broken pipe
                raise ConnectionError("the browser closed") from e

    def command(self, method: str, params: dict[str, Any] | None = None, timeout: float = 5.0) -> dict[str, Any]:
        answer: Future = Future()
        self._send(answer, {"method": method, "params": params or {}})
        try:
            msg = answer.result(timeout)
        except TimeoutError as e:
            raise ConnectionError(f"{method} did not answer") from e
        if "error" in msg:
            raise ConnectionError(str(msg["error"].get("message") or msg["error"]))
        return msg.get("result") or {}

    def http(self, path: str) -> Any:
        """The answers of a debugging port's /json pages, which a pipe doesn't have."""
        what, _sep, arg = path.removeprefix("/json/").partition("?" if "?" in path else "/")
        if what == "version":
            v = self.command("Browser.getVersion")
            return {"Browser": v.get("product", ""), "User-Agent": v.get("userAgent", "")}
        if what == "new":
            arg = self.command("Target.createTarget", {"url": unquote(arg)})["targetId"]
        elif what in ("activate", "close"):
            return self.command(f"Target.{what}Target", {"targetId": arg})
        rows = [{"id": t["targetId"], "type": t["type"], "title": t["title"], "url": t["url"],
                 "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/page/{t['targetId']}"}
                for t in self.command("Target.getTargets")["targetInfos"]]
        if what == "new":
            return next((r for r in rows if r["id"] == arg), {})
        order = {tab: i for i, tab in enumerate(self._recent)}
        return sorted(rows, key=lambda r: order.get(r["id"], len(order)))

    # --------------------------------------------------------------------------------------------- the clients' side
    def _check(self, connection: Any, request: Any) -> Any:
        """Before the WebSocket opens. A web page sends an Origin; ALICE's parts don't."""
        given = request.headers.get(KEY_HEADER) or ""
        right = hmac.compare_digest(given.encode(errors="replace"), self._key.encode())
        if right and request.headers.get("Origin") is None:
            return None
        return connection.respond(403, "forbidden\n")

    def _serve(self, ws: Any) -> None:
        tab = ws.request.path.removeprefix("/page/") if ws.request.path.startswith("/page/") else ""
        try:
            session = self.command(*(("Target.attachToTarget", {"targetId": tab, "flatten": True}) if tab
                                     else ("Target.attachToBrowserTarget",)))["sessionId"]
        except OSError:
            return  # no such tab, or the browser is gone
        me = _Client(ws, session)
        self._sessions[session] = (me, tab)
        if self.closed:
            me.out.put(None)  # it closed just now and didn't see this one
        try:
            for raw in ws:
                msg = json.loads(raw)
                self._send(me, {"sessionId": session, **msg})
        except Exception:  # noqa: BLE001 - either side went away
            pass
        finally:
            me.out.put(None)
            for s in [s for s, (c, _tab) in list(self._sessions.items()) if c is me]:
                self._sessions.pop(s, None)
            try:
                self._send(Future(), {"method": "Target.detachFromTarget", "params": {"sessionId": session}})
            except OSError:
                pass  # the browser is gone, and the session with it
