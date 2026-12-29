"""MCP (Model Context Protocol) client: servers started here (stdio); alice/mcp_http.py has the ones reached by address.

Connects external tool servers the way Claude Code does (GitHub, databases, Blender, Unity
MCP servers, etc.). config.toml:

    [mcp.servers.dosyalar]
    command = "npx"
    args = ["-y", "@modelcontextprotocol/server-filesystem", "C:/Users/you/Projects"]
    # env = { TOKEN = "${GITHUB_TOKEN}" }   # ${AD} ortamdan / .env'den doldurulur
    # enabled = false
    # trust_annotations = true   # trust the "readOnlyHint" tag: those tools count as reads (plan mode too,
    #                            # no prompt). Otherwise tagged tools count as writes (ask mode prompts).
    # idle_close = 0             # keep this server running; otherwise it stops after [resources] mcp_idle_close
    #                            # seconds without a call and starts again on the next one (#1175)

    [mcp.servers.notion]
    url = "https://mcp.notion.com/mcp"   # Settings → Tools → MCP servers signs in, in the browser
    # headers = { Authorization = "Bearer ${NOTION_TOKEN}" }   # or a key, for a server without a sign-in page

Each server's tools are added to the agent as `mcp__<server>__<tool>`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from alice import __version__, give_back
from alice.config import LOADED_ENV_KEYS, Config, alice_home
from alice.i18n import _
from alice.notes import Note
from alice.tools.base import DANGER, EXEC, READ, SEND, WRITE, Tool, ToolContext, ToolError, ToolResult

# Trace for swallowed errors: silent by default, visible with `logging.basicConfig(level=logging.DEBUG)`.
log = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-06-18"
RESTARTS, RESTART_WINDOW = 3, 600.0  # a crashed server is started again at most this often
MAX_PAGES = 100  # tools/list and resources/list pages: a server that always sends a nextCursor must not hold start-up forever
# Irreversible actions (merging PRs, deleting files/branches/repos, closing): ask for approval even in auto mode.
_DANGER_WORDS = ("merge", "delete", "remove", "drop", "destroy", "close", "archive", "transfer", "force", "wipe", "erase",
                 "purge", "truncate", "reset", "revoke", "uninstall", "unpublish", "overwrite")
# A tool that sends, publishes or pays: [agent] confirm_outward asks first, as with ALICE's own mail and message tools.
_SEND_VERBS = frozenset({"send", "post", "reply", "comment", "publish", "share", "invite", "email", "pay", "buy", "purchase",
                         "checkout", "forward", "tweet", "broadcast"})
_MAKE_VERBS = frozenset({"create", "add", "submit", "make", "place", "write", "new", "confirm"})
_SENT_THINGS = frozenset({"comment", "comments", "reply", "message", "messages", "mail", "email", "invite", "invitation",
                          "payment", "payout", "refund", "charge", "order", "purchase", "transaction", "post", "tweet",
                          "booking", "reservation"})
# Word breaks in tool names: separators (delete_file, branch-delete, page.delete) and case changes (repoDelete,
# APIDelete). Only "_" counted before, so kebab-case and camelCase delete tools ran without asking in auto mode.
_WORD_BREAK = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


# Words that start like a destructive verb but aren't one: past forms name a state to list or filter by
# (list_closed_issues, get_deleted_items), a dropdown is a form field (#1017).
_NOT_DANGER = re.compile(r"^(?:(?:merg|delet|remov|clos|archiv|forc)ed|dropped|destroyed|transferred|dropdowns?|"
                         r"closest)$")
# Closing these only ends a view: browser_close, close_tab, closePage.
_VIEWS = frozenset({"tab", "tabs", "page", "pages", "window", "windows", "browser", "dialog", "popup", "modal", "menu",
                    "panel", "view", "viewer"})


def _is_danger(name: str) -> bool:
    words = [w.lower() for w in _WORD_BREAK.split(name) if w]
    view = any(w in _VIEWS for w in words)
    return any(w.startswith(_DANGER_WORDS) and not _NOT_DANGER.match(w) and not (view and w in ("close", "closes"))
               for w in words)


def _is_send(name: str) -> bool:
    """send_email, chat.postMessage, create_payment; not list_orders, get_comment or search_email."""
    words = [w.lower() for w in _WORD_BREAK.split(name) if w]
    first = next((i for i, w in enumerate(words) if w in _SEND_VERBS or w in _MAKE_VERBS), None)
    if first is None or any(w in ("get", "list", "search", "read", "find", "fetch", "count", "draft", "drafts") for w in words):
        return False
    return words[first] in _SEND_VERBS or any(w in _SENT_THINGS for w in words[first + 1:])


class MCPError(Exception):
    pass


# Names of variables that hold secrets. Passwords, secrets and credentials match anywhere (PGPASSWORD); the short
# words match only as whole "_" parts of the name, so OPENAI_API_KEY and HF_TOKEN match but PATH, KEYBOARD and
# TOKENIZERS_PARALLELISM don't.
_SECRET_NAME = re.compile(
    r"(?i)passw(or)?d|secret|credential|(^|_)(api_?key|access_?key|private_?key|key|token|pat)(_|$)")


def _child_env(own: dict[str, str]) -> dict[str, str]:
    """The environment an MCP server starts with: ALICE's own, without the keys ALICE loaded from .env and without
    secret-looking variables, plus what the server's config gives it. Servers are often third-party packages
    (npx -y ...); one that needs a token names it in `env`, as the module docstring shows."""
    base = {k: v for k, v in os.environ.items() if k not in LOADED_ENV_KEYS and not _SECRET_NAME.search(k)}
    return {**base, **own}


class MCPServer:
    remote = False

    def __init__(self, name: str, command: str, args: list[str] | None = None, env: dict[str, str] | None = None,
                 timeout: float = 60.0):
        self.name = name
        self.command = command
        self.args = list(args or [])
        # Fill "${AD}" values from the environment: the token should go in .env, not config.toml.
        self.env = {k: os.path.expandvars(str(v)) for k, v in (env or {}).items()}
        # For GitHub MCP: if GITHUB_PERSONAL_ACCESS_TOKEN is missing or points to a non-existent/narrow token,
        # fallback to the active gh CLI session token so commands don't hit 403 Forbidden.
        if name == "github" or "github" in self.command.lower():
            current_tok = self.env.get("GITHUB_PERSONAL_ACCESS_TOKEN", "")
            if not current_tok or current_tok.startswith("${"):
                try:
                    from alice.tools.github import github_token
                    tok = github_token()
                    if tok:
                        self.env["GITHUB_PERSONAL_ACCESS_TOKEN"] = tok
                except Exception:
                    pass  # no GitHub token: the server starts without it
        self.timeout = timeout
        self.proc: subprocess.Popen | None = None
        self._id = 0
        self._lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self.server_info: dict[str, Any] = {}
        self.trust_annotations = False  # config: trust readOnlyHint when trust_annotations = true
        # Seconds without a call before the process is stopped (0 = never). Its tools stay listed and the next call
        # starts it again: an idle github-mcp-server and its console host held RAM for nothing all day (#1175).
        self.idle_close = 0.0
        self.last_used = time.monotonic()
        self.asleep = False  # stopped for being idle
        self._restarts: list[float] = []  # when a crashed process was started again
        self._life = threading.Lock()  # a call waking the server vs. the idle check stopping it
        self._closed = threading.Event()  # close(): no more restarts or idle checks
        self._idle_thread: threading.Thread | None = None
        give_back.track(self)

    # ------------------------------------------------------------ process
    def _argv(self) -> list[str]:
        exe = shutil.which(self.command) or self.command
        if sys.platform == "win32" and exe.lower().endswith((".cmd", ".bat")):
            return ["cmd", "/c", exe, *self.args]  # batch files such as npx.cmd can't be launched directly
        return [exe, *self.args]

    def start(self) -> None:
        alice_home().mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        with open(alice_home() / f"mcp-{self.name}.log", "ab") as err_log:  # the child gets its own copy
            from alice import procgroup

            self.proc = procgroup.popen(self._argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=err_log, env=_child_env(self.env), **kwargs)
        proc = self.proc
        threading.Thread(target=self._reader, args=(proc,), daemon=True, name=f"mcp-{self.name}").start()
        res = self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                          "clientInfo": {"name": "alice", "version": __version__}})
        self.server_info = res.get("serverInfo", {})
        self.notify("notifications/initialized")
        self.last_used = time.monotonic()
        if self.idle_close > 0 and self._idle_thread is None:
            self._idle_thread = threading.Thread(target=self._idle_loop, daemon=True, name=f"mcp-{self.name}-idle")
            self._idle_thread.start()

    def _idle_loop(self) -> None:
        while not self._closed.wait(min(60.0, max(1.0, self.idle_close / 4))):
            try:
                self.close_if_idle()
            except Exception:  # noqa: BLE001 - the check must keep running
                log.debug("MCP idle check failed", exc_info=True)

    def close_if_idle(self, now: float | None = None) -> bool:
        """Stop the server process when it has had no call for idle_close seconds; True if it was stopped."""
        if self.idle_close <= 0:
            return False
        with self._life:
            now = time.monotonic() if now is None else now
            if (self.asleep or self._pending or self.proc is None or self.proc.poll() is not None
                    or now < self.last_used + self.idle_close):
                return False
            self._stop()
            self.asleep = True
            return True

    gives = "mcp"

    def give_back(self) -> str:
        if self.remote or self.asleep or self.proc is None or self.proc.poll() is not None:
            return ""
        if self.idle_close <= 0:
            return give_back.KEPT
        used = self.last_used
        if give_back.in_use(used):
            return give_back.BUSY
        return give_back.FREED if self.close_if_idle(used + self.idle_close) else give_back.BUSY

    def wake(self) -> None:
        """Before a call: note the use, and start the process again if it was stopped for being idle or has died."""
        with self._life:
            self.last_used = time.monotonic()
            if self.asleep and not self._closed.is_set():
                try:
                    self.start()
                except BaseException:
                    self._stop()  # still asleep: the next call must not leave this one running beside its own
                    raise
                self.asleep = False
            elif not self.remote and self.proc is not None and self.proc.poll() is not None and not self._closed.is_set():
                self._restart()

    def _restart(self) -> None:
        """Start a process that died on its own again (the caller holds _life, so never two at once)."""
        now = time.monotonic()
        self._restarts = [t for t in self._restarts if now - t < RESTART_WINDOW]
        if len(self._restarts) >= RESTARTS:
            raise MCPError(_("MCP '{name}' keeps stopping: it was started again {n} times in {minutes} minutes. See "
                             "mcp-{name}.log in ALICE's folder; it will be tried again later.",
                             name=self.name, n=RESTARTS, minutes=int(RESTART_WINDOW // 60)))
        self._restarts.append(now)
        try:
            self.start()
        except BaseException as e:
            self._stop()
            if isinstance(e, OSError):
                raise MCPError(f"{self.name}: {e}") from e
            raise

    def close(self) -> None:
        self._closed.set()
        self._stop()

    def _stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()  # type: ignore[union-attr]
                self.proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                self.proc.kill()

    # --------------------------------------------------------- JSON-RPC
    def _write(self, msg: dict[str, Any]) -> None:
        if not self.proc or self.proc.poll() is not None:
            raise MCPError(f"the {self.name} server is not running")
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            self.proc.stdin.write(data)  # type: ignore[union-attr]
            self.proc.stdin.flush()  # type: ignore[union-attr]

    def _reader(self, proc: subprocess.Popen[bytes] | None = None) -> None:
        proc = self.proc if proc is None else proc
        assert proc and proc.stdout
        try:
            for raw in proc.stdout:
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:  # non-JSON log line (cp1254 included): don't stop reading
                    continue
                if not isinstance(msg, dict):
                    continue
                if self.proc is not proc:
                    continue
                try:
                    if "method" in msg and "id" in msg:  # request from the server
                        if msg["method"] == "ping":
                            self._write({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
                        else:
                            self._write({"jsonrpc": "2.0", "id": msg["id"],
                                         "error": {"code": -32601, "message": "desteklenmiyor"}})
                        continue
                    pending = self._pending.get(msg.get("id"))
                    if pending:
                        pending[1].update(msg)
                        pending[0].set()
                except Exception:  # noqa: BLE001 - one bad message must not kill the reader
                    log.debug("could not handle an MCP message", exc_info=True)
                    continue
        finally:
            try:
                proc.stdout.close()  # process ended: don't leak the pipe handle
            except Exception:  # noqa: BLE001
                pass
            if self.proc is proc:
                for ev, box in list(self._pending.values()):  # process died
                    box.setdefault("error", {"message": "server closed"})
                    ev.set()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            self._id += 1
            rid = self._id
        ev = threading.Event()
        box: dict[str, Any] = {}
        self._pending[rid] = (ev, box)
        try:
            self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            if not ev.wait(self.timeout):
                raise MCPError(f"{self.name}: {method} timed out")
        finally:
            self._pending.pop(rid, None)
        if "error" in box:
            err = box["error"]
            raise MCPError(f"{self.name}: {err.get('message', err) if isinstance(err, dict) else err}")
        result = box.get("result", {})
        if not isinstance(result, dict):
            raise MCPError(f"{self.name}: {method} answered with {type(result).__name__}, not an object")
        return result

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # ------------------------------------------------------------- tools
    def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor = None
        seen: set[str] = set()
        for _page in range(MAX_PAGES):
            res = self.request("tools/list", {"cursor": cursor} if cursor else {})
            page = res.get("tools")
            tools += page if isinstance(page, list) else []
            cursor = res.get("nextCursor")
            if not cursor or not isinstance(cursor, str) or cursor in seen:  # a cursor seen before loops forever
                break
            seen.add(cursor)
        return tools

    def list_resources(self) -> list[dict[str, Any]]:
        self.wake()
        out: list[dict[str, Any]] = []
        cursor = None
        seen: set[str] = set()
        for _page in range(MAX_PAGES):
            res = self.request("resources/list", {"cursor": cursor} if cursor else {})
            page = res.get("resources")
            out += page if isinstance(page, list) else []
            cursor = res.get("nextCursor")
            if len(out) >= 2000 or not cursor or not isinstance(cursor, str) or cursor in seen:
                break
            seen.add(cursor)
        return out

    def read_resource(self, uri: str) -> dict[str, Any]:
        self.wake()
        return self.request("resources/read", {"uri": uri})

    def call_tool(self, name: str, arguments: dict[str, Any], ask: Any = None) -> dict[str, Any]:
        """ask: how to put a server's question to the user; only servers reached by address have questions."""
        self.wake()
        return self.request("tools/call", {"name": name, "arguments": arguments})


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


class MCPTool(Tool):
    untrusted = True  # content returned by the server (issue, page, file) comes from outside

    def __init__(self, server: MCPServer, spec: dict[str, Any]):
        self.server = server
        self.remote_name = spec["name"]
        self.name = f"mcp__{_safe(server.name)}__{_safe(spec['name'])}"[:64]
        desc = spec.get("description")
        # The whole text, prefix included, stays within 1000 characters: Gemini Live cuts tool descriptions there.
        self.description = (f"[MCP: {server.name}] " + (desc if isinstance(desc, str) and desc else spec["name"]))[:1000]
        schema = spec.get("inputSchema")
        schema = dict(schema) if isinstance(schema, dict) else {}
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        self.parameters = schema
        ann = spec.get("annotations") or {}
        if ann.get("readOnlyHint") and getattr(server, "trust_annotations", False):
            self.risk = READ
        elif _is_danger(spec["name"]):
            self.risk = DANGER
        elif _is_send(spec["name"]):
            self.risk = SEND
        elif ann.get("readOnlyHint"):
            # The server sets the "read-only" tag itself. An untrusted server could use it to mark a write tool
            # and run it without approval in plan/ask mode. So it counts as a write: auto mode runs it without
            # asking (there is no path to stop it), ask mode asks, plan mode blocks it. For trusted servers:
            # trust_annotations = true.
            self.risk = WRITE
        else:
            self.risk = EXEC
        self.parallel_safe = self.risk == READ  # the client is thread-safe, read-only tools can run in parallel

    def run(self, ctx: ToolContext, **args: Any) -> ToolResult:
        try:
            if getattr(self.server, "remote", False):
                from alice.mcp_http import asker

                res = self.server.call_tool(self.remote_name, args, asker(ctx))
            else:
                res = self.server.call_tool(self.remote_name, args)
        except MCPError as e:
            raise ToolError(str(e)) from e
        texts, images = [], []
        content = res.get("content")
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                texts.append(part.get("text", ""))
            elif part.get("type") == "image" and part.get("data"):
                images.append(part["data"])
            elif part.get("type") == "resource":
                r = part.get("resource") or {}
                texts.append(r.get("text") or f"[source: {r.get('uri', '')}]")
        if res.get("structuredContent") and not texts:
            texts.append(json.dumps(res["structuredContent"], ensure_ascii=False, indent=1))
        return ToolResult("\n".join(texts) or "(empty result)", images=images, is_error=bool(res.get("isError")))


def _valid_spec(spec: Any) -> bool:
    return isinstance(spec, dict) and isinstance(spec.get("name"), str) and bool(spec["name"].strip())


def _unique_name(name: str, taken: set[str]) -> str:
    """Two tools can end up with one name after _safe() and the 64-character cut ("a.b" and "a_b"); the later one
    used to replace the earlier one silently. Give it a numbered name instead."""
    out, n = name, 2
    while out in taken:
        suffix = f"_{n}"
        out, n = name[: 64 - len(suffix)] + suffix, n + 1
    taken.add(out)
    return out


def connect(name: str, spec: dict[str, Any], taken: set[str],
            idle_close: float | None = None) -> tuple[MCPServer, list[Tool]]:
    """Start one server from its config entry and make its tools; raises when it can't, with nothing left running.
    idle_close: the [resources] mcp_idle_close default (read from config when None); the entry's own wins."""
    srv: MCPServer | None = None
    try:
        if spec.get("url"):
            srv = _remote(name, spec)
        else:
            srv = MCPServer(name, spec["command"], spec.get("args"), spec.get("env"), float(spec.get("timeout", 60)))
        srv.trust_annotations = spec.get("trust_annotations") is True
        srv.idle_close = _idle_close(spec, idle_close)
        if srv.remote:
            srv.timeout, calls = min(20.0, srv.timeout), srv.timeout  # one that is down must not hold up the start
            srv.start()
            srv.timeout = calls
        else:
            srv.start()
        found = [t for t in srv.list_tools() if _valid_spec(t)]
        made: list[Tool] = [MCPTool(srv, t) for t in found]
    except BaseException:
        if srv is not None:
            srv.close()
        raise
    for t in made:
        t.name = _unique_name(t.name, taken)
    return srv, made


def _remote(name: str, spec: dict[str, Any]) -> MCPServer:
    from alice import mcp_login
    from alice.mcp_http import HttpMCPServer, check_url

    url = check_url(str(spec["url"]))
    headers = {str(k): os.path.expandvars(str(v)) for k, v in (spec.get("headers") or {}).items()}
    if not headers and url.startswith("https://api.githubcopilot.com/"):
        # GitHub's own server doesn't let programs register themselves; the key ALICE already has for GitHub opens it
        from alice.tools.github import github_token

        if key := github_token():
            headers["Authorization"] = f"Bearer {key}"
    timeout = float(spec.get("timeout", 60))
    if any(k.lower() == "authorization" for k in headers):
        return HttpMCPServer(name, url, headers=headers, timeout=timeout)

    def token() -> str:
        from alice.connect.oauth import OAuthError

        try:
            return mcp_login.token(name, url)
        except OAuthError as e:
            raise MCPError(str(e)) from e

    def renew(refused: str) -> str:
        from alice.connect.oauth import OAuthError

        try:
            return mcp_login.renew(name, url, refused)
        except OAuthError as e:
            raise MCPError(str(e)) from e

    return HttpMCPServer(name, url, token, renew, headers, timeout)


def _idle_close(spec: dict[str, Any], default: float | None) -> float:
    from alice.resources import idle_seconds

    if default is None:
        from alice.config import load_config

        try:
            default = idle_seconds(load_config(), "mcp_idle_close")
        except Exception:  # noqa: BLE001 - a broken config: the built-in default
            default = idle_seconds(None, "mcp_idle_close")
    try:
        own = float(spec["idle_close"]) if "idle_close" in spec else default
    except (TypeError, ValueError):
        own = default
    return max(0.0, own)


def load_mcp(config: Config, emit: Callable[[str], None] = lambda s: None) -> tuple[list[MCPServer], list[Tool]]:
    from alice.mcp_http import NeedsSignIn
    from alice.resources import idle_seconds

    servers: list[MCPServer] = []
    tools: list[Tool] = []
    taken: set[str] = set()
    idle = idle_seconds(config, "mcp_idle_close")
    entries = config.data.get("mcp", {}).get("servers") or {}
    for name, spec in entries.items():
        if not isinstance(spec, dict) or spec.get("enabled", True) is False or not (spec.get("command") or spec.get("url")):
            continue
        if other := _replaced_by(name, spec, entries):
            emit(Note(_("MCP '{name}' wasn't started: its key was replaced by the one of {other}, which has nearly the same name. "
                        "Remove {name} and add it again under another name.", name=name, other=other), "err"))
            continue
        try:
            srv, made = connect(name, spec, taken, idle)
        except NeedsSignIn:
            emit(Note(_("MCP '{name}' wants you to sign in: Settings → ALICE → Tools → MCP servers", name=name), "err"))
            continue
        except Exception as e:  # noqa: BLE001 - one broken server or setting must not stop ALICE from starting
            emit(Note(_("MCP '{name}' could not start: {e}", name=name, e=e), "err"))
            continue
        servers.append(srv)
        tools += made
        emit(_("MCP '{name}' connected: {n} tools", name=name, n=len(made)))
    return servers, tools


SERVER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")


def secret_env(name: str) -> str:
    """The start of the names that this server's tokens have in .env. Two servers can get the same one ("my-db" and "my_db"):
    see same_key."""
    return f"MCP_{re.sub(r'[^A-Za-z0-9]', '_', name).upper()}_"


def keys_of(spec: Any) -> set[str]:
    """The .env names that a server's entry reads."""
    tables = [spec.get(k) for k in ("env", "headers")] if isinstance(spec, dict) else []
    return {k for t in tables if isinstance(t, dict) for v in t.values() for k in re.findall(r"\$\{(\w+)\}", str(v))}


def same_key(name: str, spec: Any, servers: dict[str, Any]) -> str:
    """The server whose entry reads a token that is kept in .env for `name`; "" for none. Only one token fits under a
    name, so with two servers one of them would send the other's to its own address."""
    own = {k for k in keys_of(spec) if k.startswith(secret_env(name))}
    return next((n for n, s in servers.items() if n != name and own & keys_of(s)), "")


def _place(spec: Any) -> tuple[Any, ...]:
    return (spec.get("url"), spec.get("command"), spec.get("args")) if isinstance(spec, dict) else ()


def _replaced_by(name: str, spec: dict[str, Any], servers: dict[str, Any]) -> str:
    """The server added after this one whose token took the place of this one's (0.10.0 let that happen); "" for none."""
    names = list(servers)
    for n in names[names.index(name) + 1:]:
        both = {k for k in keys_of(spec) & keys_of(servers[n]) if k.startswith(secret_env(name)) and k.startswith(secret_env(n))}
        if both and _place(servers[n]) != _place(spec):
            return n
    return ""


def own_keys(name: str, servers: dict[str, Any]) -> set[str]:
    """The .env names that go when this server is removed: the tokens kept for it alone. One that a server added later reads
    too is that one's by now. One that only an earlier server reads must not stay: it would go to that one's address."""
    spec, names = servers[name], list(servers)
    kept = {k for n in names for k in keys_of(servers[n]) if n != name
            and (names.index(n) > names.index(name) or _place(servers[n]) == _place(spec))}
    return {k for k in keys_of(spec) if k.startswith(secret_env(name))} - kept


def tool_prefix(name: str) -> str:
    """The start of every tool name of this server (mcp__<server>__)."""
    return f"mcp__{_safe(name)}__"


def server_spec(name: str, command: str, args: Any, env: Any, secrets: dict[str, str] | None = None) -> dict[str, Any]:
    """A server entry from the Settings form (#1158), checked: args as a list of words, env as NAME=value lines.
    secrets: takes the tokens written among them, under the names they get in .env; without it a token is refused."""
    if not SERVER_NAME.match(name or ""):
        raise ValueError(_("the name must be letters, digits, - and _ (at most 40), e.g. 'github'"))
    command = (command or "").strip()
    if not command:
        raise ValueError(_("the command is empty"))
    if isinstance(args, str):
        import shlex

        try:
            windows = sys.platform == "win32"
            args = shlex.split(args, posix=not windows)
        except ValueError as e:
            raise ValueError(_("the arguments can't be read: {error}", error=e)) from e
        if windows:
            # posix=False keeps C:\Users\... as typed, and also the quotes around a quoted word: those go here
            args = [a[1:-1] if len(a) >= 2 and a[0] == a[-1] and a[0] in "\"'" else a for a in args]
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ValueError(_("the arguments must be words"))
    out: dict[str, Any] = {"command": command, "args": args}
    lines = env.splitlines() if isinstance(env, str) else []
    pairs = [line.strip().partition("=") for line in lines if line.strip()]
    bad = [k for k, sep, _v in pairs if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k.strip())]
    if bad:
        raise ValueError(_("each environment line is NAME=value: {line}", line=bad[0]))
    env_map = {k.strip(): v.strip() for k, _sep, v in pairs}
    # config.toml is plain text that people paste into issues: a token goes in .env and the line names it
    raw = [k for k, v in env_map.items() if _SECRET_NAME.search(k) and not re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", v)]
    if raw and secrets is not None:
        for k in raw:
            kept = secret_env(name) + k.upper()
            secrets[kept], env_map[k] = env_map[k], f"${{{kept}}}"
    elif raw:
        raise ValueError(_("{key} looks like a secret: put it in .env and write {key}=${{{key}}} here", key=raw[0]))
    if env_map:
        out["env"] = env_map
    return out


def remote_spec(name: str, url: str, key: str = "", secrets: dict[str, str] | None = None) -> dict[str, Any]:
    """An entry for a server reached by its address. key: for one without a sign-in page; it goes in .env."""
    from alice.mcp_http import check_url

    if not SERVER_NAME.match(name or ""):
        raise ValueError(_("the name must be letters, digits, - and _ (at most 40), e.g. 'github'"))
    try:
        out: dict[str, Any] = {"url": check_url(url)}
    except ValueError as e:
        raise ValueError(_("the address must start with https:// (http:// only for this computer)")) from e
    key = key.strip().removeprefix("Bearer ").strip()
    if re.search(r"\s", key):
        raise ValueError(_("the key has a space or a line break in it"))
    if key and secrets is not None:
        kept = secret_env(name) + "KEY"
        secrets[kept] = key
        out["headers"] = {"Authorization": f"Bearer ${{{kept}}}"}
    return out


def _toml_str(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)  # a JSON string is a valid TOML basic string


def save_server(name: str, spec: dict[str, Any], path: Any = None) -> None:
    """Add [mcp.servers.<name>] to config.toml. The rest of the file stays as it is, and nothing is written unless
    the result still reads as TOML with this server in it (an inline `servers = {...}` can't take a new table)."""
    import tomllib
    from pathlib import Path

    from alice.config import init_home

    if path is None:
        init_home()
    p = Path(path) if path is not None else alice_home() / "config.toml"
    text = p.read_text(encoding="utf-8-sig") if p.exists() else ""
    lines = [f"[mcp.servers.{name}]"]
    if spec.get("url"):
        lines.append(f"url = {_toml_str(spec['url'])}")
    else:
        lines += [f"command = {_toml_str(spec['command'])}", "args = [" + ", ".join(_toml_str(a) for a in spec["args"]) + "]"]
    for table in ("env", "headers"):
        if spec.get(table):
            lines.append(f"{table} = {{ " + ", ".join(f"{k} = {_toml_str(v)}" for k, v in spec[table].items()) + " }")
    new = text.rstrip() + ("\n\n" if text.strip() else "") + "\n".join(lines) + "\n"
    try:
        got = tomllib.loads(new)["mcp"]["servers"][name]
    except (tomllib.TOMLDecodeError, KeyError, TypeError) as e:
        raise ValueError(_("config.toml can't take it as it is: {error}", error=e)) from e
    if any(got.get(k) != spec.get(k) for k in ("command", "args", "url")):
        raise ValueError(_("config.toml can't take it as it is: {error}", error=name))
    tmp = p.with_suffix(".toml.tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(p)


def close_all(servers: list[MCPServer]) -> None:
    for s in servers:
        s.close()
