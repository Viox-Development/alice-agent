"""MCP over HTTP: servers that run somewhere else (Google's for Gmail and Calendar, Notion's, GitHub's...).

A message is one POST, and its answer is JSON or a short event stream. Since the revision of 2026-07-28 there is no session:
each request says who asks and what it can do. Older servers want the `initialize` handshake first; start() finds out which
kind this one is, once, so a call that writes something is never the one that is sent twice.

A server can stop a call and ask the user first (Google does before it sends a mail or deletes an event). The question goes
to the user through `ask`, with the server's own words and choices, and only their click answers it: the model sees neither.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.parse
from typing import Any, Callable

from alice import __version__
from alice.i18n import language
from alice.mcp import PROTOCOL_VERSION, MCPError, MCPServer

MODERN = "2026-07-28"
META = "io.modelcontextprotocol/"
MAX_BODY = 32 * 1024 * 1024  # bytes of one answer: a server must not fill the memory
MAX_QUESTIONS = 4  # of one call
MODERN_ERRORS = (-32020, -32021, -32022)  # header mismatch, missing capability, unsupported version: a modern server says so
NO_ONE_TO_ASK = -32021

Ask = Callable[[str, list[str]], str]  # (question, choices) -> the choice, other words of the user, or "" when closed


class HTTPError(MCPError):
    """The server refused the request, so nothing was carried out. status: HTTP's; 0 when JSON-RPC said no."""

    def __init__(self, text: str, status: int = 0, code: int = 0):
        super().__init__(text)
        self.status, self.code = status, code


class NeedsSignIn(HTTPError):
    """401. challenge: the WWW-Authenticate header, which says where to sign in."""

    def __init__(self, text: str, challenge: str = ""):
        super().__init__(text, 401)
        self.challenge = challenge


class _Legacy(Exception):
    pass


def check_url(url: str) -> str:
    """The address, or ValueError: a token must not travel unprotected, except to this computer itself."""
    u = urllib.parse.urlsplit(url.strip())
    local = u.hostname in ("127.0.0.1", "localhost", "::1")
    if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password or (u.scheme == "http" and not local):
        raise ValueError("the address must start with https:// (http:// only for this computer)")
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))


def _header(value: str) -> str:
    """A name as a header can carry it: plain ASCII, or the spec's Base64 form."""
    if re.fullmatch(r"[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?", value) and not value.startswith("=?base64?"):
        return value
    return "=?base64?" + base64.b64encode(value.encode()).decode() + "?="


def asker(ctx: Any) -> Ask | None:
    """How this chat asks the user, or None where nobody can answer (voice, a task running by itself)."""
    ui = getattr(getattr(ctx, "state", {}).get("agent"), "ui", None)
    # Must be on the class: the __getattr__ of sub-agents and voice returns a function for any name.
    if not callable(getattr(type(ui), "ask_choice", None)):
        return None

    def ask(question: str, choices: list[str]) -> str:
        from alice.modes import drive

        with drive.question(step=False) as q:  # reaching for the answer is not taking the mouse back (#1581)
            answer = str(ui.ask_choice(question, choices, False) or "").strip()
            q.allowed = bool(answer)
        return answer
    return ask


class HttpMCPServer(MCPServer):
    """token: the access token to send, read again for each request; renew: a fresh one after the server refused that one
    ("" when there is none). headers: fixed ones, e.g. an API key."""

    remote = True

    def __init__(self, name: str, url: str, token: Callable[[], str] | None = None,
                 renew: Callable[[str], str] | None = None, headers: dict[str, str] | None = None, timeout: float = 60.0,
                 client: Any = None):
        super().__init__(name, "", None, None, timeout)
        self.url = check_url(url)
        self.token, self.renew = token, renew
        self.headers = dict(headers or {})
        self.client = client
        self.modern: bool | None = None  # None: not known yet
        self.session = ""
        self.version = PROTOCOL_VERSION  # what an older server chose
        self._shake = threading.Lock()

    # ------------------------------------------------------------ life
    def start(self) -> None:
        """Find out which kind of server this is. Raises NeedsSignIn or MCPError."""
        with self._shake:
            try:
                res = self._post("server/discover", {}, True)
            except _Legacy:
                self._hello()
            else:
                self.modern = True
                self.server_info = (res.get("_meta") or {}).get(META + "serverInfo") or {}
        self.last_used = time.monotonic()

    def _hello(self) -> None:
        self.modern, self.session = False, ""
        res = self._post("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                        "clientInfo": {"name": "alice", "version": __version__}}, False)
        self.version = str(res.get("protocolVersion") or PROTOCOL_VERSION)
        self.server_info = res.get("serverInfo") or {}
        self.notify("notifications/initialized")

    def wake(self) -> None:
        self.last_used = time.monotonic()

    def close_if_idle(self, now: float | None = None) -> bool:
        return False  # nothing runs here

    def close(self) -> None:
        self._closed.set()

    # --------------------------------------------------------- requests
    def request(self, method: str, params: dict[str, Any] | None = None, ask: Ask | None = None) -> dict[str, Any]:
        if self.modern is None:
            self.start()
        try:
            return self._post(method, params or {}, bool(self.modern), ask is not None)
        except HTTPError as e:
            if e.status != 404 or self.modern or not self.session:
                raise
        with self._shake:  # the server forgot the session and refused the request: a new session, and once more
            self._hello()
        return self._post(method, params or {}, False)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}}, self._headers(method, {}, False))

    def _headers(self, method: str, params: dict[str, Any], modern: bool) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Accept-Language": language(), **self.headers}
        if modern:
            h |= {"MCP-Protocol-Version": MODERN, "Mcp-Method": method}
            if name := params.get("name") or params.get("uri"):
                h["Mcp-Name"] = _header(str(name))
        elif method != "initialize":
            h["MCP-Protocol-Version"] = self.version
            if self.session:
                h["Mcp-Session-Id"] = self.session
        return h

    def _post(self, method: str, params: dict[str, Any], modern: bool, can_ask: bool = False) -> dict[str, Any]:
        with self._lock:
            self._id += 1
            rid = self._id
        if modern:
            params = {**params, "_meta": {META + "protocolVersion": MODERN,
                                          META + "clientInfo": {"name": "ALICE", "version": __version__},
                                          META + "clientCapabilities": {"elicitation": {"form": {}}} if can_ask else {}}}
        status, headers, msg, text = self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params},
                                                self._headers(method, params, modern), rid)
        error = msg.get("error") if isinstance(msg, dict) else None
        error = error if isinstance(error, dict) else {}
        code = error.get("code") if isinstance(error.get("code"), int) else 0
        if status == 401:
            raise NeedsSignIn(f"{self.name}: the sign-in is missing or no longer valid", headers.get("www-authenticate", ""))
        if self.modern is None and modern:  # the first question ever to this server
            versions = (error.get("data") or {}).get("supported") if isinstance(error.get("data"), dict) else None
            if (400 <= status < 500 and status not in (403, 429) or error) and code not in MODERN_ERRORS \
                    or code == -32022 and MODERN not in (versions or []):
                raise _Legacy
        if status >= 400 or error:
            said = str(error.get("message") or "") or _said(msg) or text[:300] or f"HTTP {status}"
            raise HTTPError(f"{self.name}: {said}" + (f" (HTTP {status})" if status >= 400 else ""), status, code)
        if method == "initialize":
            self.session = headers.get("mcp-session-id", "")
        result = msg.get("result") if isinstance(msg, dict) else None
        if not isinstance(result, dict):
            raise MCPError(f"{self.name}: {method} was answered with something that isn't MCP")
        return result

    def _send(self, body: dict[str, Any], headers: dict[str, str], rid: int = 0) -> tuple[int, Any, Any, str]:
        """(status, headers, the JSON-RPC answer or None, the text). A refused token is renewed once: the server didn't
        carry the request out, so it can go again."""
        import httpx

        key = self.token() if self.token else ""
        for last in (False, True):
            sent = {**headers, "Authorization": f"Bearer {key}"} if key else headers
            try:
                with (self.client or httpx).stream("POST", self.url, json=body, headers=sent, timeout=self.timeout) as r:
                    status, got = r.status_code, r.headers
                    msg, text = _read(r, rid)
            except httpx.HTTPError as e:
                raise MCPError(f"{self.name}: no answer from the server ({e.__class__.__name__}: {e})") from e
            if status != 401 or last or not key or self.renew is None or not (fresh := self.renew(key)):
                break
            key = fresh
        return status, got, msg, text

    # ------------------------------------------------------------ calls
    def call_tool(self, name: str, arguments: dict[str, Any], ask: Ask | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"name": name, "arguments": arguments}
        for _turn in range(MAX_QUESTIONS + 1):
            try:
                res = self.request("tools/call", params, ask)
            except HTTPError as e:
                if e.code != NO_ONE_TO_ASK:
                    raise
                raise MCPError(f"NOT DONE: {self.name} wants the user's OK for this, and nobody can be asked here. Tell the user; "
                               "it works in a chat in the app.") from e
            if res.get("resultType") != "input_required":
                return res
            if ask is None:
                raise MCPError(f"NOT DONE: {self.name} wants an answer from the user, and nobody can be asked here")
            answers = {str(key): self._answer(req, ask) for key, req in (res.get("inputRequests") or {}).items()}
            # Unchanged otherwise: the server ties the answer to these very arguments
            params = {"name": name, "arguments": arguments, "inputResponses": answers}
            if "requestState" in res:
                params["requestState"] = res["requestState"]
        raise MCPError(f"NOT DONE: {self.name} kept asking")

    def _answer(self, req: Any, ask: Ask) -> dict[str, Any]:
        p = req.get("params") if isinstance(req, dict) and req.get("method") == "elicitation/create" else None
        fields = ((p or {}).get("requestedSchema") or {}).get("properties") or {}
        if not p or p.get("mode", "form") != "form" or len(fields) != 1:
            raise MCPError(f"NOT DONE: {self.name} wants something from the user that ALICE can't ask for")
        (key, field), = fields.items()
        if field.get("type") == "boolean":
            choices = {"OK": True, "No": False}
        elif field.get("oneOf"):
            choices = {str(o.get("title") or o.get("const")): o.get("const") for o in field["oneOf"]}
        else:
            values = field.get("enum") or []
            names = field.get("enumNames") or []
            choices = {str(names[n] if n < len(names) else v): v for n, v in enumerate(values)}
        if len(choices) < 2:
            raise MCPError(f"NOT DONE: {self.name} wants something from the user that ALICE can't ask for")
        said = re.sub(r"\*\*|[ \t]+$", "", str(p.get("message") or ""), flags=re.M).strip()
        title = str(field.get("title") or "").strip()
        answer = ask("\n\n".join(t for t in (f"[{self.name}] {title}".strip(), said if said != title else "") if t), list(choices))
        if answer and answer not in choices:  # their own words are a no to this, and say what they want instead
            raise MCPError(f"NOT DONE. Asked whether to go on, the user answered: {answer}")
        return {"action": "accept", "content": {key: choices[answer]}} if answer else {"action": "cancel"}


def _read(r: Any, rid: int) -> tuple[Any, str]:
    """(the JSON-RPC message that answers rid, or None; the text when it isn't one). An event stream is left as soon as
    the answer is there: a server may keep it open."""
    if "text/event-stream" in r.headers.get("content-type", ""):
        data: list[str] = []
        size = 0
        for row in r.iter_lines():
            size += len(row)
            if size > MAX_BODY:
                raise MCPError("the answer is too big")
            if row.startswith("data:"):
                data.append(row[5:].removeprefix(" "))
            elif not row and data:
                if (msg := _answers("\n".join(data), rid)) is not None:
                    return msg, ""
                data = []
        return _answers("\n".join(data), rid), ""
    raw = bytearray()
    for chunk in r.iter_bytes():
        raw += chunk
        if len(raw) > MAX_BODY:
            raise MCPError("the answer is too big")
    text = raw.decode("utf-8", "replace")
    try:
        msg = json.loads(text)
    except ValueError:
        return None, text
    return (msg if isinstance(msg, dict) else None), text


def _answers(data: str, rid: int) -> dict[str, Any] | None:
    try:
        msg = json.loads(data)
    except ValueError:
        return None
    return msg if isinstance(msg, dict) and "method" not in msg and msg.get("id") in (rid, None) else None


def _said(msg: Any) -> str:
    """The text of a tool result that came with an HTTP error."""
    content = (msg.get("result") or {}).get("content") if isinstance(msg, dict) and isinstance(msg.get("result"), dict) else None
    return " ".join(str(c.get("text") or "") for c in content or [] if isinstance(c, dict)).strip()[:500]
