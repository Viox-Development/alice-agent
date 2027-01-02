"""Cloud chats (#1050, #1214 step 2): the account core's side of the phone chat API.

`alice server account <id>` serves its account's cloud chats here, next to its scheduled work, so a phone signed in
to the account can list, open, write to and follow its chats with every PC off. The account server
(alice/account/cloud_app.py) checks the device and the request and sends one command per connection over a private
listener in the account's home:

  Linux (the server): <home>/chat.sock, a Unix socket with mode 0600 in the 0700 account folder. Nothing else listens.
  Elsewhere (development on Windows, whose Python has no AF_UNIX): 127.0.0.1 on a random port; every command must
  carry the random key written next to it in <home>/chat.port (0600).

  -> {"op": ..., "account": ..., "sid": ..., ...}\n
  <- [status, body]\n            then, for "events", one JSON event per line; an empty line is a keepalive

A cloud chat is a real ALICE chat (alice.agent.Agent) on host "cloud". The model comes from the account's own
config.toml and .env in its home (provider sign-ins sync there later, #1050 step 9); with none set up, a message gets
a clear "no_model" error at once instead of hanging. It gets only the tools that don't need a PC
(alice/tools/placement.py), and until the cloud workspace (#1052, alice/workspace.py) confines files and commands,
only the few that touch neither (TOOLS_WITHOUT_WORKSPACE). Its messages are saved like a PC chat's (alice/session.py)
with host "cloud" and the account, so its history has the PC's shape.

Turns run one at a time per account, in the order they came. Every message carries a client_message_id: the same id
again (a phone retrying after a dropped connection) is acknowledged without a second turn. That ledger is SQLite in
the account's home; a turn that was running when the core stopped is marked interrupted, never run twice.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import queue
import secrets
import socket
import socketserver
import sqlite3
import sys
import threading
import time
import traceback
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from alice import clock, hosts
from alice import session as sess
from alice import traces
from alice import moves
from alice.account import cloud_app, cloud_memory, cloud_moves, egress
from alice.sync import connections
from alice.account.cloud_app import (
    KEEPALIVE,
    MAX_FRAME,
    MAX_REQUEST,
    MAX_TEXT,
    PORT_NAME,
    SID_RX,
    SOCKET_NAME,
    TIMEOUT,
    BadRequest,
    check_files,
    check_images,
    check_piece,
)
from alice.config import Config, alice_home

# Without the workspace a cloud chat's files and commands would run unconfined in the server's process, next to the
# other accounts' homes: until alice/workspace.py lands, a cloud chat gets only these (no files, shell, code, hooks,
# self-made tools or raw HTTP to arbitrary addresses).
TOOLS_WITHOUT_WORKSPACE = frozenset({"web_search", "todo_write"})
# A limited account's chats (hosts.is_limited: everyone who signed up by themselves) can look things up and read the
# files they are given, inside the workspace, but run no command, code or git and write nothing.
TOOLS_LIMITED = frozenset({"todo_write", "ask_user", "web_search", "web_fetch", "read_file", "list_dir", "glob", "grep"})
MAX_BYTES = 2_000_000_000  # what one account may keep in its folder on the server ([server] account_max_bytes)
FREE_BYTES = 2_000_000_000  # no message is taken while the server's disk has less than this left
SENDS_PER_HOUR = 300
SIZE_AGE = 60.0  # seconds a measured folder size is used again
ZONE_NAME = "time-zone"  # in the account's folder: the zone the person's page or phone last said
MODE = "auto"  # nobody is at the PC to answer a permission card; steps that would ask are refused (CloudUI)
MAX_LIVE = 8  # chats kept open in memory; others are loaded from their file when they get a message
MAX_STREAMS = 16  # event streams per account; one more ends the oldest
MAX_QUEUED = 32  # messages waiting per account
NO_MODEL = ("No AI model is set up for your cloud ALICE yet, so I couldn't answer this. Send it one from your PC: "
            "Settings, Cloud and phone, and tick the sign-ins and keys it may use. Then send the message again.")
INTERRUPTED = "This message was cut off when the server restarted; send it again."


def _digest(pictures: str) -> str:
    """What the ledger keeps of a finished message's pictures: enough to tell a retry from another message."""
    return pictures if len(pictures) <= 80 else "sha256:" + hashlib.sha256(pictures.encode()).hexdigest()


def account_max_bytes(root: Path) -> int:
    from alice.account import settings

    try:
        value = settings.table(root).get("account_max_bytes", MAX_BYTES)
    except ValueError:
        return MAX_BYTES
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else MAX_BYTES


def _files(raw: str) -> list[dict[str, str]]:
    try:
        return check_files(json.loads(raw or "[]"))
    except (ValueError, BadRequest):
        return []


def _shown(text: str, files: str) -> str:
    """A message as the chat shows it: the user's words and the names of its files."""
    from alice.app.attachments import _clean_name, display_with_files

    named = [{"name": _clean_name(f["name"])} for f in _files(files)]
    return display_with_files(text, named) if named else text


def _drop(files: list[dict[str, str]]) -> None:
    from alice.app import attachments

    for f in files:
        try:
            attachments.upload({"id": f["id"], "cancel": True})
        except attachments.UploadError:
            pass  # dropped already, or never arrived whole


def _addresses(host: str) -> list[Any]:
    """Every address host resolves to (an IP literal is itself); [] when it doesn't resolve."""
    try:
        return [egress.plain(host.strip("[]"))]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return []
    out = []
    for info in infos:
        try:
            out.append(egress.plain(str(info[4][0])))
        except ValueError:
            continue
    return out


def own_proxy_ports(home: Path | None) -> set[int]:
    """Ports of this account's own CLIProxyAPI on the server's loopback (accounts/<id>/cliproxy/config.yaml)."""
    import re

    if home is None:
        return set()
    try:
        text = (home / "cliproxy" / "config.yaml").read_text(encoding="utf-8")
    except OSError:
        return set()
    m = re.search(r"(?m)^port:\s*(\d{1,5})\s*$", text)
    return {int(m.group(1))} if m else set()


def provider_allowed(base_url: str, own_ports: set[int]) -> bool:
    """Can a cloud chat's model client call base_url? Only public addresses (https or http), or the account's own
    CLIProxyAPI on loopback. Cloud metadata (169.254.169.254), private networks, the server's other loopback services
    and names that don't resolve are refused, so an account's settings can't make the server call them. This check is
    for the settings; the connection itself is held to the same rule by alice/account/egress.py."""
    parts = urlsplit(base_url.strip())
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        return False
    addrs = _addresses(host)
    if not addrs:
        return False
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    if all(a.is_loopback for a in addrs):
        return port in own_ports
    return all(a.is_global and not a.is_multicast for a in addrs)


def workspace() -> Any:
    """alice.workspace (#1052) once it is merged, else None. (Another change is adding it; the import is guarded so
    this works before and after.)"""
    try:
        from alice import workspace as ws  # type: ignore[attr-defined]
    except ImportError:
        return None
    return ws if callable(getattr(ws, "chat_dir", None)) else None


def chat_folder(account: str, home: Path, sid: str) -> tuple[Path, bool]:
    """(the chat's working folder, whether it is a confined workspace). The folder is alice.workspace.chat_dir(account,
    chat_id) once that module exists (#1052). Until then, or on a host where its sandbox isn't set up, it is
    <account home>/workspace/<chat>: only a cwd, and the chat gets no tool that touches files or runs commands
    (TOOLS_WITHOUT_WORKSPACE), so nothing can leave it."""
    ws = workspace()
    if ws is not None:
        try:
            return Path(ws.chat_dir(account, sid)), True
        except Exception:  # noqa: BLE001 - no sandbox backend here: the chat goes on without file and shell tools
            _log()
    folder = home / "workspace" / sid
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder, False


# The helper's use stamp is written when an exec ends, a moment before the tool result (workspace_used) is: check a
# little early rather than miss a folder that was removed.
IDLE_MARGIN = 60


def folder_cleaned(account: str, sid: str, last_used: Any) -> int:
    """workspace_keep (seconds) when the chat's folder, last used by a tool at last_used, has been removed by the
    cleanup since (scripts/server/alice-ws gc); 0 when it is kept, was never used or the workspace can't say. The
    helper is asked only once the keep time may have passed."""
    ws = workspace()
    if ws is None or not isinstance(last_used, (int, float)) or not last_used:
        return 0
    try:
        idle = int(ws.settings().workspace_keep)
        if time.time() - float(last_used) <= idle - IDLE_MARGIN:
            return 0
        return 0 if ws.chat_kept(account, sid) else idle
    except Exception:  # noqa: BLE001 - no answer from the workspace: the turn goes on without the note
        _log()
        return 0


def cleaned_note(idle: int) -> str:
    """The model-facing note for a turn whose chat folder was removed while the chat stayed open (#1277)."""
    ws = workspace()
    words = ws.idle_words(idle) if ws is not None else f"{idle} seconds"
    return (f"workspace: this chat's folder was deleted after {words} without a command or file tool call, so the "
            "files, clones and build output from earlier in this chat are gone and the folder is empty; tell the user "
            "if their request depends on them")


def cloud_config(cfg: Config) -> Config:
    """The account's config as a cloud chat uses it: no BUDDY comments, reply suggestions or quick replies (each an
    extra model call), and no provider on the server's own loopback (the default ollama) unless the account's own
    config.toml names it."""
    data = copy.deepcopy(cfg.data)
    data["buddy"] = {**(data.get("buddy") or {}), "enabled": False}
    data["agent"] = {**(data.get("agent") or {}), "suggestions": False, "quick_replies": False}
    home = cfg.path.parent if cfg.path else None
    ports = own_proxy_ports(home)
    providers = data.get("providers") or {}
    if len(ports) == 1:
        # The account's own CLIProxyAPI (alice/cloud_proxy.py) listens on its own port, not the PC default 8317: the
        # cliproxy providers on loopback go there, also after the settings are read again (refresh_settings).
        port = next(iter(ports))
        for name, p in providers.items():
            if (name == "cliproxy" or name.startswith("cliproxy-")) and isinstance(p, dict):
                parts = urlsplit(str(p.get("base_url") or ""))
                if parts.hostname in ("127.0.0.1", "localhost", "::1"):
                    p["base_url"] = urlunsplit(("http", f"127.0.0.1:{port}", parts.path, "", ""))
    # Every provider with an address must point at the public internet or the account's own CLIProxyAPI, whoever named
    # it (the account's config.toml or the defaults); one without base_url uses its built-in public endpoint.
    data["providers"] = {name: p for name, p in providers.items()
                         if not isinstance(p, dict) or not p.get("base_url")
                         or provider_allowed(str(p["base_url"]), ports)}
    return Config(data, cfg.path)


def cloud_tools(cfg: Config) -> list[Any]:
    from alice.tools import all_tools

    tools = all_tools(cfg, host=hosts.CLOUD)  # the "anywhere" tools (alice/tools/placement.py)
    if workspace() is None:
        tools = [t for t in tools if t.name in TOOLS_WITHOUT_WORKSPACE]
    return tools


class CloudUI:
    """The agent's UI contract as events on the account's streams, in the shapes of the PC app's (AppUI)."""

    def __init__(self, hub: Chats, sid: str):
        self.hub, self.sid = hub, sid
        self.agent: Any = None

    def _pub(self, kind: str, **fields: Any) -> None:
        self.hub.publish(self.sid, kind, **fields)

    def stream_start(self) -> None:
        self._pub("stream_start")

    def stream_delta(self, text: str) -> None:
        self._pub("delta", text=text)

    def stream_reset(self) -> None:
        self._pub("stream_reset")

    def stream_end(self, text: str, source: str) -> None:
        self._pub("stream_end", text=text, source=source)

    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        self._pub("tool_start", id=call_id, name=name, summary=summary)

    def tool_end(self, call_id: str, name: str, result: Any) -> None:
        self._pub("tool_end", id=call_id, name=name, text=str(result.text)[:4000], is_error=bool(result.is_error))

    def ask_permission(self, name: str, summary: str, risk: str) -> str:
        self._pub("info", level="warn", text=f"{name}: this step needs your approval, and cloud chats can't ask for it "
                                             "yet, so it was skipped.")
        return "n"

    def info(self, msg: Any, level: str = "") -> None:
        self._pub("info", text=str(msg), level=level)


class CloudChat:
    """One cloud chat: its agent, saved to sessions/<sid>.json in the account's home after every step."""

    def __init__(self, hub: Chats, sid: str):
        from alice.agent import Agent
        from alice.hooks import Hooks
        from alice.permissions import Permissions
        from alice.providers.router import ChatRouter
        from alice.tools import ToolContext

        self.sid, self.account = sid, hub.account
        self.ui = CloudUI(hub, sid)
        self.router = ChatRouter(hub.router)
        extra = sess.load_extra(sid)
        # Asked before chat_folder(): opening the chat makes its folder again, so afterwards a removed folder can't be
        # told from a kept one.
        self.cleaned = folder_cleaned(hub.account, sid, extra.get("workspace_used"))
        self.opened = True
        self.deleted = False  # its turn may still be running: nothing of it is written again (save)
        folder, confined = chat_folder(hub.account, hub.home, sid)
        self.confined = confined
        self.limited = hub.limited()
        allowed = TOOLS_LIMITED if self.limited else None
        if not confined:
            allowed = TOOLS_WITHOUT_WORKSPACE
        tools = [t for t in hub.tools if allowed is None or t.name in allowed]
        linked = connections.cloud_tools(hub.linked) if confined else []  # what the user switched on for the cloud
        tools += linked
        self.remembers = cloud_memory.enabled(hub.cfg)  # every account's, whether it may run commands or not
        if self.remembers:
            tools.append(cloud_memory.CloudMemory())
        self.ctx = ToolContext(cwd=folder, config=hub.cfg, router=self.router, decider=hub.decider, emit=self.ui.info)
        self.ctx.state["session_id"] = sid
        if self.remembers:
            self.ctx.state["tool_groups"] = {cloud_memory.NAME}  # sent whole with every request, as the memory is on a computer
        if linked:
            self.ctx.state.setdefault("tool_groups", set()).update(t.name for t in linked)
        if confined and isinstance(extra.get("workspace_used"), (int, float)):
            self.ctx.state["workspace_used"] = extra["workspace_used"]
        # Always the cloud mode: a mode saved in the chat file (synced or edited) never loosens what the server runs.
        self.agent = Agent(hub.cfg, self.router, tools, self.ctx, Permissions(MODE), self.ui, hub.decider)
        self.agent.hooks = Hooks([], folder)  # the account's config.toml can't make the server run shell hooks
        self.ui.agent = self.agent
        loaded = sess.load(sid) if (sess.sessions_dir() / f"{sid}.json").is_file() else None
        if loaded:
            self.agent.messages = self.agent.messages[:1] + loaded[1]
            self.router.restore(extra.get("settings"))
            self.agent.import_stats(extra)
        hub.apply_model(sid, self.router)
        self.said: tuple[str, str] | None = None  # a message with files: (what the model is asked, what the chat shows)
        self.before: dict[str, Any] | None = None  # the last message before it: the same words again are not this one
        self.started = float(extra.get("started") or time.time())
        self.agent.on_step = self.save

    def name_files(self) -> None:
        """The running message shows the names of its files. The agent adds the message without them, so this runs before
        the chat is read or saved, from whichever thread comes first."""
        said = self.said
        if said is None:
            return
        for m in reversed(list(self.agent.messages)):
            if m.get("role") == "user" and not m.get("_image") and not m.get("_steer"):
                shown = m.get("_display") or m.get("content")
                if isinstance(shown, str) and shown.startswith(said[0]) and m is not self.before:
                    m["_display"], self.said = said[1], None
                break

    def save(self) -> None:
        self.name_files()
        sess.at_rest(self.sid)
        with sess._save_lock:  # so a delete can't fall between the look and the write
            if self.deleted:  # its turn ended after the delete: the file must not come back
                return
            sess.save(self.sid, self.agent.messages, self.ctx.cwd,
                      {**self.agent.export_stats(), "started": self.started, "settings": self.router.export(),
                       "permission_mode": self.agent.permissions.mode,
                       "workspace_used": self.ctx.state.get("workspace_used")}, account=self.account)
        if said := sess.rescued(self.sid):
            self.ui.info(said)

    def bring_notes(self) -> None:
        """With the first message after the chat was opened, the model gets what ALICE remembers of the person."""
        if not self.remembers:
            return
        self.remembers = False
        try:
            self.ctx.state.setdefault("bg_notes", []).append(cloud_memory.opening())
        except Exception:  # noqa: BLE001 - the memory never stops a chat
            _log()

    def check_folder(self) -> None:
        """At the start of a turn: if the idle cleanup removed this chat's folder since its last tool call, the model
        is told with the user's message (bg_notes), so it doesn't build on files that are gone (#1277)."""
        if not self.confined:
            return
        if self.opened:  # just opened: checked before the folder was made again
            self.opened, idle = False, self.cleaned
        else:
            idle = folder_cleaned(self.account, self.sid, self.ctx.state.get("workspace_used"))
        if not idle:
            return
        self.ctx.state.pop("workspace_used", None)  # told once; the next tool call starts a new folder's clock
        self.ctx.state.pop("workspace_reads", None)  # what was read before belongs to files that are gone
        self.ctx.state.setdefault("bg_notes", []).append(cleaned_note(idle))

    def close(self) -> None:
        from alice.tools import cleanup

        try:
            cleanup(self.ctx)
        except Exception:  # noqa: BLE001 - closing must not fail
            pass


class Chats:
    """An account's cloud chats: the message ledger, the chats open in memory, the event streams and the worker that
    runs the turns."""

    def __init__(self, account: str, home: Path, cfg: Config, provider_factory: Any = None):
        self.account, self.home = account, home
        self.provider_factory = provider_factory
        self._env_keys: set[str] = set()  # names this process took from the account's .env
        self._settings_sig = self._settings_stamp()
        self._apply_env()
        self._build(cfg)
        self._apply_zone()
        self.key = ""  # the loopback listener's key (cloud_app.UNIX false); empty for the Unix socket
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.closing = False
        self.live: OrderedDict[str, CloudChat] = OrderedDict()
        self.subs: dict[queue.Queue, str] = {}
        self.active: tuple[str, str, CloudChat] | None = None  # (sid, client_message_id, chat) of the running turn
        self.stopped: set[str] = set()  # client_message_ids whose turn was stopped
        self._skip = 0  # a job's result that couldn't be written waits for the next start
        self._look = False  # the settings changed while no message was waiting
        self._size = (0.0, 0)  # (when, bytes) of the account's folder
        self.db = sqlite3.connect(home / "cloud-chats.sqlite3", check_same_thread=False)
        freed = False
        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, created REAL NOT NULL, updated REAL NOT NULL,
                                                  title TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS turns (mid TEXT PRIMARY KEY, sid TEXT NOT NULL, text TEXT NOT NULL,
                                                  state TEXT NOT NULL, created REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS turns_sid ON turns(sid);
                CREATE TABLE IF NOT EXISTS deleted_sends (created REAL NOT NULL);  -- they still count for the hour
                CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY, sid TEXT NOT NULL, text TEXT NOT NULL,
                                                    quiet INTEGER NOT NULL);
                UPDATE turns SET state = 'interrupted' WHERE state = 'running';
            """)
            if "images" not in {r[1] for r in self.db.execute("PRAGMA table_info(turns)")}:
                # a message's pictures (#1514), as a JSON list of data URLs; a ledger from before has none
                self.db.execute("ALTER TABLE turns ADD COLUMN images TEXT NOT NULL DEFAULT '[]'")
            if "files" not in {r[1] for r in self.db.execute("PRAGMA table_info(turns)")}:
                # and its files (#1725), as a JSON list of {id, name}
                self.db.execute("ALTER TABLE turns ADD COLUMN files TEXT NOT NULL DEFAULT '[]'")
            if "model" not in {r[1] for r in self.db.execute("PRAGMA table_info(chats)")}:
                # the model picked in a chat: NULL never picked, '' the account's default, else provider:model
                self.db.execute("ALTER TABLE chats ADD COLUMN model TEXT")
            # Pictures of turns that are over, kept by an ALICE from before: only their digest is of use now.
            for row, pictures in self.db.execute("SELECT rowid, images FROM turns WHERE length(images) > 80 AND state NOT "
                                                 "IN ('queued', 'running')").fetchall():
                self.db.execute("UPDATE turns SET images = ? WHERE rowid = ?", (_digest(pictures), row))
                freed = True
        if freed:
            self.db.execute("VACUUM")
        self.worker = threading.Thread(target=self._work, daemon=True, name="cloud-chat")
        self.worker.start()
        self.wake.set()  # messages queued before a restart run now

    # ------------------------------------------------------------------------------------------------- plumbing
    def close(self) -> None:
        with self.lock:
            self.closing = True
            active = self.active
            self.wake.set()
        if active is not None:
            active[2].agent.stop()
        self.worker.join(timeout=10)
        with self.lock:
            for chat in self.live.values():
                chat.close()
            self.live.clear()
            self.db.close()

    def publish(self, sid: str, kind: str, **fields: Any) -> None:
        event = {"type": kind, "sid": sid, **fields}
        with self.lock:
            for q, want in list(self.subs.items()):
                if want and want != sid:
                    continue
                try:
                    q.put_nowait(event)
                except queue.Full:
                    del self.subs[q]  # a stream that can't keep up ends (the phone reconnects and reloads), no gaps

    def limited(self) -> bool:
        try:
            return hosts.is_limited(self.account, self.home.parent.parent)
        except ValueError:
            return False

    def _room(self) -> str:
        """Why no new message or file can be taken now, or "". An account can't fill the disk it shares with the
        others."""
        import shutil

        from alice.cloud import folder_size

        now = time.monotonic()
        if not self._size[0] or now - self._size[0] > SIZE_AGE:
            self._size = (now, folder_size(self.home))
        if self._size[1] > account_max_bytes(self.home.parent.parent):
            return "Your cloud ALICE is full. Delete old cloud chats to make room."
        try:
            free = shutil.disk_usage(self.home).free
        except OSError:
            return ""
        return "The server is full right now. Your chats are safe; try again later." if free < FREE_BYTES else ""

    def _known(self, sid: str) -> bool:
        return self.db.execute("SELECT 1 FROM chats WHERE id = ?", (sid,)).fetchone() is not None

    def _create(self) -> str:
        """A new chat; the newest one is reused while it is still empty, so "new chat" pressed again and again (or a
        client in a loop) can't fill the account's disk with empty chats."""
        empty = next((r for r in self.db.execute(
            "SELECT id FROM chats c WHERE NOT EXISTS (SELECT 1 FROM turns t WHERE t.sid = c.id) ORDER BY created DESC")
            if not moves.marks(r[0])["moved_from"]), None)  # a chat that came from a PC isn't empty (#1055)
        if empty is not None:
            with self.db:  # a new chat begins with the account's default model
                self.db.execute("UPDATE chats SET model = NULL WHERE id = ?", (empty[0],))
            return empty[0]
        sid = sess.new_session_id()
        self._keep(sid, "")
        return sid

    def _keep(self, sid: str, title: str) -> None:
        now = time.time()
        with self.db:
            self.db.execute("INSERT INTO chats (id, created, updated, title) VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE "
                            "SET updated = excluded.updated, title = excluded.title", (sid, now, now, title))

    def _turns(self, sid: str) -> int:
        """The number of the chat's last message, 0 for none: it changes when something is written."""
        return self.db.execute("SELECT coalesce(max(rowid), 0) FROM turns WHERE sid = ?", (sid,)).fetchone()[0]

    def _latest(self) -> str:
        """The chat most recently written to; a new one when there is none (so the phone always has a chat open)."""
        rows = self.db.execute("SELECT id FROM chats ORDER BY updated DESC, created DESC").fetchall()
        return next((r[0] for r in rows if not moves.marks(r[0])["moved_to"]), None) or self._create()

    def _running(self) -> list[str]:
        rows = self.db.execute("SELECT DISTINCT sid FROM turns WHERE state IN ('queued', 'running')").fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------------------------------------------- the ops
    def _apply_zone(self) -> None:
        """This core is one account's process, so its local time is that person's: chats and schedules alike. Without a
        zone, or with one this machine doesn't know, it stays the server's."""
        try:
            name = (self.home / ZONE_NAME).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            return
        clock.apply(name)

    def here(self, name: Any) -> tuple[int, Any]:
        zone = clock.check(name)
        if not zone:
            return 400, {"ok": False, "error": "Unknown time zone.", "code": "bad_request"}
        path = self.home / ZONE_NAME
        with self.lock:
            try:
                old = path.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                old = ""
            if old != zone:
                _write_private(path, zone)
                clock.apply(zone)
        return 200, {"ok": True, "time_zone": zone}

    def request(self, args: dict[str, Any], events: queue.Queue | None = None) -> tuple[int, Any]:
        """One command from the account server. The account was checked there; it is checked again here."""
        op, sid = args.get("op"), args.get("sid") or ""
        if args.get("account") != self.account:
            return 403, {"ok": False, "error": "Wrong account.", "code": "wrong_account"}
        if not isinstance(sid, str) or (sid and not SID_RX.fullmatch(sid)):
            return 400, {"ok": False, "error": "Bad chat id.", "code": "bad_request"}
        if op == "hello":
            from alice.app.server import hello

            return 200, {**hello(), "host": hosts.CLOUD, "account": self.account,
                         "capabilities": ["chat", "events", "client_message_id", "files", "models"]}
        if op == "sessions":
            return 200, self.sessions()
        if op == "here":
            return self.here(args.get("time_zone"))
        if op == "upload":
            return self.upload(args.get("upload"))
        if op == "session/delete":
            if not sid:
                return 400, {"ok": False, "error": "Bad chat id.", "code": "bad_request"}
            self.delete(sid)
            return 200, {"ok": True}
        if op == "move/in":
            return cloud_moves.take_in(self, str(args.get("file") or ""))
        with self.lock:
            if op == "new":
                sid = self._create()
            elif not sid and op in ("state", "history", "events", "models"):
                sid = self._latest()
            elif sid and not self._known(sid):
                return 404, {"ok": False, "error": "No such chat.", "code": "no_chat"}
        if op == "new":
            return 200, {"ok": True, **self.status(sid), "sid": sid}
        if op == "state":
            if self._settings_stamp() != self._settings_sig:
                self._look = True  # a sign-in or key arrived: the worker reads it, so the next look says the truth
                self.wake.set()
            return 200, self.status(sid)
        if op == "history":
            return 200, self.history(sid, bool(args.get("brief")))
        if op == "resume":
            return 200, {"ok": True, "error": None, "sid": sid, "history": self.history(sid, True), **self.status(sid)}
        if op == "move/out" and sid:
            return cloud_moves.give_out(self, sid)
        if op == "move/done" and sid:
            to = moves.place(args.get("to"))
            if to is None or not hosts.is_pc(to["host"]) or type(args.get("rev")) is not int:
                return 400, {"ok": False, "error": "Bad move.", "code": "bad_request"}
            return cloud_moves.gone(self, sid, to, args["rev"])
        if op == "models":
            return 200, self.models(sid)
        if op == "model":
            return self.pick_model(sid, args.get("ref"))
        if op == "stop":
            self.stop(sid)
            return 200, {"ok": True}
        if op == "send":
            text, mid = args.get("text"), args.get("client_message_id")
            try:
                images = check_images(args.get("images", []))  # checked again: the core trusts no caller
                files = check_files(args.get("files", []))
            except BadRequest:
                images, files = None, []
            if not isinstance(text, str) or not (text.strip() or files) or len(text.encode("utf-8", "replace")) > MAX_TEXT \
                    or not isinstance(mid, str) or len(mid) != 36 or images is None:
                return 400, {"ok": False, "error": "Bad message.", "code": "bad_request"}
            return self.send(sid, text, mid, images, files)
        if op == "events" and events is not None:
            return self.subscribe(sid if args.get("sid") else "", sid, events)
        return 404, {"ok": False, "error": "Not found.", "code": "not_found"}

    def sessions(self) -> list[dict[str, Any]]:
        meta = sess.load_meta()
        with self.lock:
            rows = self.db.execute(
                "SELECT c.id, c.title, c.updated, EXISTS (SELECT 1 FROM turns t WHERE t.sid = c.id) FROM chats c "
                "ORDER BY c.updated DESC LIMIT 100").fetchall()
        out = []
        for sid, title, updated, used in rows:
            m = meta.get(sid) or {}
            if not used and not m.get("moved_from"):
                continue  # still empty
            out.append({"id": sid, "title": m.get("title") or m.get("auto_title") or title, "updated": updated,
                        "cwd": "cloud", "pinned": bool(m.get("pinned")), "host": hosts.CLOUD,
                        "moved_to": moves.place(m.get("moved_to")), "moved_from": moves.place(m.get("moved_from"))})
        return out

    def _router_for(self, sid: str) -> Any:
        from alice.providers.router import ChatRouter

        chat = self.live.get(sid)
        if chat is not None:
            return chat.router, chat
        router = ChatRouter(self.router)
        router.restore(sess.load_extra(sid).get("settings"))
        self.apply_model(sid, router)
        return router, None

    # The chat's model -------------------------------------------------------------------------------------------
    def apply_model(self, sid: str, router: Any) -> None:
        """What was picked in this chat, over what its file says."""
        with self.lock:
            row = self.db.execute("SELECT model FROM chats WHERE id = ?", (sid,)).fetchone()
        if row is None or row[0] is None:
            return
        default = self.router.role_overrides.get("brain")
        if row[0]:
            router.role_overrides["brain"] = [row[0]]
        elif default:
            router.role_overrides["brain"] = list(default)
        else:
            router.role_overrides.pop("brain", None)

    def _offered(self) -> list[dict[str, Any]]:
        """The models that can answer this account's cloud chats: what its keys and sign-ins here have, without the ones
        its person has hidden."""
        out = []
        for p in self.router.catalog_view():
            rows = [{"ref": m["ref"], "model": m["model"], "ok": bool(m["ok"]), "status": "" if m["ok"] else str(m["status"]),
                     "main": m.get("main") is not False}
                    for m in p["models"] if not m["hidden"] and not m.get("twin") and m.get("chat") is not False
                    and not m["retired"]
                    and (m["ok"] or self.router.available(m["ref"])[1].startswith("cooling down"))]  # rests: soon back
            if p["enabled"] and not p["hidden"] and rows:
                out.append({"name": p["name"], "label": str(p.get("label") or ""), "models": rows})
        return out

    def models(self, sid: str) -> dict[str, Any]:
        """What the model menu of a cloud chat shows. picked: "" is the account's default."""
        router, _chat = self._router_for(sid)
        with self.lock:
            row = self.db.execute("SELECT model FROM chats WHERE id = ?", (sid,)).fetchone()
        own, default = (router.role_overrides.get("brain") or [""])[0], self.router.model_for("brain") or ""
        picked = row[0] if row is not None and row[0] is not None else own
        if picked and picked in (self.router.role_overrides.get("brain") or []) and (row is None or row[0] is None):
            picked = ""  # nobody picked it here: it came with the account
        return {"ok": True, "sid": sid, "picked": picked, "default": default, "providers": self._offered()}

    def pick_model(self, sid: str, ref: Any) -> tuple[int, Any]:
        if not isinstance(ref, str) or (ref and ref not in {m["ref"] for p in self._offered() for m in p["models"]}):
            return 400, {"ok": False, "error": "That model isn't one your cloud chats can use now.", "code": "no_such_model"}
        with self.lock, self.db:
            self.db.execute("UPDATE chats SET model = ? WHERE id = ?", (ref, sid))
            chat = self.live.get(sid)
        if chat is not None:
            self.apply_model(sid, chat.router)
        state = self.status(sid)
        self.publish(sid, "status", **state)
        return 200, {"ok": True, **state, "sid": sid}

    def status(self, sid: str) -> dict[str, Any]:
        """The chat's state in the shape of the PC's /api/state (the fields the phone reads)."""
        from alice import __version__
        from alice.i18n import language

        router, chat = self._router_for(sid)
        try:
            ref = router.model_for("brain")
            window = router.context_limit(ref) if ref else 0
        except Exception:  # noqa: BLE001 - a broken model setting shows as "no model"
            ref, window = "", 0
        with self.lock:
            running = self._running()
        agent = chat.agent if chat is not None else None
        return {"host": hosts.CLOUD, "account": self.account, "main": "", "version": __version__,
                "mode": agent.permissions.mode if agent else MODE, "ctx_tokens": agent.context_tokens() if agent else 0,
                "ctx_limit": agent.compact_at if agent else 0, "cwd": "cloud", "branch": "",
                "busy": sid in running, "session": sid, **moves.marks(sid), "started": chat.started if chat else 0, "running": running,
                "pending": [], "model": ref, "served_model": router.last_ref.get("brain") or "", "ctx_window": window,
                "brain_chain": [], "brain_pinned": "brain" in router.role_overrides, "model_menu": True, "model_ready": bool(ref),
                "thinking": router.thinking_level("brain"), "ultracode": False,
                "stats": agent.stats_view() if agent else {}, "user": "", "checkpoints": [], "team": None,
                "update": None, "update_mode": "", "language": language(), "default_model": "", "default_mode": MODE}

    def history(self, sid: str, brief: bool) -> list[dict[str, Any]]:
        from alice.app.server import display_history

        chat = self.live.get(sid)
        if chat is not None:
            chat.name_files()
            messages, tools = list(chat.agent.messages), chat.agent.tools
        else:
            try:
                loaded = sess.load(sid) if (sess.sessions_dir() / f"{sid}.json").is_file() else None
            except sess.ChatClosed as e:
                return [{"type": "info", "text": str(e)}]
            messages = [{"role": "system", "content": ""}, *(loaded[1] if loaded else [])]
            tools = {t.name: t for t in [*self.tools, *connections.cloud_tools(self.linked)]}
        items = display_history(messages, tools, sess.load_archive(sid))
        if brief:  # as the PC's brief: tool calls without their results
            items = [{k: v for k, v in it.items() if k != "text"} if it.get("type") == "tool" else it for it in items]
        with self.lock:
            rows = self.db.execute("SELECT mid, text, state, files FROM turns WHERE sid = ? AND state IN "
                                   "('queued', 'running', 'interrupted') ORDER BY rowid", (sid,)).fetchall()
        for mid, text, state, given in rows:
            text = _shown(text, given)
            if state == "queued":
                items.append({"type": "user", "text": text, "mi": None, "client_message_id": mid, "queued": True})
            elif state == "running":  # its message is in the chat once the agent has taken it
                last = next((i for i in reversed(items) if i.get("type") == "user"), None)
                if last is None or last.get("text") != text:
                    items.append({"type": "user", "text": text, "mi": None, "client_message_id": mid})
            else:
                items.append({"type": "user", "text": text, "mi": None, "client_message_id": mid})
                items.append({"type": "info", "level": "warn", "text": INTERRUPTED, "client_message_id": mid})
        return items

    def upload(self, data: Any) -> tuple[int, Any]:
        """A piece of a file for one of the account's next messages. It waits in the account's folder, unread, until its
        message runs."""
        from alice.app import attachments

        full = self._room()
        if full and not (isinstance(data, dict) and data.get("cancel")):
            return 507, {"ok": False, "error": full, "code": "full"}
        try:
            return 200, {"ok": True, **attachments.upload(check_piece(data if isinstance(data, dict) else {}))}
        except BadRequest as e:
            return 400, {"ok": False, "error": str(e), "code": "bad_request"}
        except attachments.UploadError as e:
            return e.code, {"ok": False, "error": str(e), "code": "upload", **e.more}

    def send(self, sid: str, text: str, mid: str, images: list[str] | None = None,
             files: list[dict[str, str]] | None = None) -> tuple[int, Any]:
        from alice.app import attachments

        ok = {"ok": True, "error": None, "sid": sid, "client_message_id": mid}
        pictures = json.dumps(list(images or []))
        given = json.dumps(list(files or []))
        full = self._room()
        with self.lock, self.db:
            old = self.db.execute("SELECT sid, text, images, files FROM turns WHERE mid = ?", (mid,)).fetchone()
            if old is not None:
                if (old[0], old[1], old[3]) != (sid, text, given) or old[2] not in (pictures, _digest(pictures)):
                    return 409, {"ok": False, "error": "That client_message_id was already used for another message.",
                                 "code": "id_reused"}
                return 200, {**ok, "duplicate": True}
            moved = cloud_moves.refusal(sid)
            if moved:
                return moved
            if full:
                return 507, {"ok": False, "error": full, "code": "full"}
            if self.db.execute("SELECT (SELECT count(*) FROM turns WHERE created > ?1) + "
                               "(SELECT count(*) FROM deleted_sends WHERE created > ?1)",
                               (time.time() - 3600,)).fetchone()[0] >= SENDS_PER_HOUR:
                return 429, {"ok": False, "error": "Too many messages in an hour; try again a little later.",
                             "code": "too_many"}
            if self.db.execute("SELECT count(*) FROM turns WHERE state = 'queued'").fetchone()[0] >= MAX_QUEUED:
                return 429, {"ok": False, "error": "Too many messages are waiting; try again when ALICE is done.",
                             "code": "queue_full"}
            _found, bad = attachments.clean_files(files)
            if bad:
                return 409, {"ok": False, "error": bad, "code": "file_gone"}
            now, shown = time.time(), _shown(text, given)
            self.db.execute("INSERT INTO turns (mid, sid, text, state, created, images, files) "
                            "VALUES (?, ?, ?, 'queued', ?, ?, ?)", (mid, sid, text, now, pictures, given))
            self.db.execute("UPDATE chats SET updated = ?, title = CASE WHEN title = '' THEN ? ELSE title END "
                            "WHERE id = ?", (now, " ".join((text or shown).split())[:70], sid))
        # Only a message that is safely in the ledger is shown and acknowledged.
        self.publish(sid, "user", text=shown, mi=None, images=list(images or []), client_message_id=mid)
        self.publish(sid, "busy", value=True)
        self.wake.set()
        return 200, {**ok, "duplicate": False}

    # Scheduled jobs ----------------------------------------------------------------------------------------------
    def report(self, sid: str, text: str, quiet: bool = False) -> None:
        """What a scheduled job of this chat came to (alice/core/service.py). The worker writes it into the chat, between
        turns; until then it is in the ledger. A chat that was deleted gets nothing."""
        if not SID_RX.fullmatch(sid):
            return
        with self.lock, self.db:
            if self._known(sid):
                self.db.execute("INSERT INTO reports (sid, text, quiet) VALUES (?, ?, ?)", (sid, text, int(quiet)))
        self.wake.set()

    def _write_report(self, n: int, sid: str, text: str, quiet: int) -> None:
        with self.lock:
            if not self._known(sid):  # deleted since the worker took it: its rows went with it
                return
        try:
            chat = self._chat(sid)
            with self.lock:
                gone = not self._known(sid)
            if gone:  # deleted while it was being opened
                self.delete(sid)
                return
            # Shown, never sent to a model (_display_only): the job may have read web pages, and this chat didn't.
            chat.agent.messages.append({"role": "assistant", "content": text, "_notice": True, "_display_only": True})
            chat.save()
        except Exception:  # noqa: BLE001 - the chats go on; it stays in the ledger
            _log()
            self._skip = n
            return
        with self.lock, self.db:
            if not self._known(sid):
                return
            self.db.execute("DELETE FROM reports WHERE id = ?", (n,))
            self.db.execute("UPDATE chats SET updated = ? WHERE id = ?", (time.time(), sid))
        if not quiet:  # the events of a reply: an open chat shows it, and the phone app notifies when it isn't in front
            self.publish(sid, "stream_start")
            self.publish(sid, "delta", text=text)
            self.publish(sid, "stream_end", text=text, source="")
            self.publish(sid, "turn_done", client_message_id="", outcome="done")

    def stop(self, sid: str) -> None:
        """Stop the chat's running turn and drop its waiting messages; no sid: everything of the account."""
        with self.lock, self.db:
            dropped = self.db.execute(
                "SELECT mid, sid, files FROM turns WHERE state = 'queued' AND (sid = ? OR ? = '')", (sid, sid)).fetchall()
            for row, pictures in self.db.execute("SELECT rowid, images FROM turns WHERE state = 'queued' AND "
                                                 "(sid = ? OR ? = '')", (sid, sid)).fetchall():
                self.db.execute("UPDATE turns SET state = 'stopped', images = ? WHERE rowid = ?", (_digest(pictures), row))
            active = self.active if self.active and (not sid or self.active[0] == sid) else None
            self.stopped.update(r[0] for r in self.db.execute(
                "SELECT mid FROM turns WHERE state = 'running' AND (sid = ? OR ? = '')", (sid, sid)))
            running = self._running()
        if active is not None:
            active[2].agent.stop()
        for _mid, _chat, files in dropped:  # it never runs: its files don't wait on the server any longer
            _drop(_files(files))
        for mid, chat, _given in dropped:
            self.publish(chat, "turn_done", client_message_id=mid, outcome="stopped")
        for chat in {c for _m, c, _f in dropped} | ({sid} if sid else set()):
            if chat not in running:
                self.publish(chat, "busy", value=False)

    def delete(self, sid: str) -> None:
        """Delete a chat (the phone's long press, #1277): its turn stops, its rows, file, archive and title go, and its
        workspace folder is released, so the next cleanup removes it instead of keeping it for workspace_keep. A chat
        that doesn't exist (deleted twice) is fine."""
        self.stop(sid)
        with self.lock:
            chat = self.live.pop(sid, None)
            given = [r[0] for r in self.db.execute("SELECT files FROM turns WHERE sid = ?", (sid,))]
            with self.db:
                hour = time.time() - 3600
                self.db.execute("DELETE FROM deleted_sends WHERE created <= ?", (hour,))
                self.db.execute("INSERT INTO deleted_sends SELECT created FROM turns WHERE sid = ? AND created > ?",
                                (sid, hour))
                self.db.execute("DELETE FROM turns WHERE sid = ?", (sid,))
                self.db.execute("DELETE FROM reports WHERE sid = ?", (sid,))
                self.db.execute("DELETE FROM chats WHERE id = ?", (sid,))
        for files in given:  # what a message that never ran left waiting
            _drop(_files(files))
        if chat is not None:
            with sess._save_lock:
                chat.deleted = True
            chat.close()
        f = sess.sessions_dir() / f"{sid}.json"
        if f.parent == sess.sessions_dir():
            f.unlink(missing_ok=True)
            sess.archive_path(sid).unlink(missing_ok=True)
            sess.checkpoints_path(sid).unlink(missing_ok=True)
            sess.delete_pictures(sid)
            sess.delete_copies(sid)
            sess.forget_name(sid)
            traces.delete(sid)
        try:
            sess.set_meta(sid, title="", pinned=False, auto_title="", moved_to=None, moved_from=None)
        except Exception:  # noqa: BLE001 - a broken title file never keeps the chat
            _log()
        ws = workspace()
        if ws is not None:
            try:
                ws.release(self.account, sid)
            except Exception:  # noqa: BLE001 - no sandbox here: the folder goes with the keep time instead
                _log()

    def subscribe(self, want: str, sid: str, events: queue.Queue) -> tuple[int, Any]:
        """An event stream: want = the one chat it follows, "" for all of the account's chats (as the PC's)."""
        status = {"type": "status", **self.status(sid)}
        with self.lock:
            # A phone that changed networks leaves its stream behind, and the server only learns that when the connection
            # times out, up to a quarter of an hour later. The new stream is the one somebody listens to.
            while len(self.subs) >= MAX_STREAMS:
                del self.subs[next(iter(self.subs))]  # its own thread ends it at its next sign of life
            self.subs[events] = want
            events.put_nowait(status)
        return 200, {"ok": True}

    # ------------------------------------------------------------------------------------------------- the turns
    def _chat(self, sid: str) -> CloudChat:
        with self.lock:
            chat = self.live.get(sid)
            if chat is not None:
                self.live.move_to_end(sid)
                return chat
        chat = CloudChat(self, sid)
        with self.lock:
            chat = self.live.setdefault(sid, chat)
            self.live.move_to_end(sid)
            for old in list(self.live)[:-MAX_LIVE]:
                if not (self.active and self.active[0] == old):
                    self.live.pop(old).close()
        return chat

    def _work(self) -> None:
        while True:
            self.wake.wait()
            with self.lock:
                if self.closing:
                    return
                row = self.db.execute("SELECT rowid, mid, sid, text, images, files FROM turns WHERE state = 'queued' "
                                      "ORDER BY rowid LIMIT 1").fetchone()
                report = None if row is not None else self.db.execute(
                    "SELECT id, sid, text, quiet FROM reports WHERE id > ? ORDER BY id LIMIT 1", (self._skip,)).fetchone()
                if row is None and report is None:
                    self.wake.clear()
                    look, self._look = self._look, False
                    if not look:
                        continue
                elif row is not None:
                    with self.db:
                        self.db.execute("UPDATE turns SET state = 'running' WHERE rowid = ?", (row[0],))
            if report is not None:
                self._write_report(*report)
                continue
            if row is None:
                self.refresh_settings()
                continue
            n, mid, sid, text, pictures, given = row
            try:
                images = [str(i) for i in json.loads(pictures or "[]")]
            except ValueError:
                images = []
            try:
                outcome = self._turn(mid, sid, text, images, _files(given))
            except Exception:  # noqa: BLE001 - there is one worker: what breaks a turn must not end it
                _log()
                outcome = "error"
                self.publish(sid, "error", code="internal", text="Something went wrong in this turn on the server.")
            _drop(_files(given))
            with self.lock:
                if self.closing:
                    return  # the core is stopping: the turn stays "running", so it is marked interrupted next start
                with self.db:
                    # The pictures are in the chat's own file now; the ledger only needs to know them again.
                    self.db.execute("UPDATE turns SET state = ?, images = ? WHERE rowid = ?",
                                    (outcome, _digest(pictures), n))
                self.active = None
                self.stopped.discard(mid)
                more = sid in self._running()
            self.publish(sid, "turn_done", client_message_id=mid, outcome=outcome)
            if not more:
                self.publish(sid, "busy", value=False)

    # Settings ----------------------------------------------------------------------------------------------------
    # The account's config.toml and .env change while the core runs: the account sync writes provider keys and logins
    # there (alice/sync/logins.py). Before each turn, a change is picked up, so a key put in the vault on the PC works
    # in the next cloud message without restarting the core.

    def _settings_stamp(self) -> tuple:
        out = []
        for name in ("config.toml", ".env"):
            try:
                st = (self.home / name).stat()
                out.append((name, st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((name, 0, 0))
        out.append(("connections", *connections.stamp(self.home)))
        return tuple(out)

    def _apply_env(self) -> None:
        """Put the account's .env into this process's environment: new and changed values win over the old ones,
        and a key that was removed from the file is removed here too. (The process belongs to this account only.)"""
        values: dict[str, str] = {}
        try:
            text = (self.home / ".env").read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            text = ""
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _sep, value = line.partition("=")
            key = key.strip().removeprefix("export ").strip()
            value = value.strip().strip('"').strip("'")
            if key.isidentifier() and key.upper() == key and value:
                values[key] = value
        for key in self._env_keys - set(values):
            os.environ.pop(key, None)
        os.environ.update(values)
        self._env_keys = set(values)

    def _build(self, cfg: Config) -> None:
        from alice.decider import Decider
        from alice.providers.router import Router

        self.cfg = cloud_config(cfg)
        # provider_factory: tests give a synthetic provider; the server uses the real clients.
        self.router = Router(self.cfg, provider_factory=self.provider_factory,
                             lists={} if self.provider_factory else None)
        self.decider = Decider.from_config(self.cfg, self.router)
        self.tools = cloud_tools(self.cfg)
        self.linked = self._take_connections()

    def _take_connections(self) -> set[str]:
        """The Google connections that the user's computer sent for the cloud, brought into this account's own store."""
        try:
            return connections.take_over(self.home)
        except Exception:  # noqa: BLE001 - the chats go on without them
            _log()
            return set()

    def refresh_settings(self) -> bool:
        """Rebuild the models and tools when config.toml or .env changed. Runs in the worker between turns; chats open
        in memory are closed so they reopen with the new settings. True when something changed."""
        stamp = self._settings_stamp()
        if stamp == self._settings_sig:
            return False
        self._settings_sig = stamp
        from alice.config import load_config

        try:
            self._apply_env()
            cfg = load_config()
            self._build(cfg)
        except Exception:  # noqa: BLE001 - a broken file keeps the last good settings
            _log()
            return False
        with self.lock:
            stale, self.live = list(self.live.values()), OrderedDict()
        for chat in stale:
            chat.close()
        return True

    def _bring(self, chat: CloudChat, files: list[dict[str, str]], room: int) -> tuple[str, list[str]]:
        """The message's files go into the chat's workspace and are read there. What the model gets of them, and the
        pictures that came out (attachments.render). A file that can't be had says so to the model, never nothing."""
        from alice.app import attachments
        from alice.docread import Doc

        out: list[dict[str, Any]] = []
        for f in files:
            src = attachments.find(f["id"])
            item: dict[str, Any] = {"name": src.name if src is not None else f["name"]}
            if src is None:
                item["doc"] = Doc("file", note="it is no longer on the server; ask the user to attach it again")
            elif not chat.confined:
                item["doc"] = Doc("file", note="this server has no workspace to open files in, so it can't be read here")
            else:
                try:
                    got = workspace().put(chat.ctx, src, src.name)
                    item.update(got, size=src.stat().st_size)
                except Exception as e:  # noqa: BLE001 - no slot, a full disk, an old image: the turn goes on and says it
                    _log()
                    item["doc"] = Doc("file", note=f"it could not be put into the workspace ({str(e)[:200]})")
            out.append(item)
        return attachments.render(out, pictures=room)

    def _turn(self, mid: str, sid: str, text: str, images: list[str] | None = None,
              files: list[dict[str, str]] | None = None) -> str:
        """Run one message; returns how it ended: done, stopped, no_model, model_failed, step_limit, budget, denied
        or error."""
        self.refresh_settings()
        try:
            chat = self._chat(sid)
        except Exception:  # noqa: BLE001 - a chat that can't open (a broken file, no workspace) fails this turn only
            _log()
            self.publish(sid, "info", level="err", text="This chat couldn't be opened on the server.")
            self.publish(sid, "error", code="internal", text="This chat couldn't be opened on the server.")
            return "error"
        with self.lock:
            gone = not self._known(sid)
            if not gone:
                self.active = (sid, mid, chat)
        if gone:  # deleted while it was being opened
            self.delete(sid)
            return "stopped"
        agent = chat.agent
        agent.stop_check = lambda: mid in self.stopped
        if mid in self.stopped:
            return "stopped"
        try:
            configured = any(pc.enabled for pc in chat.router.providers_cfg.values()) \
                and bool(chat.router.chain("brain"))
        except Exception:  # noqa: BLE001 - a broken role setting is the same as no model
            configured = False
        if not configured:  # (a model that is set up but failing answers with its own reasons below)
            self._no_model(chat, _shown(text, json.dumps(files or [])))
            return "no_model"
        note = chat.router.begin_turn()
        if note:
            chat.ui.info(note, "warn")
        agent.halt_reason = ""
        raised = False
        try:
            chat.check_folder()
            chat.bring_notes()
            if files:
                from alice.app import attachments

                chat.before = next((m for m in reversed(agent.messages) if m.get("role") == "user"), None)
                chat.said = (attachments.words_with_files(text, files), _shown(text, json.dumps(files)))
                chat.ctx.state["msg_attached"], read = self._bring(chat, files, attachments.MAX_IMAGES - len(images or []))
                text, images = chat.said[0], [*(images or []), *read]
            agent.run_turn(text, images=images or None)
            outcome = "stopped" if agent.cancel.is_set() else (agent.halt_reason or "done")
        except Exception:  # noqa: BLE001 - never put a traceback, provider URL or key on the wire
            _log()
            raised, outcome = True, "error"
            chat.ui.info("Something went wrong in this turn on the server, and it was stopped.", "err")
            self.publish(sid, "error", code="internal", text="Something went wrong in this turn on the server.")
        finally:
            chat.router.end_turn()
            try:
                chat.save()
            except OSError:
                _log()
        if not raised and outcome in ("error", "limit"):
            outcome = "model_failed"
            self.publish(sid, "error", code="model_failed",
                         text="None of this account's models could answer; the reason is in the reply.")
        if outcome == "done":
            self._title(chat)
        return outcome

    def _no_model(self, chat: CloudChat, text: str) -> None:
        """No model can answer at all: say so at once, as the reply and as an error event, and keep both in the chat
        (the notice is never sent to a model later: _error)."""
        chat.agent.messages.append({"role": "user", "content": text})
        chat.agent.messages.append({"role": "assistant", "content": NO_MODEL, "_notice": True, "_error": True})
        chat.ui.stream_start()
        chat.ui.stream_delta(NO_MODEL)
        chat.ui.stream_end(NO_MODEL, "")
        self.publish(chat.sid, "error", code="no_model", text=NO_MODEL)
        try:
            chat.save()
        except OSError:
            _log()

    def _title(self, chat: CloudChat) -> None:
        msgs = list(chat.agent.messages[1:6])

        def work() -> None:
            try:
                sess.ensure_title(chat.router, chat.sid, msgs)
            except Exception:  # noqa: BLE001 - the list shows the first message instead
                pass

        threading.Thread(target=work, daemon=True, name="cloud-chat-title").start()

    # ------------------------------------------------------------------------------------------------- the socket
    def serve(self, sock: socket.socket) -> None:
        """One connection from the account server: one command, one answer, and for "events" the stream."""
        events: queue.Queue = queue.Queue(maxsize=2000)
        sock.settimeout(TIMEOUT)
        try:
            with sock.makefile("rb") as reader:
                line = reader.readline(MAX_REQUEST + 1)
                if not line.endswith(b"\n") or len(line) > MAX_REQUEST:
                    return
                args = json.loads(line)
                if not isinstance(args, dict):
                    return
                if self.key and not hmac.compare_digest(str(args.get("key") or "").encode(), self.key.encode()):
                    return  # not the account server
                status, body = self.request(args, events)
                frame = json.dumps([status, body], ensure_ascii=False).encode("utf-8", "replace") + b"\n"
                if len(frame) > MAX_FRAME:
                    frame = b'[413, {"ok": false, "error": "That is too large to send.", "code": "too_large"}]\n'
                sock.sendall(frame)
                if args.get("op") != "events" or status != 200:
                    return
                for event in self._stream(events):
                    sock.sendall(event)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            pass  # fail closed: the account server answers 503
        except Exception:  # noqa: BLE001
            _log()
        finally:
            with self.lock:
                self.subs.pop(events, None)

    def _stream(self, events: queue.Queue) -> Iterator[bytes]:
        while not self.closing:
            with self.lock:
                if events not in self.subs and events.empty():
                    return
            try:
                event = events.get(timeout=KEEPALIVE)
            except queue.Empty:
                yield b"\n"
                continue
            yield json.dumps(event, ensure_ascii=False).encode("utf-8", "replace") + b"\n"


def _log() -> None:
    print(f"[cloud chat] {time.strftime('%Y-%m-%d %H:%M:%S')}\n{traceback.format_exc()}", file=sys.stderr, flush=True)


def _write_private(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _bind(home: Path, chats: Chats) -> socketserver.BaseServer:
    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            chats.serve(self.request)

    if cloud_app.UNIX:
        path = home / SOCKET_NAME
        if path.is_symlink() or path.exists():
            path.unlink()  # left by a core that crashed; this one holds the account's core lock
        old = os.umask(0o177)  # the socket is 0600 from its first moment
        try:
            server: socketserver.BaseServer = socketserver.ThreadingUnixStreamServer(str(path), Handler)
        finally:
            os.umask(old)
        os.chmod(path, 0o600)
    else:
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        chats.key = secrets.token_hex(32)
        _write_private(home / PORT_NAME, json.dumps({"port": server.server_address[1], "key": chats.key}))
    server.daemon_threads = True  # type: ignore[attr-defined]
    return server


@contextmanager
def listen(account: str, cfg: Config) -> Iterator[Chats | None]:
    """Serve the account's cloud chats while the core runs (alice/cloud.py run_account). Only in an account core
    that the server started (ALICE_SERVER_ROOT, ALICE_HOST=cloud, ALICE_HOME = that account's home); anything else
    runs on without chats, with the reason in core.log."""
    root = os.environ.get("ALICE_SERVER_ROOT", "").strip()
    chats: Chats | None = None
    server: socketserver.BaseServer | None = None
    home = alice_home().resolve()
    try:
        if not root:
            raise LookupError("")
        expected = cloud_app.account_home(Path(root).resolve(), account).resolve()
        if home != expected or hosts.account_id() != account or hosts.this_host() != hosts.CLOUD:
            raise LookupError("this core isn't the account's own core on the server")
        if os.name == "posix" and home.stat().st_mode & 0o077:
            raise LookupError("the account folder must be readable by the server's user only (0700)")
        chats = Chats(account, home, cfg)
        server = _bind(home, chats)
    except Exception as e:  # noqa: BLE001 - the core's scheduled work must go on without chats, whatever went wrong
        if str(e):
            print(f"[cloud chat] not serving chats: {e}", file=sys.stderr, flush=True)
        if not isinstance(e, (LookupError, ValueError, OSError)):
            _log()
        if chats is not None:
            chats.close()
        yield None
        return
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="cloud-chat-rpc")
    thread.start()
    print(f"[cloud chat] serving {account}'s chats", flush=True)
    try:
        yield chats
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        chats.close()
        for name in (SOCKET_NAME, PORT_NAME):
            try:
                (home / name).unlink()
            except OSError:
                pass  # not there: only one of the two is made on each system
