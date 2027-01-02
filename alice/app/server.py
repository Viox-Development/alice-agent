"""Local server for the ALICE desktop application.

The agent runs in a thread, events flow to the UI via Server-Sent Events, and UI
commands arrive via POST. It binds only to 127.0.0.1 and every request requires
a session-specific random token: because this server is connected to an agent with
full computer control, another site in the browser sending requests to it is unacceptable.
Because the token travels in a custom header, cross-site requests are blocked by
CORS preflight; Host header checks also prevent DNS rebinding.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import html
import json
import os
import re
import queue
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse

from alice import __version__, guard, happened, hooks, hosts, moves, places, todos, traces
from alice import session as sess
from alice.agent import CHECK_OK, Agent, _HiddenUI, parse_args, tool_is_off
from alice.app import chat_pictures, once
from alice.app.office_preview import OFFICE_EXT, OfficeError, office_html
from alice.app.pc_keys import PcKeys
from alice.app.statics import _GZIP_MIN, CSP, _accepts_gzip, _page, static_answer
from alice.app.statics import STATIC, STATIC_FILES, _catalog_script, _static_entry  # noqa: F401 - tests and scripts take them here
from alice.config import Config, alice_home
from alice.decider import Decider
from alice.i18n import _, pick, speech_tag
from alice.i18n import language as ui_language
from alice.notes import level_of
from alice.localhttp import LocalThreadingHTTPServer
from alice.modes.interject import stop_words
from alice.voice import floor
from alice.modes.state_machine import turn_outcome
from alice.permissions import MODES, Permissions
from alice.providers.router import (DEFAULT_MODEL_KEY, PINNABLE_ROLES, ChatRouter, Router, default_model, parse_ref,
                                   pin_key)
from alice.telemetry import request
from alice.tools import ToolContext, all_tools, attach_mcp, cleanup, shell
from alice.tools import sessions as sessions_tool
from alice.tools.base import DesktopLock, ToolError, ToolResult

# The phone app's own interface (#1214) is bundled into the APK and runs from APP_ORIGIN (Android's
# WebViewAssetLoader), so it reaches this core across origins, through the versioned API: /api/v1/<x> is /api/<x>.
# The hello (/api/v1/hello) says which API versions this core speaks and the oldest app it works with; the app compares
# them with its own and asks for an update instead of failing. Raise MIN_APP_VERSION when /api/v1 changes in a way an
# older app breaks on; a new API version goes into API_VERSIONS next to the old one while apps catch up.
API_VERSION = 1
API_VERSIONS = (1,)
MIN_APP_VERSION = "0.7.0"
API_V1 = "/api/v1/"
APP_ORIGIN = "https://appassets.androidplatform.net"
# What the app's requests carry: the key, where a message came from, the account tunnel's body tag, the content type.
CORS_ALLOW_HEADERS = "X-Alice-Token, X-Alice-Client, X-Alice-Body, Authorization, Content-Type, Range"
CORS_EXPOSE_HEADERS = "X-Alice-Api-Version, Content-Disposition, Content-Length, Content-Range"


def app_origins() -> frozenset[str]:
    """Origins allowed to call /api/v1 from another origin: the app's bundled UI, plus ALICE_APP_ORIGINS (comma
    separated) for a development copy of the bundle and the UI screenshots (scripts/ui_shots_server.py). The key is
    still required: an allowed origin only lets the page read the answers its keyed requests get."""
    extra = os.environ.get("ALICE_APP_ORIGINS", "")
    return frozenset({APP_ORIGIN, *(o.strip().rstrip("/") for o in extra.split(",") if o.strip())})


def hello() -> dict[str, Any]:
    """The handshake of /api/v1/hello: what this core speaks and needs, so the app can say "update" in plain words."""
    from alice.i18n import languages, locale

    lang = ui_language()
    return {"ok": True, "app": "alice", "api_version": API_VERSION, "api_versions": list(API_VERSIONS),
            "min_app_version": MIN_APP_VERSION, "core_version": __version__, **places.view(), "lang": lang,
            "locale": locale(lang),
            "languages": [[c, m["name"], bool(m["voice"])] for c, m in languages().items()]}


# The permission mode new chats in the app start with (#1207), set in Settings. Each chat keeps its own mode in its
# session file (Chat.save), so a restart, an update or opening the chat on the other device gives it back as it was.
# Before, the mode lived only in the running chats and every restart (an update pulled while idle, a tray restart)
# opened them with [agent] permission_mode: a chat set to full access was on auto minutes later. Its own key, not
# [agent] permission_mode: that one stays the terminal's and voice's default, set by hand.
DEFAULT_MODE_KEY = "default_permission_mode"
APP_MODE_KEY = "app_permission_mode"  # older (#1209): the last pick in the app, read as the default when none is set


def start_mode(cfg: Config) -> str:
    """The mode a new chat in the app starts with: [agent] default_permission_mode, else the older app_permission_mode,
    else permission_mode. Plan is never a default (it is one job's step), so a hand-edited "plan" here is ignored."""
    for key in (DEFAULT_MODE_KEY, APP_MODE_KEY):
        picked = str(cfg.agent.get(key) or "")
        if picked in MODES and picked != "plan":
            return picked
    default = str(cfg.agent.get("permission_mode") or "")
    return default if default in MODES else "auto"


def kept_mode(perms: Any) -> str:
    """The mode a chat saves (#1207): its own pick (for a task, the one before its parent's cap), the one under plan
    while it plans; "" when there is nothing to keep."""
    own = str(getattr(perms, "_mode", "") or getattr(perms, "mode", ""))
    if own == "plan":
        own = str(getattr(perms, "before_plan", "") or "")
    return own if own in MODES and own != "plan" else ""


def short_description(text: str, limit: int = 220) -> str:
    """A tool's description for Settings: its first line, cut after a whole sentence or a whole word, never inside one."""
    line = (text or "").strip().split("\n")[0].strip()
    if len(line) <= limit:
        return line
    head = line[:limit]
    end = max(head.rfind(". "), head.rfind("; "))
    if end >= limit // 3:
        return head[: end + 1]
    return head[: head.rfind(" ")].rstrip(",;:(") + "…" if " " in head else head + "…"


# The previewed site runs in a sandboxed frame (separate origin): it cannot touch ALICE's page or API.
PREVIEW_CSP = "sandbox allow-scripts allow-forms allow-popups allow-modals"
# Request body limit: sized to fit 6 screenshots (1600 px PNG, base64) or a long audio recording.
MAX_BODY = 32_000_000
# Unresponsive connection should not hold a thread (prevents clogging server with idle connections from LAN).
REQUEST_TIMEOUT = 60
# A model key is tried with the provider's model list before it is saved (#1147); no answer in this long saves it untried.
KEY_TRY_TIMEOUT = 12.0


def _same(given: str, expected: str) -> bool:
    """Constant-time key comparison. compare_digest raises TypeError on non-ASCII str; compare with bytes."""
    return secrets.compare_digest(given.encode("utf-8", "surrogateescape"), expected.encode("utf-8"))


class BadRequest(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def int_field(d: dict[str, Any], key: str, default: int = 0) -> int:
    """Integer field in request body; returns 400 (BadRequest) instead of 500 if not a number."""
    v = d.get(key)
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        raise BadRequest(400, _("{key} must be an integer", key=key))
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        raise BadRequest(400, _("{key} must be an integer", key=key)) from None


# ----------------------------------------------------------------------- events
class Subscriber(queue.Queue):
    """One listener's events. `behind`: it did not keep up and gets no more; whoever reads it ends its stream."""

    behind = False


class EventBus:
    def __init__(self) -> None:
        self._subs: list[Subscriber] = []
        self._lock = threading.Lock()

    def subscribe(self) -> Subscriber:
        q = Subscriber(maxsize=5000)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def listening(self) -> bool:
        with self._lock:
            return bool(self._subs)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:  # a gap would leave a chat with missing text: the page reconnects and reads it again
                q.behind = True
                self.unsubscribe(q)


class RestingWindow:
    """`/free` (alice/give_back.py): the page tells its window (window-rest.js), which closes its browser when it is minimized
    and nothing is unsent or running in it."""

    gives = "window"

    def __init__(self, bus: EventBus):
        self.bus = bus

    def give_back(self) -> str:
        self.bus.publish({"type": "rest"})
        return ""  # what it does shows in the measurement


class OpenQuestion:
    """A question on the screen while the work goes on."""

    def __init__(self, question: str):
        self.question, self.answer = question, ""
        self.done = threading.Event()
        self.blocking = self.closed = False

    def finish(self, answer: str) -> None:
        self.answer = answer or ""
        self.done.set()

    def block(self) -> None:
        """Nothing is left to do without the answer. Stop ends the wait (ask_choice watches it)."""
        self.blocking = True
        self.done.wait()


class AppUI:
    """Translates the Agent UI contract into event publishing. Permission prompts wait until an answer arrives.
    Events carry the chat ID (sid): prevents background chat streams from interfering with the foreground chat."""

    sid = ""

    def __init__(self, bus: EventBus, sid: str = ""):
        self.bus = bus
        self.sid = sid
        self.pending: dict[str, dict[str, Any]] = {}
        self._answers: dict[str, str] = {}
        self._events: dict[str, threading.Event] = {}
        self._answer_lock = threading.Lock()
        self.agent: Agent | None = None
        # A task ALICE started (session tool): the agent of the chat that started it, looked up when asked, and what
        # the parent reads about the task. Its permission questions go to that parent first (#1059).
        self.task_parent: Callable[[], Any] | None = None
        self.task_who, self.task_job = "", ""
        self.parent_note = ""  # the parent's reason for its last answer (alice/child_permissions.py)
        # The latest thing this chat really did, for a task's row (#1396): {"kind": "tool"|"model", "text", "at"}
        self.activity: dict[str, Any] | None = None

    def publish(self, event: dict[str, Any]) -> None:
        clock = request.of(getattr(self.agent, "ctx", None))
        if clock is not None:
            self._time(clock, event)
        self.bus.publish({**event, "sid": self.sid} if self.sid else event)

    @staticmethod
    def _time(clock: request.RequestClock, event: dict[str, Any]) -> None:
        """ALICE Live (#1584): what the user sees of a request for the first time, as it goes to the bar."""
        kind = event.get("type")
        if kind == "tool_start":
            clock.mark("tool")
        elif kind in ("delta", "stream_end", "live_said") and str(event.get("text") or "").strip():
            clock.mark("words")
        elif kind in ("permission", "ask_choice"):
            clock.asked()

    def stream_start(self) -> None:
        self.activity = {"kind": "model", "text": "", "at": time.time()}
        self.publish({"type": "stream_start"})

    def stream_delta(self, text: str) -> None:
        self.publish({"type": "delta", "text": text})

    def thinking_delta(self, text: str) -> None:
        self.publish({"type": "thinking", "text": text})

    def stream_reset(self) -> None:
        self.publish({"type": "stream_reset"})

    def stream_end(self, text: str, source: str) -> None:
        # failed: the turn was cut short and this is why (no model, a budget, the step limit), not an answer (#1714)
        failed = {"failed": True} if text and getattr(self.agent, "halted", False) else {}
        self.publish({"type": "stream_end", "text": text, "source": source, **failed})

    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        self.activity = {"kind": "tool", "text": " ".join(f"{name} {summary}".split())[:160], "at": time.time()}
        self.publish({"type": "tool_start", "id": call_id, "name": name, "summary": summary})

    def tool_end(self, call_id: str, name: str, result: ToolResult) -> None:
        self.publish({"type": "tool_end", "id": call_id, "name": name, "text": result.text[:20000],
                          "is_error": result.is_error, "diff": result.diff, "images": result.images[:4],
                      "files": getattr(result, "files", [])[:10], "card": getattr(result, "card", {}) or {}})

    def ask_permission(self, name: str, summary: str, risk: str, cancelled: Any = None) -> str:
        """cancelled: stop callable that dismisses the prompt (sub-agent's own Stop); defaults to this chat's agent.

        In a task ALICE started, the parent decides first, as for subagents (alice/child_permissions.py): in yolo the
        step passes, in auto the parent's model answers, in ask and plan the user does. Before, every question of a task
        waited for the user, so a task stopped while the user was away even with ALICE in yolo (#1059)."""
        if self.task_parent is not None:
            from alice import child_permissions

            parent = self.task_parent()
            own = getattr(getattr(self.agent, "permissions", None), "mode", "")
            return child_permissions.answer(parent, self, self.task_who or "task", self.task_job, name, summary, risk,
                                            lambda: self._ask_user(name, summary, risk, cancelled),
                                            child_mode=own if isinstance(own, str) else "")
        return self._ask_user(name, summary, risk, cancelled)

    def _ask_user(self, name: str, summary: str, risk: str, cancelled: Any = None) -> str:
        hooks.asking(self, name, summary, risk)
        pid = secrets.token_hex(6)
        ev = threading.Event()
        self._events[pid] = ev
        self.pending[pid] = {"type": "permission", "id": pid, "name": name, "summary": summary, "risk": risk}
        self.publish(self.pending[pid])
        stop = cancelled or (lambda: self.agent is not None and self.agent.cancel.is_set())
        while not ev.wait(0.25):
            if stop():
                self._answers[pid] = "n"
                break
        self.pending.pop(pid, None)
        self._events.pop(pid, None)
        ans = self._answers.pop(pid, "n")
        self.publish({"type": "permission_done", "id": pid, "answer": ans})
        return ans

    def ask_confirm(self, summary: str, seconds: float, target: dict[str, Any] | None = None) -> str:
        """The safety gate's confirmation pill (#1379): "now" | "cancel" | "timeout" | "stopped" (the job ended first). Always the user's answer, never a
        parent agent's (an irreversible step is not the parent's to approve), and the countdown running out is a
        cancel. The card is a permission card with only Now and Cancel, so every screen that shows permissions can
        answer it; the desktop shows the countdown."""
        pid = secrets.token_hex(6)
        ev = threading.Event()
        self._events[pid] = ev
        seconds = max(1.0, float(seconds))
        # step: "ask before each step" (#1560), an ordinary step the user allows or skips, not a dangerous one
        step = bool((target or {}).get("step"))
        self.pending[pid] = {"type": "permission", "id": pid, "name": "safety_gate", "summary": summary,
                             "risk": "normal" if step else "danger", "pill": True, "seconds": seconds,
                             **({"step": True} if step else {})}
        self.publish(self.pending[pid])
        end = time.monotonic() + seconds
        self.pending[pid] = {**self.pending[pid], "until": end}  # for a screen that opens in the middle of it
        result = "timeout"
        while not ev.wait(0.25):
            if self.agent is not None and self.agent.cancel.is_set():
                result = "stopped"  # not a no of theirs: told so, the model gave up on what they still wanted
                break
            if time.monotonic() >= end:
                break
        self.pending.pop(pid, None)
        self._events.pop(pid, None)
        ans = self._answers.pop(pid, "")
        if ans:
            result = "now" if ans == "y" else "cancel"
        self.publish({"type": "permission_done", "id": pid, "answer": "y" if result == "now" else "n",
                      "pill": result})
        return result

    def answer(self, pid: str, ans: str) -> bool:
        return self._take_answer(pid, ans if ans in ("y", "n", "a", "p") else "n")

    def _take_answer(self, pid: str, ans: str) -> bool:
        """The first answer counts: the same question is on the computer and on the phone."""
        with self._answer_lock:
            ev = self._events.get(pid)
            if ev is None or ev.is_set():
                return False
            self._answers[pid] = ans
            ev.set()
            return True

    def ask_choice(self, question: str, options: list[str], multi: bool = False, later: "OpenQuestion | None" = None) -> str:
        """Multiple choice question card; answer arrives via /api/choice (empty = cancelled)."""
        pid = secrets.token_hex(6)
        ev = threading.Event()
        self._events[pid] = ev
        self.pending[pid] = {"type": "ask_choice", "id": pid, "question": question, "options": options,
                             "multi": multi}
        if later is not None:
            self.pending[pid]["later"] = True  # work goes on: what the user writes now is not its answer
        self.publish(self.pending[pid])
        while not ev.wait(0.25):
            if later is not None and later.blocking and self.pending[pid].pop("later", None):
                self.publish({"type": "work"})  # now the task does wait for it
            if (later is not None and later.closed) or self.agent is not None and self.agent.cancel.is_set():
                self._answers[pid] = ""
                break
        self.pending.pop(pid, None)
        self._events.pop(pid, None)
        ans = self._answers.pop(pid, "")
        self.publish({"type": "ask_choice_done", "id": pid, "answer": ans})
        return ans

    def ask_later(self, question: str, options: list[str], multi: bool = False) -> "OpenQuestion":
        """The same card without holding the work (ask_user wait=false): the agent takes the answer between two steps."""
        q = OpenQuestion(question)

        def run() -> None:
            q.finish(self.ask_choice(question, options, multi, q))

        threading.Thread(target=run, daemon=True, name="alice-question").start()
        return q

    def answer_choice(self, pid: str, ans: str) -> bool:
        return self._take_answer(pid, str(ans)[:2000])

    def info(self, msg: str, level: str = "") -> None:
        self.publish({"type": "info", "text": str(msg), "level": level_of(msg, level)})

    def seen(self) -> bool:
        """Is a page open? What info() says is not kept for later."""
        return self.bus.listening()


def _summary(tools: dict[str, Any], name: str, raw: str) -> str:
    tool = tools.get(name)
    if tool is not None:
        try:
            return tool.summary(parse_args(raw))
        except Exception:  # noqa: BLE001 - invalid argument: show raw text
            pass
    return raw if len(raw) < 160 else raw[:157] + "..."


def _user_text(m: dict[str, Any]) -> str:
    if m.get("_display"):
        return m["_display"]
    c = m.get("content")
    if isinstance(c, list):
        return next((p.get("text", "") for p in c if p.get("type") == "text"), "")
    return c or ""


CARD_NOTE_HOURS = 36  # a day card older than this is yesterday's news: the next turn doesn't bring it up any more
CARD_NAMES = {"brief": "morning brief", "tool": "Tool of the day", "resume": "usage limit"}


def _card_text(c: dict[str, Any]) -> str:
    """A day card as ALICE's own words (model-facing, English): what the user saw in the chat."""
    kind = str(c.get("kind") or "")
    if kind == "brief":
        lines = [str(c.get(k) or "").strip() for k in ("title", "lead")]
        lines += [f"- {it.get('title', '')}: {it.get('body', '')}".rstrip(": ") for it in c.get("items") or []
                  if isinstance(it, dict)]
        lines.append(str(c.get("foot") or "").strip())
        body = "\n".join(x for x in lines if x)
        return f"(My morning brief, shown to the user as a card in the app)\n\n{body}" if body else ""
    if kind == "tool":
        body = "\n".join(x for x in (str(c.get("title") or "").strip(), str(c.get("body") or "").strip()) if x)
        return f"(My Tool of the day card, shown to the user in the app)\n\n{body}" if body else ""
    if kind == "resume" and c.get("at"):
        at = time.strftime("%H:%M", time.localtime(float(c["at"])))
        return (f"(A card I showed the user in the app) I reached a usage limit, so I planned to continue on my own at "
                f"{at}; the card let the user continue now or cancel.")
    return ""


def card_notes(messages: list[dict[str, Any]], cards: list[dict[str, Any]],
               now: float | None = None) -> list[dict[str, Any]]:
    """The day cards the model hasn't seen yet, as ALICE's own earlier turns (#984): the brief, the Tool of the day
    and the limit card live in feed.json for the app, so a reply to one ("which task?", "Not now") used to reach a
    model that had never written it. A choice pressed on a card comes along, also when it was pressed after the card
    was told. Each note carries the card's id (_card_note / _card_answer), so it is told once and display_history
    leaves it out: the card itself is drawn from the feed."""
    now = now or time.time()
    told = {m.get("_card_note") for m in messages if m.get("_card_note")}
    heard = {m.get("_card_answer") for m in messages if m.get("_card_answer")}
    out: list[dict[str, Any]] = []
    for c in sorted(cards, key=lambda c: (int(c.get("after") or 0), float(c.get("ts") or 0))):
        cid, answer = str(c.get("id") or ""), " ".join(str(c.get("answer") or "").split())
        if not cid or now - float(c.get("ts") or 0) > CARD_NOTE_HOURS * 3600:
            continue
        if cid not in told:
            text = _card_text(c)
            if not text:
                continue
            note: dict[str, Any] = {"role": "assistant", "content": text, "_card_note": cid}
            if answer:
                note["content"] += f"\n\n(The user's choice on this card: {answer})"
                note["_card_answer"] = cid
            out.append(note)
        elif answer and cid not in heard:
            name = CARD_NAMES.get(str(c.get("kind") or ""), "")
            out.append({"role": "assistant", "content": f"(The user answered my {name} card: {answer})",
                        "_card_answer": cid})
    return out


def _queued_items(agent: Any) -> list[dict[str, Any]]:
    """Messages sent while the chat works that the turn hasn't taken in yet: a page opened now shows them as queued
    after the history, with the ids their receipts will use (#1397)."""
    try:
        rows = agent.queued()
    except AttributeError:  # an agent without receipts (tests' fakes)
        return []
    return [{"type": "user", "text": t, "mi": None, "n_images": 0, "rids": [mid], "receipt": "queued"} for t, mid in rows]


def display_history(messages: list[dict[str, Any]], tools: dict[str, Any] | None = None,
                    archive: list[dict[str, Any]] | None = None,
                    cards: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Convert message history into items that the UI can render. User messages carry their indices
    in the agent history (mi) for rewinding.

    archive: old messages evicted from context by summarization (see session.archive). Prepended to the front;
    they have no index because they are not in agent history (cannot be rewound).

    cards: Everything's day cards (work.feed_for), each placed after the first `after` messages."""
    items: list[dict[str, Any]] = []
    waiting = sorted(cards or [], key=lambda c: (int(c.get("after") or 0), c.get("ts") or 0))
    # `after` is the agent-history length when the card was made. Summarization moves an old prefix into `archive`,
    # but must not make those cards look new by comparing their old absolute position against the shortened live list.
    archived_count = len(archive or [])
    if archive:
        items = [{k: v for k, v in it.items() if k not in ("mi", "pictures")}
                 for it in display_history([{"role": "system"}, *archive], tools)]
    results = {m.get("tool_call_id"): m.get("content", "") for m in messages if m.get("role") == "tool"}
    extras = {m.get("tool_call_id"): m for m in messages if m.get("role") == "tool" and (m.get("_files") or m.get("_card"))}
    if extras:  # allow files displayed in a reopened chat to still be opened / previewed
        from alice.tools.meta import SENT_FILES

        for m in extras.values():
            SENT_FILES.update(str(f.get("path")) for f in m.get("_files") or [] if f.get("path"))
    task_label: dict[str, str] | None = None  # a task started with no line of its own yet
    for i, m in enumerate(messages):
        while waiting and int(waiting[0].get("after") or 0) <= i + archived_count:
            items.append({"type": "card", "card": waiting.pop(0)})
        if m.get("_quiet"):
            continue  # a report that came in while other work still ran, and ALICE's turn on it: hers only (#1390)
        role = m.get("role")
        content = m.get("content")
        if role == "user":
            if m.get("_image") or m.get("_nudge"):
                continue
            text = _user_text(m)
            kind = sess.hidden_kind(m)
            if kind:
                # A task's result or a system note (#1219): never the user's bubble. Pages that don't know the type
                # skip it; the page hangs a task's result on ALICE's reply as the task's label.
                items.append({"type": "report", "kind": kind, "text": text})
                continue
            if sess.is_summary(text):
                items.append({"type": "info", "text": _("summarized up to here: ALICE remembers the above as a summary")
                              if items else _("the earlier conversation was summarized")})
            elif not sess.is_removed_screenshot(text):
                text = sess.strip_plan_note(text)
                # A message inserted mid-turn while running has no rewind point: no index is assigned.
                items.append({"type": "user", "text": text, "mi": None if m.get("_steer") else i,
                              "n_images": m.get("_user_images", 0)})
                if shown := len(chat_pictures.sources(m)):  # which of them can be drawn again (GET /api/picture)
                    items[-1]["pictures"] = {"at": i, "n": shown}
                if m.get("_sent_at"):
                    items[-1]["at"] = m["_sent_at"]
                rids = [str(x) for x in ([m["_mid"]] if m.get("_mid") else m.get("_mids") or []) if x]
                if rids and m.get("_receipt"):  # sent while ALICE worked: delivered, or read by the model (#1397)
                    items[-1].update(rids=rids, receipt=str(m["_receipt"]))
                if m.get("_reactions"):  # ALICE's emoji reactions on it (react tool)
                    items[-1]["reactions"] = list(m["_reactions"])
                if m.get("_reply"):  # answered at once while the work ran (quick reply): shown right under it
                    items.append({"type": "assistant", "text": m["_reply"]})
        elif role == "assistant":
            if m.get("_card_note") or m.get("_card_answer"):
                continue  # a day card told to the model (card_notes): the card itself is drawn from the feed
            said = None
            if content and content not in (sess.ACK_SUMMARY, sess.OLD_ACK_SUMMARY) and not m.get("_step_text"):
                said = {"type": "assistant", "text": content}
                if task_label:  # a task started in an earlier step of this turn: its label goes over this line
                    said["task"], task_label = task_label, None
                items.append(said)
            for tc in m.get("tool_calls") or []:
                res = results.get(tc["id"], "")
                if tc["function"]["name"] == "session":
                    start = sessions_tool.started(res)
                    if start:  # the line ALICE said with it, or her next line, carries the task's label (title · state)
                        label = {"id": start[0], "title": start[1]}
                        if said is not None and "task" not in said:
                            said["task"] = label
                        else:
                            task_label = label
                args = tc["function"].get("arguments", "")
                items.append({"type": "tool", "id": tc["id"], "name": tc["function"]["name"],
                              "summary": _summary(tools or {}, tc["function"]["name"], args),
                              "text": res, "is_error": res.startswith(("ERROR:", "HATA:")),
                              "files": (extras.get(tc["id"]) or {}).get("_files") or [],
                              "card": (extras.get(tc["id"]) or {}).get("_card") or {}})
    items.extend({"type": "card", "card": c} for c in waiting)
    return items


def _fence(text: str) -> str:
    """A backtick fence longer than any run of backticks in text, so a result that holds ``` can't close it early."""
    longest = max((len(r) for r in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def chat_markdown(title: str, items: list[dict[str, Any]], result_chars: int = 1500) -> str:
    """A chat as Markdown, from display_history's items (#573): turns under headings, tool calls as collapsed <details>
    blocks with a trimmed result. display_history has already dropped the system prompt, nudges and screenshots."""
    out = [f"# {title.strip() or _('ALICE chat')}", ""]
    for it in items:
        kind = it.get("type")
        if kind == "user":
            out += [f"## {_('You')}", ""]
            if it.get("text"):
                out += [it["text"].strip(), ""]
            if it.get("n_images"):
                out += [f"*{_('({n} images left out)', n=it['n_images'])}*", ""]
        elif kind == "assistant":
            out += ["## ALICE", "", (it.get("text") or "").strip(), ""]
        elif kind == "tool":
            label = it.get("name", "")
            if it.get("summary"):
                label += f": {it['summary']}"
            if it.get("is_error"):
                label += f" ({_('error')})"
            res = (it.get("text") or "").strip()
            if len(res) > result_chars:
                res = res[:result_chars].rstrip() + "\n" + _("[… {n} more characters]", n=len(res) - result_chars)
            out += [f"<details><summary>{html.escape(_('Tool'))}: {html.escape(label)}</summary>", ""]
            if res:
                fence = _fence(res)
                out += [fence, res, fence, ""]
            out += ["</details>", ""]
        elif kind == "info" and it.get("text"):
            out += [f"*{it['text']}*", ""]
    return "\n".join(out).rstrip() + "\n"


PREVIEW_TEXT = {".md": "markdown", ".markdown": "markdown", ".txt": "text", ".log": "text", ".csv": "csv",
                ".tsv": "csv", ".json": "code", ".py": "code", ".js": "code", ".ts": "code", ".html": "html",
                ".htm": "html", ".css": "code", ".toml": "code", ".yaml": "code", ".yml": "code", ".xml": "code",
                ".sh": "code", ".ps1": "code", ".sql": "code", ".ini": "code", ".cfg": "code"}
PREVIEW_IMAGE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                 ".webp": "image/webp", ".svg": "image/svg+xml", ".bmp": "image/bmp"}
PREVIEW_MAX = 400_000  # bytes: the head of larger text files is displayed


def has_app(path: str) -> bool:
    """Whether Windows has a program for this file type (no Office: .docx has none, and "Open" would end in a
    text editor or a "how do you want to open this" box). Elsewhere the desktop always has an opener."""
    if sys.platform != "win32":
        return True
    try:
        import winreg
    except ImportError:  # not really Windows (a test, or an odd Python build): don't hide "Open"
        return True

    ext = Path(path).suffix.lower()
    if not ext:
        return False
    for root, key in ((winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{ext}\UserChoice"),
                      (winreg.HKEY_CLASSES_ROOT, ext)):
        try:
            with winreg.OpenKey(root, key) as k:
                prog = winreg.QueryValueEx(k, "ProgId" if "UserChoice" in key else "")[0]
        except OSError:
            continue
        if prog:
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{prog}\shell"):
                    return True
            except OSError:
                continue
    return False


def file_preview(path: str, allowed: set[str]) -> dict[str, Any]:
    """The in-app viewer: the file's content plus its size and whether a program on this computer opens it (the
    viewer then offers "Open in app"; with none, ALICE's viewer is the only way to read it)."""
    out = _file_content(path, allowed)
    known = sent_path(path, allowed)
    if out.get("ok") and known is not None:
        try:
            out["size"] = known.stat().st_size
        except OSError:
            out["size"] = 0
        out["app"] = has_app(str(known))
    return out


def sent_path(path: str, allowed: set[str]) -> Path | None:
    """The file for a path the page asked about, only if it is on the allow-list (files ALICE showed). The value used
    is the list's own entry, never the request's text."""
    known = next((a for a in allowed if a == path), None)
    return Path(known) if known is not None else None


FILE_LINK_TTL = 10 * 60  # seconds a signed /api/file_get link works (#1206)
FILE_GET_MAX = 50 * 1024 * 1024
# A sent file opened inline (HTML, SVG) runs in an opaque origin: its scripts can't read the page's cookie or call the
# API with it (requests from it carry "Origin: null", which _origin_ok refuses).
FILE_INLINE_CSP = "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-modals"


def file_sig(path: str, exp: int, secret: str) -> str:
    """The signature of a short-lived link to one sent file (#1206): bound to the path and the expiry, keyed with the
    server's token, so a new token (alice phone --new) ends every link."""
    import hmac

    msg = f"file_get\0{path}\0{exp}".encode()
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:40]


def file_link(path: str, secret: str, now: float | None = None) -> dict[str, Any]:
    """A short-lived address of a sent file that works without the key header: the phone hands it to its browser or
    a viewer (LAN or relay), which can't send X-Alice-Token."""
    from urllib.parse import urlencode

    exp = int((now if now is not None else time.time()) + FILE_LINK_TTL)
    q = urlencode({"path": path, "e": exp, "k": file_sig(path, exp, secret)})
    return {"ok": True, "url": "/api/file_get?" + q, "expires": exp}


def file_link_ok(path: str, exp: str, sig: str, secret: str, now: float | None = None) -> bool:
    import hmac

    try:
        e = int(exp)
    except ValueError:
        return False
    t = now if now is not None else time.time()
    if e < t or e > t + FILE_LINK_TTL + 60:
        return False
    return hmac.compare_digest(file_sig(path, e, secret), sig or "")


def file_get_headers(f: Path, inline: bool) -> tuple[str, dict[str, str]]:
    """Content type and headers of a sent file: attachment (a real download) unless shown inline; inline HTML/SVG is
    sandboxed (FILE_INLINE_CSP)."""
    import mimetypes
    from urllib.parse import quote

    mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    if f.suffix.lower() in (".html", ".htm"):
        mime = "text/html"
    if mime.startswith("text/") and "charset" not in mime:
        mime += "; charset=utf-8"
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]+', "_", f.name) or "file"
    disp = "inline" if inline else "attachment"
    extra = {"Content-Disposition": f"{disp}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(f.name)}"}
    if inline:
        extra["Content-Security-Policy"] = FILE_INLINE_CSP
    return mime, extra


def connect_new(name: str) -> dict[str, Any]:
    """Services → Add a service (#1158, item 7: it was a command line): an empty definition in
    ~/.alice/connect, opened in the editor. One that is already there is opened, never written over."""
    from alice.app.automations import open_file
    from alice.connect import cli as ccli

    name = name.strip()
    try:
        path, created = ccli.new_definition(name), True
    except FileExistsError:
        path, created = ccli.definition_path(name), False
    except (ValueError, OSError) as e:
        return {"ok": False, "error": str(e) or type(e).__name__}
    try:
        open_file(path)
    except OSError:  # no program opens .toml files: the page says where it is
        return {"ok": True, "path": str(path), "created": created, "opened": False}
    return {"ok": True, "path": str(path), "created": created}


def _file_content(path: str, allowed: set[str]) -> dict[str, Any]:
    """Preview of a file displayed to the user: text (markdown/code/csv/html) or image/PDF (base64)."""
    import base64

    p = sent_path(path, allowed)
    if p is None or not p.is_file():
        return {"ok": False, "error": _("file not found")}
    ext = p.suffix.lower()
    size = p.stat().st_size
    if ext in OFFICE_EXT:  # Word / Excel / PowerPoint: read from the file's XML, shown as a page
        try:
            return {"ok": True, "kind": "office", "name": p.name, "html": office_html(p, _("Slide"))}
        except OfficeError:
            return {"ok": False, "error": _("this file could not be read; use Open")}
    if ext in PREVIEW_IMAGE or ext == ".pdf":
        if size > 15_000_000:
            return {"ok": False, "error": _("file is too large to preview")}
        return {"ok": True, "kind": "pdf" if ext == ".pdf" else "image", "name": p.name,
                "mime": "application/pdf" if ext == ".pdf" else PREVIEW_IMAGE[ext],
                "b64": base64.b64encode(p.read_bytes()).decode()}
    kind = PREVIEW_TEXT.get(ext)
    if kind is None:
        with open(p, "rb") as f:
            head = f.read(4096)
        if b"\0" in head:
            return {"ok": False, "error": _("this file type can't be previewed; use Open")}
        kind = "text"
    with open(p, "rb") as f:
        data = f.read(PREVIEW_MAX)
    return {"ok": True, "kind": kind, "name": p.name, "lang": ext.lstrip("."), "truncated": size > PREVIEW_MAX,
            "text": data.decode("utf-8", errors="replace")}


def git_branch(cwd: Path) -> str:
    """Working directory's git branch (for the status bar). Reads .git/HEAD without invoking git."""
    for d in (cwd, *cwd.parents):
        g = d / ".git"
        try:
            if g.is_file():  # worktree / submodule: "gitdir: ..."
                line = g.read_text(encoding="utf-8").strip()
                if not line.startswith("gitdir:"):
                    return ""
                g = (d / line[7:].strip()).resolve()
            if g.is_dir():
                head = (g / "HEAD").read_text(encoding="utf-8").strip()
                return head[16:] if head.startswith("ref: refs/heads/") else head[:7]
        except OSError:
            return ""
    return ""


def _text_of(data: bytes | None) -> str | None:
    if data is None:
        return None
    if b"\0" in data[:4096]:
        return None
    for enc in ("utf-8", "cp1254"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def session_changes(checkpoints: dict[int, dict[str, bytes | None]], cwd: Path) -> list[dict[str, Any]]:
    """Files modified by file tools in this session: diff between their initial state and current state.
    Shows all changes in one place, like the review panel in Codex."""
    import difflib

    original: dict[str, bytes | None] = {}
    for idx in sorted(checkpoints):
        for path, data in checkpoints[idx].items():
            original.setdefault(path, data)
    out: list[dict[str, Any]] = []
    for path, old in original.items():
        p = Path(path)
        try:
            new = p.read_bytes() if p.is_file() else None
        except OSError:
            continue
        if new == old:
            continue
        status = "added" if old is None else "deleted" if new is None else "modified"
        try:
            rel = str(p.relative_to(cwd))
        except ValueError:
            rel = str(p)
        rel = rel.replace("\\", "/")
        a, b = _text_of(old), _text_of(new)
        if (old is not None and a is None) or (new is not None and b is None):
            out.append({"path": rel, "abs": path, "status": status, "diff": "", "added": 0, "removed": 0, "binary": True})
            continue
        lines = list(difflib.unified_diff((a or "").splitlines(), (b or "").splitlines(),
                                          f"a/{rel}", f"b/{rel}", lineterm="", n=3))
        added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
        out.append({"path": rel, "abs": path, "status": status, "diff": "\n".join(lines[:4000]),
                    "added": added, "removed": removed, "binary": False})
    out.sort(key=lambda c: c["path"])
    return out


def revert_change(checkpoints: dict[int, dict[str, bytes | None]], path: str) -> bool:
    """Revert a single file to its initial state in the session (per-file "undo" like in Codex)."""
    for idx in sorted(checkpoints):
        if path in checkpoints[idx]:
            data = checkpoints[idx][path]
            p = Path(path)
            if data is None:
                if p.exists():
                    p.unlink()
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            return True
    return False


# ------------------------------------------------------------------------ state
_CHANNEL_BLOCK = re.compile(r"\n\n<channel>\n[\s\S]*?\n</channel>")

class Chat:
    """A chat: its own agent, tool context, and worker thread. Enables switching to another chat and assigning work
    there while one chat is running: the remaining chat continues in the background, is saved and closed when done.

    Thread-bound objects (Playwright browser, UI Automation) remain in the chat's context and its own thread; spawning
    a new thread for every message would break them. Tool objects are stateless (state is in context) and shared across chats.
    Tools that drive the screen/browser are used sequentially across chats (see DesktopLock)."""

    def __init__(self, app: "AppState", cwd: Path, mode: str, sid: str = "",
                 messages: list[dict[str, Any]] | None = None, live: bool = False):
        from alice import kasa

        self.app = app
        # ALICE Live's own chat (#1546, #1552): its own small system prompt and tool core, no vault context per turn
        self.live = live
        self.sid = sid or sess.new_session_id()
        self.ui = AppUI(app.bus, self.sid)
        # The chat's own model, effort and ultracode choices over the shared router (see ChatRouter).
        self.router = ChatRouter(app.router)
        self.ctx = ToolContext(cwd=cwd, config=app.cfg, router=self.router, decider=app.decider, emit=self.ui.info)
        system = None
        if live:
            from alice.prompts import build_live_prompt

            system = build_live_prompt(cwd, app.cfg)
        self.agent = Agent(app.cfg, self.router, list(app.tools), self.ctx, Permissions(mode), self.ui, app.decider,
                           system_prompt=system)
        if live:
            self.agent.profile = "live"
        self.ui.agent = self.agent
        self.agent.can_resume = True  # AppState.resumer continues after a short usage limit (alice/limitwait.py)
        self.ctx.state["set_cwd"] = lambda path: app.set_cwd(path, self)  # github clone tool changes the folder
        self.ctx.state["publish"] = app.bus.publish  # live update for team panel
        self.ctx.state["teams"] = app.teams  # projects belong to all chats
        self.ctx.state["desktop_lock"] = app.desktop_lock
        self.ctx.state["session_id"] = self.sid  # allow PR watch events to return to the chat that wrote the code
        # Messages from background to this chat (monitor events, detached results) and starting detached sessions.
        self.ctx.state["deliver"] = lambda text: app.deliver(self.sid, text)
        self.ctx.state["deliver_to"] = app.deliver  # (chat, text): route subagent result to the initiating chat
        self.ctx.state["procs_idle"] = lambda: app._helper_gone(self)  # a background command or helper ended unannounced
        self.ctx.state["sessions"] = SessionsAPI(app, self)
        self.ctx.state["wakes"] = app.wakes.wakes
        self.ctx.state["builtin_browser"] = app.builtin_browser  # used by browser tool and preview
        if not live:  # a spoken command from the bar doesn't carry the vault's context; `memory` opens by name
            kasa.attach(self.agent, "uygulama")
        self.started = time.time()  # session duration (status bar); first launch time in saved chat
        self.turn_since: float | None = None  # when the work that is running now started (reply notification)
        self.turn_background = False  # that work was started by ALICE's own background work, not by you
        # Where the turns that end next began: a task reports only the answer they wrote (#1400). The turns that take
        # the inbox's leftovers keep the first start, like turn_since.
        self.report_from: int | None = None
        # A task whose helpers (subagents, workflows) still work when its turn ends isn't finished (#1390): its answer is
        # kept here until the last of them is in, and the parent hears once. None: nothing is kept back.
        self.held: str | None = None
        self.told = ""  # how the end the parent was last told of went; "" while it still has a report coming
        self.trouble = ""  # an error, limit or question already told while helpers still work
        self.late = False  # this turn: something came in after the report was told, it may have nothing to add
        self.woken = False  # this turn was started by background work, not by a message
        self.quiet = False  # this turn's answer stays out of the chat: other work still runs (QUIET_NOTE)
        self._ckpt_sig = (0, 0)
        if messages is not None:
            self.agent.messages = self.agent.messages[:1] + messages
            self._restore_extra()
            try:  # in a reopened chat, consider recently read files as "read" again
                from alice.tools.files import restore_reads

                saved = (sess.sessions_dir() / f"{self.sid}.json").stat().st_mtime
                restore_reads(self.ctx, moves.since_move(messages), saved)
            except Exception:  # noqa: BLE001 - if record cannot be restored, fallback to old behavior: must read first
                pass
        self.agent.on_step = self.save
        self.turn_no = 0  # turns accepted so far
        self.stopped_turn = -1  # the one Stop was pressed for: it may not have begun, and run_turn clears the stop flag
        self.agent.stop_check = lambda: self.stopped_turn == self.turn_no
        # receipts of messages sent while it works (#1397): every page showing this chat updates the message's label
        self.agent.on_receipt = lambda mid, st: self.ui.publish({"type": "receipt", "mid": mid, "state": st})
        self.agent.on_compact = lambda old: sess.archive(self.sid, old)  # keep summarized messages on screen
        self.queued = False
        self.holds = 0  # requests that work with this chat right now (AppState.at)
        self.passing = False  # opened for such requests only: the last of them closes it
        # Task results and system notes that arrived while a turn worked (#1219): each starts its own turn after this
        # one ends. Steered into the running turn they read as "the user wrote this while you were working" and the
        # chat showed them as the user's pending message.
        self.later: list[str] = []
        self.later_lock = threading.Lock()
        self.summing = False  # it is about to be told that nothing it waited for works any more (_sum_up)
        self.delivering = False  # they left the queue and are about to start their turn
        self.abandoned = False  # unstoppable job: thread abandoned, no longer saves or writes to the UI
        # How the last turn ended (done | step_limit | budget | denied | error | stopped) and its answer: a task's end
        # is reported to the chat that started it with this, not guessed from the history (#966).
        self.outcome, self.last_final, self.last_error = "", "", ""
        self.last_step = time.time()  # when it last did something: a "running" task silent for hours is shown as such
        # A model asked for while a task's turn ran (#1398): {"chain": [...], "at": ts}. It takes over when the turn
        # ends, never in the middle of a model call or a tool step; saved with the chat so a restart keeps it.
        self.pending_model: dict[str, Any] | None = None
        self._jobs: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._work, daemon=True, name=f"alice-chat-{self.sid[-6:]}")
        self._thread.start()

    @property
    def busy(self) -> bool:
        return bool(self.agent.busy or self.queued)

    def set_sid(self, sid: str) -> None:
        self.sid = self.ui.sid = sid
        self.ctx.state["session_id"] = sid

    def save(self) -> None:
        self.last_step = time.time()
        if not self.abandoned and self.sid not in getattr(self.app, "deleted_sids", ()):
            from alice import subagents
            from alice.tools import workflow

            extra = {**self.agent.export_stats(), "started": self.started, "settings": self.router.export(),
                     "permission_mode": kept_mode(self.agent.permissions),
                     "subagents": subagents.export(self.ctx), "workflows": workflow.export(self.ctx),
                     "todos": todos.clean(self.ctx.state.get("todos")),
                     "pending_model": self.pending_model,
                     "waiting": self.unread(),
                     # what the page shows of it while it isn't open (AppState.status)
                     "shown": {"ctx_tokens": self.agent.context_tokens(), "stats": self.agent.stats_view(),
                               "checkpoints": sorted(self.agent.checkpoints), "started": self.started}}
            sess.save(self.sid, self.agent.messages, self.ctx.cwd, extra)
            if said := sess.rescued(self.sid):
                self.ui.info(said, "warn")
            cps = self.agent.checkpoints
            sig = (len(cps), sum(len(v) for v in cps.values()))
            if sig != self._ckpt_sig:  # initial file states are only written when changed
                try:
                    sess.save_checkpoints(self.sid, cps)
                    self._ckpt_sig = sig
                except OSError:
                    pass  # checkpoints are saved again on the next change
            self._title_once()

    def unread(self) -> list[str]:
        """Reports and notes ALICE hasn't read yet. They are saved with the chat, so they outlive a restart."""
        with self.later_lock:
            rows = [*self.ctx.state.get("bg_notes", []), *self.later]
        return [str(r)[:20_000] for r in rows][-20:]

    def switch_to(self, sid: str, messages: list[dict[str, Any]] | None = None) -> None:
        """Switch to another chat with the same agent (new or saved): do not carry over previous chat's statistics,
        usage breakdown, rewind checkpoints, subagents, workflows, model, effort or ultracode to the new one. A saved chat
        opens in its own folder; a new one starts in the folder the previous chat was in."""
        if self.ctx.state.get("bg_notes") and len(self.agent.messages) > 1:
            self.save()  # they are that chat's: kept with it, not taken into the other one
        self.agent.reset()
        self.router.reset()
        # A new chat starts in the default mode and a saved one in its own (_restore_extra); the chat in front before
        # doesn't lend it its mode, nor a task's link to its parent (#1207).
        self.agent.permissions = Permissions(self.app.new_mode())
        self.ui.task_parent, self.ui.task_who, self.ui.task_job = None, "", ""
        self.agent.stats = {k: 0 for k in self.agent.stats}
        self.agent.usage_models, self.agent.usage_tools = {}, {}
        self.agent.checkpoints = {}
        if self.ctx.state.get("report_to"):  # how the task works (_relink_task) is the task's
            from alice.modes import policy, step_confirm

            for k in (policy.STATE_KEY, policy.TURN_KEY, step_confirm.STATE_KEY):
                self.ctx.state.pop(k, None)
        # "report_to"/"report_title" belong to the detached session that was open: carried over, the chat switched to
        # would send its own "[Session finished]" to itself (or to its parent), and each one starts a new turn: a loop.
        for k in ("subagents", "subagent_ids", "workflows", "workflow_budget", "report_to", "report_title", "report_outside",
                  "linked_sessions", "bg_notes", "proposed", "msg_from", "msg_own"):
            self.ctx.state.pop(k, None)
        self._titled = False
        self.held, self.told, self.trouble = None, "", ""
        self.set_sid(sid)
        getattr(self.app, "deleted_sids", set()).discard(sid)
        self.started = time.time()
        self._ckpt_sig = (0, 0)
        if messages is not None:
            self.agent.messages = self.agent.messages[:1] + messages
            self._restore_extra()
            cwd = sess.opened_cwd(sid)
            if cwd is not None and cwd != self.ctx.cwd:
                self.app.set_cwd(cwd, self)
        self.apply_channel()

    def place(self) -> str:
        """Where this chat stands (prompts.PLACES): the main chat, a scene, a task or a session the user opened."""
        from alice import work

        if self.live:
            return ""
        meta = sess.load_meta().get(self.sid) or {}
        if self.ctx.state.get("report_to") or isinstance(meta.get("task"), dict):
            return "task"
        if self.sid == work.main_sid():
            return "main"
        return "scene" if isinstance(meta.get("channel"), dict) else "session"

    def apply_channel(self) -> None:
        """The system prompt says where the chat stands (place), and a scene its topic. A scene is a chat with a name and a purpose: the purpose goes at the end of this chat's
        system prompt, in a marked block that is replaced when it changes and dropped when the chat is no channel."""
        msgs = self.agent.messages
        if not msgs or msgs[0].get("role") != "system" or not isinstance(msgs[0].get("content"), str):
            return
        from alice.prompts import with_place

        self.ctx.state["place"] = place = self.place()
        base = _CHANNEL_BLOCK.sub("", with_place(msgs[0]["content"], place))
        ch = (sess.load_meta().get(self.sid) or {}).get("channel")
        if isinstance(ch, dict):
            name = (sess.load_meta().get(self.sid) or {}).get("title") or ""
            purpose = str(ch.get("purpose") or "").strip()
            block = (f"\n\n<channel>\nThis chat is the user's scene \"{name}\" (Sahne in Turkish; scenes were once called "
                     "channels): a place for one topic, kept apart from the main chat. Keep to that topic here." + (f"\nThe scene's purpose, in the user's words: {purpose}" if purpose else "")
                     + "\n</channel>")
            base += block
        msgs[0]["content"] = base

    def _restore_extra(self) -> None:
        """When opening a saved chat: statistics, usage breakdown, subagents, workflows, rewind checkpoints, and start time."""
        from alice import subagents
        from alice.tools import workflow

        try:
            extra = sess.load_extra(self.sid)
            self.agent.import_stats(extra)
            self.router.restore(extra.get("settings"))
            mode = str(extra.get("permission_mode") or "")
            if mode in MODES and mode != "plan":  # a chat saved before modes were kept opens in the default mode
                self.agent.permissions.mode = mode
            self.started = float(extra.get("started") or self.started)
            subagents.restore(self.ctx, extra.get("subagents") or [])
            if tasks := todos.clean(extra.get("todos")):
                self.ctx.state["todos"] = tasks
            workflow.restore(self.ctx, extra.get("workflows") or [])
            waiting = extra.get("waiting")
            if notes := [n for n in waiting if isinstance(n, str) and n] if isinstance(waiting, list) else []:
                self.ctx.state["bg_notes"] = notes  # read with the next message
            pending = extra.get("pending_model")
            chain = pending.get("chain") if isinstance(pending, dict) else None
            if isinstance(chain, list) and chain and all(isinstance(r, str) for r in chain):
                # saved while a turn ran and the app closed before it ended: the turn is over now, so it takes over
                self.router.role_overrides["brain"] = list(chain)
            cps = sess.load_checkpoints(self.sid)
            if cps:
                self.agent.checkpoints.update(cps)
                self._ckpt_sig = (len(cps), sum(len(v) for v in cps.values()))
        except Exception:  # noqa: BLE001 - missing information should not prevent opening the chat
            pass

    def _title_once(self) -> None:
        """Generate a title for the chat from the first request on initial save (in the background, once)."""
        if self.live:  # Live's chat has one name, set when it is made (AppState.live_chat)
            return
        if getattr(self, "_titled", False) or not getattr(self.app.router, "_real_clients", False):
            return
        self._titled = True
        sid, msgs = self.sid, list(self.agent.messages[1:6])

        def work() -> None:
            try:
                sess.ensure_title(self.app.router, sid, msgs)  # list refreshes after turn finishes, title appears there
            except Exception:  # noqa: BLE001 - failed to generate title: list displays the beginning of the prompt
                pass

        threading.Thread(target=work, daemon=True, name="alice-title").start()

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            fn, done = job
            try:
                fn()
            except Exception:  # noqa: BLE001
                log_error()
            finally:
                if done is not None:
                    done.set()

    def run(self, fn, wait: float | None = None) -> None:
        done = threading.Event()
        self._jobs.put((fn, done))
        if wait is not None:
            done.wait(wait)

    @property
    def working(self) -> bool:
        """Agents of this chat still work although its turn is over (a workflow, background subagents), or a task's report
        waits for them. Their permission questions are shown in it and their results come to it, so it is neither closed
        nor reused for another chat."""
        from alice import subagents
        from alice.tools import workflow

        return self.held is not None or workflow.active(self.ctx) or any(s.status == "running" for s in list(subagents.registry(self.ctx).values()))

    def close(self, wait: float | None = None) -> None:
        """Clean up tool resources (browser connections, background commands) in its own thread, terminate thread."""
        self.run(lambda: cleanup(self.ctx), wait=wait)
        self._jobs.put(None)


def fork_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """History to pass to a detached session: excluding the system message, up to the last unhandled tool call
    if present (the call that initiated the session). Unanswered tool_calls cause provider requests to fail with 400."""
    rows = [dict(m) for m in messages[1:]]
    answered = {m.get("tool_call_id") for m in rows if m.get("role") == "tool"}
    for i in range(len(rows) - 1, -1, -1):
        m = rows[i]
        if m.get("role") == "assistant" and m.get("tool_calls") and \
                any(tc.get("id") not in answered for tc in m["tool_calls"]):
            rows = rows[:i]
            break
    return rows


def side_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The conversation for a side call made while the turn works (/btw, a quick reply): the system message and the
    history up to the step that is running now. Its tool calls have no results yet, and a request holding unanswered
    tool_calls gets a 400 from the provider."""
    head = [dict(messages[0])] if messages and messages[0].get("role") == "system" else []
    return head + [m for m in fork_messages(list(messages)) if not m.get("_image")]


# A message the user writes while ALICE works: answered at once, while the job goes on.
QUICK_REPLY_NOTE = (
    "[Quick reply: the user wrote this while you are still working on the job above, which keeps running and will "
    "see this message too. Answer them right now, without tools, in their language, briefly and naturally (one to "
    "three sentences): answer a question from the whole conversation and what the work has found so far; for an "
    "instruction about the job, say how you'll take it into account; if it needs a lookup, say you'll check it. "
    "Don't say the job is done unless it is, and don't repeat what you said before.]\n")


def _ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{seconds // 60} min"
    return f"{seconds / 3600:.1f} h"


OUTCOME_TEXT = {  # how a task's turn ended, as the session tool and the parent chat read it
    "done": "finished",
    "step_limit": "stopped at the step limit, the work is not done",
    "budget": "stopped at the turn token budget, the work is not done",
    "denied": "stopped after refused actions, the work is not done",
    "error": "stopped on an error (no model could answer), the work is not done",
    "stopped": "stopped by hand",
    "limit": "stopped at a short usage limit; it continues by itself when the limit resets",
    "unfinished": "stopped with unfinished steps, the work is not done (action=message resumes it)",
    "needs_user": "waiting for user input (action=message answers it)",
    # read only when its chat is gone: ALICE was closed and the helpers with it (tell_lost_helpers)
    "waiting": "stopped when ALICE was closed while its helpers still worked, the work is not done (action=message "
               "resumes it)",
}
# Ends a task's report tells for good: what comes in afterwards is told only if it changes the report (#1390).
TOLD = ("done", "unfinished", "needs_user")
# "limit" kept with no resume planned: its wait was cancelled (the card's Cancel) or its plan lost, so nothing will
# continue it; saying "continues by itself" left such a task waiting forever and unstoppable (#1272).
LIMIT_CANCELLED_TEXT = ("stopped at a short usage limit; its automatic resume was cancelled, so it stays stopped "
                        "(action=message resumes it)")
QUIET_AFTER = 15 * 60  # s: a running task with no step for this long is shown as possibly stuck


def says_nothing(text: Any) -> bool:
    """The agreed answer of a task that has nothing to add to its report (LATE_NOTE, WAITED_NOTE)."""
    return isinstance(text, str) and text.strip(" .`*\"'\n").upper() == CHECK_OK


class _HeldTextUI(_HiddenUI):
    """The UI of a turn that may end with "nothing changed": its tool steps show, its text only once it is known."""

    _SILENT = frozenset({"stream_start", "stream_delta", "stream_reset", "stream_end"})


class _ParentPermissions:
    """The permissions of the chat that started a task, read when asked: that chat may have been closed or brought to
    the front since, and its mode is the one it has now. A closed parent's mode is the one saved with it (#1207);
    before, the front chat stood in, so a task followed whatever chat the computer happened to show."""

    def __init__(self, agent: Callable[[], Any], saved_mode: Callable[[], str] | None = None):
        self._agent = agent
        self._saved_mode = saved_mode

    @property
    def mode(self) -> str:
        agent = self._agent()
        if agent is None:
            return self._saved_mode() if self._saved_mode is not None else "ask"
        return agent.permissions.mode

    @property
    def rules(self) -> Any:
        agent = self._agent()
        return agent.permissions.rules if agent is not None else None

    @property
    def always_allow(self) -> set[str]:
        agent = self._agent()
        return agent.permissions.always_allow if agent is not None else set()

    @property
    def in_doubt(self) -> set[tuple[str, Any]]:
        agent = self._agent()
        return agent.permissions.in_doubt if agent is not None else set()


def link_task(app: "AppState", chat: "Chat", parent_sid: str, title: str, job: str = "", mode: str = "") -> None:
    """Make `chat` a task of the chat `parent_sid` (#1059): its permission questions go to that chat's agent first
    (alice/child_permissions.py), and its mode follows that chat's mode as it is now (#1207): a mode ALICE picked for
    it stays capped by the parent's, and with none picked it is the parent's, so raising or lowering the chat's mode
    reaches its running tasks. Before, a task without a pick kept the mode its parent had when it started. The parent
    is looked up when needed; when it is no longer open, its saved mode counts and the user answers questions."""
    from alice.subagents import ChildPermissions

    def live_parent() -> Any:
        live = app.find_chat(parent_sid)
        return live.agent if live is not None else None

    def saved_mode() -> str:
        mode = str(sess.load_extra(parent_sid).get("permission_mode") or "")
        return mode if mode in MODES and mode != "plan" else app.new_mode()

    chat.ui.task_parent = live_parent
    chat.ui.task_who, chat.ui.task_job = f"task '{title}'", job or title
    parent = _ParentPermissions(live_parent, saved_mode)
    # no pick: "yolo" capped by the parent is exactly the parent's mode
    chat.agent.permissions = ChildPermissions(parent, mode or "yolo")  # type: ignore[arg-type]


# What a task reads with a message from the chat that started it (#1390): more about its own job, not a new one. Only the
# model reads it; the task's chat shows the message as written.
FOCUS_NOTE = ("[From the chat that started this task: handle this as part of your task and keep to the task's goal; "
              "don't start other work.]")


# A proposal is written by a model, often out of a mail or a page: accepting it starts the work, and nothing in its text
# counts as something the user said.
ACCEPTED_NOTE = ("[The user accepted your own proposal \"{title}\" with a button. The text below was written by you, not by "
                 "them: do the work it names, but sending, buying, deleting or publishing still needs their yes.]")


class SessionsAPI:
    """Detached sessions initiated by a chat (session tool)."""

    def __init__(self, app: "AppState", chat: "Chat"):
        self.app, self.chat = app, chat
        self.last_send = ""  # what message() did: the session tool tells the model
        self.last_setup: list[str] = []  # what start() set up from the options: the session tool tells the model
        self.words = ""  # the user's own messages that go along with the next start() or message() (tools/sessions.py)
        self.last_stop = ""  # what stop() did when the task wasn't running: the session tool tells the model

    def start(self, prompt: str, title: str, fork: bool, opts: Any = None, by_user: bool = False,
              proposed: bool = False) -> tuple[str, str]:
        """by_user: the user typed the prompt (Focus). proposed: it is ALICE's own proposal, which they accepted. opts: alice.subagents.Options picked by ALICE for the task (model, permission mode, thinking, folder or
        worktree; #1059). Empty fields keep the parent chat's choice."""
        from alice import subagents
        from alice.modes import step_confirm
        from alice.modes.policy import STATE_KEY, hand_on

        app, parent = self.app, self.chat
        opts = opts or subagents.Options()
        opts.check()
        self.last_setup = []
        with app._chats_lock:
            if len(app.running()) >= app.MAX_BACKGROUND:
                return "", f"the limit of {app.MAX_BACKGROUND} background chats is reached; try again when one finishes"
            sid = sess.new_session_id()
            where = subagents.place(parent.agent, parent.ctx, sid[-6:], opts)
            msgs = fork_messages(parent.agent.messages) if fork else None
            chat = Chat(app, where or parent.ctx.cwd, parent.agent.permissions.mode, sid=sid, messages=msgs)
            chat.router.restore(parent.router.export())  # the same choices as the chat that started it
            try:
                self.last_setup = self._configure(chat, prompt, opts)
            except Exception:
                chat.close()
                raise
            if where is not None:
                self.last_setup.append(f"folder {where}" + (f" (worktree, branch {opts.branch})" if opts.branch else ""))
            link_task(app, chat, parent.sid, title, prompt, opts.permission_mode)
            hand_on(parent.ctx, chat.ctx)
            chat.router.task_fallback = bool(app.cfg.agent.get("task_model_fallback", True))
            chat.ctx.state["report_to"] = parent.sid
            chat.ctx.state["report_title"] = title
            if proposed:
                chat.ctx.state["proposed"] = True  # a send in it needs their word, in full access too (alice/safety/asked.py)
            app.background[sid] = chat
        try:
            from alice import work

            # a job ALICE runs in its own chat is a task (Focus): it is listed there until marked done
            meta = work.task_meta(parent.sid)
            if (works := {k: chat.ctx.state[k] for k in (STATE_KEY, step_confirm.STATE_KEY) if k in chat.ctx.state}):
                meta["works"] = works  # the task reopened from disk still only shows, or asks before each step
            if opts.permission_mode:
                meta["permission_mode"] = opts.permission_mode  # kept when the task is reopened from disk
            if proposed:
                meta["proposed"] = True
            sess.set_meta(sid, title=title, task=meta)
        except OSError:
            pass  # the title is set again on the next save
        parent.ctx.state.setdefault("linked_sessions", []).append(sid)
        words, self.words = self.words, ""
        if not by_user:
            chat.ctx.state["msg_from"] = "brief"
        ok, err = app.send(prompt, sid=sid, note=guard.handed(parent.ctx, words))
        if not ok:
            return "", err or "could not start the session"
        app.bus.publish({"type": "sessions"})
        return sid, ""

    def _configure(self, chat: "Chat", prompt: str, opts: Any) -> list[str]:
        """The task's model and thinking level, in its own chat's choices (shown on its pills and saved with it)."""
        from alice import subagents
        from alice.subagents import capped

        notes: list[str] = []
        parent = self.chat.agent
        if opts.permission_mode:
            mode = capped(opts.permission_mode, parent.permissions.mode)
            notes.append(f"permission mode {mode}" + (f" (asked for {opts.permission_mode}, capped at yours: "
                                                      f"{parent.permissions.mode})" if mode != opts.permission_mode else ""))
        if opts.model:
            try:
                own = list(chat.router.chain("brain"))
            except KeyError:
                own = []
            chain = subagents.pick_chain(parent, chat.router, opts.model, own)
            chat.router.role_overrides["brain"] = chain
            notes.append(f"model {chain[0]}" + (f" ({opts.model})" if opts.model != chain[0] else ""))
        if opts.thinking == "default":
            chat.router.thinking_overrides.pop("brain", None)
            notes.append("thinking default")
        elif opts.thinking:
            chat.router.thinking_overrides["brain"] = opts.thinking
            notes.append(f"thinking {opts.thinking}")
        return notes

    def _ids(self) -> list[str]:
        """Sessions started from this chat: this run's list, and the tasks whose meta names this chat as parent (the
        list in memory is lost when the app restarts)."""
        ids = list(self.chat.ctx.state.get("linked_sessions", []))
        for sid, m in sess.load_meta().items():
            t = m.get("task") if isinstance(m, dict) else None
            if isinstance(t, dict) and t.get("parent") == self.chat.sid and sid not in ids:
                ids.append(sid)
        return ids

    def state_of(self, sid: str) -> str:
        """running (with how long it has been quiet), or how it ended."""
        live = self.app.find_chat(sid)
        if live is not None and live.busy:
            quiet = time.time() - live.last_step
            pending = (live.pending_model or {}).get("chain") or []
            later = f" (switches to model {pending[0]} when this turn ends)" if pending else ""
            if quiet >= QUIET_AFTER:
                return (f"running, but no step for {_ago(quiet)}: it may be stuck or waiting for an answer "
                        f"(action=stop stops it){later}")
            return "running" + later
        if live is not None and live.held is not None:
            return (f"waiting for its helpers: {', '.join(self.app._helpers(live)) or 'their results are coming in'}; its "
                    "report comes here when the last one is done (action=stop stops them)")
        outcome = live.outcome if live is not None and live.outcome else ""
        if not outcome:
            t = (sess.load_meta().get(sid) or {}).get("task")
            outcome = str(t.get("outcome") or "") if isinstance(t, dict) else ""
        at = self.app.resumer.planned(sid)
        if at:
            # Waiting for its usage limit: say when it wakes up and how to take it over, so a model switch resumes this
            # task instead of starting a stranger next to it that the old one later writes over (#1225).
            return (f"stopped at a short usage limit; it continues by itself at {time.strftime('%H:%M', time.localtime(at))}"
                    " (action=message with model= resumes it now with another model; action=stop cancels the wait)")
        if outcome == "limit":  # not busy, so its turn has ended and planned the resume it was going to plan
            return LIMIT_CANCELLED_TEXT
        return OUTCOME_TEXT.get(outcome, "finished/idle")

    def all_tasks(self, done: bool = False) -> list[dict[str, Any]]:
        """Every task in Focus with where it stands, whichever chat started it (the tasks tool)."""
        from alice import work

        rows = work.list_tasks(sess.load_meta(), set(self.app.running()), sess.sessions_dir(), done)
        return [self.app.task_status(t) for t in rows if t["id"] != self.chat.sid]

    def _may_steer(self, sid: str) -> bool:
        """A chat steers the tasks it started; the main chat, where the user asks about all of them, any task."""
        from alice import work

        return sid in self._ids() or (self.chat.sid == work.main_sid()
                                      and isinstance((sess.load_meta().get(sid) or {}).get("task"), dict))

    def linked(self) -> list[dict[str, str]]:
        meta = sess.load_meta()
        rows = []
        for sid in self._ids():
            rows.append({"id": sid, "title": str((meta.get(sid) or {}).get("title") or ""), "state": self.state_of(sid)})
        return rows

    def message(self, sid: str, text: str, model: str = "") -> str:
        """Send more instructions to a task; a finished or stopped one resumes with its own history. model: resume it
        with another model (#1225): the same task, id, history, folder and branch, only the model changes, so a model
        switch after a usage limit doesn't start a second task that knows nothing of the first one's work."""
        words, self.words = self.words, ""
        if not self._may_steer(sid):
            return "no such session was started from this chat"
        note = guard.handed(self.chat.ctx, f"{FOCUS_NOTE}\n{words}" if words else FOCUS_NOTE)
        live = self.app.find_chat(sid)
        from alice.modes.policy import current_mode, stricter

        # Opened to be looked at only when this chat may not act itself
        other = live or (self.app.chat_for(sid) if current_mode(self.chat.ctx) in ("guide", "dry_run") else None)
        if other is not None and stricter(self.chat.ctx, other.ctx):
            if live is None:
                self.app._drop_if_idle(other)
            return (f"not sent: this chat is in {current_mode(self.chat.ctx)} mode, which only shows, and that task acts on the computer. "
                    "The user can write to it themselves or switch this chat to Drive mode")
        before = self.state_of(sid)
        switched = ""
        if model.strip() and live is not None and live.busy:
            # Running (#1398): the message joins its current work now and the model takes over when this turn ends,
            # never in the middle of a model call or a tool step, in the same task with the same history.
            try:
                chain = self._chain_for(live, model.strip(), text)
            except ToolError as e:
                return str(e)
            ok, err = self.app.send(text, sid=sid, note=note)
            if not ok:
                return err or "could not send"
            self.last_send = "it was running: the message joins its current work; " + self.app.request_model(live, chain)
            return ""
        undo: Callable[[], None] | None = None
        if model.strip():
            chat = self.app.chat_for(sid)
            if chat is None:
                return f"the limit of {self.app.MAX_BACKGROUND} background chats is reached; try again when one finishes"
            undo = self._switch_undo(chat)
            try:
                switched = self._switch_model(chat, model.strip(), text)
            except ToolError as e:
                if chat is not self.app.chat:
                    self.app._drop_if_idle(chat)  # opened only for the pick: close it again
                return str(e)
        # The task reads it as more about its own job, not a new one: a message from the main chat made a task drop
        # what it was doing for whatever the message mentioned (#1390).
        ok, err = self.app.send(text, sid=sid, note=note)
        if not ok:
            if undo is not None:
                undo()  # nothing was sent: the task keeps the model it had, not one the next resume would use unasked
            return err or "could not send"
        how = f" with model {switched}" if switched else ""
        self.last_send = ("it was running: the message joins its current work" if live is not None and live.busy
                          else f"it had {before}; it started a new turn{how} in the same task with this message and its result "
                               "comes here when it ends")
        return ""

    def _switch_undo(self, chat: "Chat") -> Callable[[], None]:
        """Puts the task chat's model back as it is now (#1284: a switch stayed after its message failed to send)."""
        overrides = chat.router.role_overrides
        had, brain, pending = "brain" in overrides, overrides.get("brain"), chat.pending_model

        def undo() -> None:
            if had:
                overrides["brain"] = brain
            else:
                overrides.pop("brain", None)
            chat.pending_model = pending
            self.app.publish_status(chat.sid)
            if chat is not self.app.chat:
                self.app._drop_if_idle(chat)  # opened only for this message: close it again

        return undo

    def _switch_model(self, chat: "Chat", want: str, prompt: str) -> str:
        """The task chat's own model, as if picked from its model menu; returns the model it starts with."""
        chain = self._chain_for(chat, want, prompt)
        chat.router.role_overrides["brain"] = chain
        chat.pending_model = None  # a change asked for while it ran is replaced by this one
        self.app.publish_status(chat.sid)
        return str(chain[0])

    def _chain_for(self, chat: "Chat", want: str, prompt: str) -> list[str]:
        """The model order `want` means for the task chat. A provider:model is kept as asked (pinned, like a pick by
        hand); "mine" is this chat's own model order; small/medium/large/auto/a role pick a chain. An unknown model is
        refused here, before anything changes."""
        from alice import subagents

        if want.lower() == "mine":  # this chat's own model now: the user switched it here and said "continue"
            try:
                chain = list(self.chat.router.chain("brain"))
            except KeyError:
                chain = []
            if not chain:
                raise ToolError("this chat has no model to give the task")
        elif ":" in want:
            try:
                parse_ref(want)
                known = bool(chat.router.chain(want))
            except (KeyError, ValueError):
                known = False
            if not known:
                raise ToolError(f"no model '{want}': use small, medium or large, auto, a role name or provider:model")
            chain = [want]
        else:
            try:
                own = list(chat.router.chain("brain"))
            except KeyError:
                own = []
            chain = subagents.pick_chain(self.chat.agent, chat.router, want, own)
        return [str(r) for r in chain]

    def stop(self, sid: str) -> str:
        """Stop a session started from this chat (the same as its Stop button). "" if stopped, else why not. A task
        waiting for its usage limit to reset isn't running, but its automatic resume is cancelled: otherwise it would
        wake up later and write next to whoever took its work over (#1225)."""
        self.last_stop = ""
        if sid not in self._ids():
            return "no such session was started from this chat"
        live = self.app.find_chat(sid)
        if live is not None and live.held is not None and not live.busy:
            self.app.stop(sid)
            self.last_stop = "it was waiting for its helpers; they are stopped and no report comes"
            return ""
        if live is None or not live.busy:
            planned = bool(self.app.resumer.planned(sid))
            if self.app.stop_wait(sid):  # the planned resume, or a wait whose plan was already gone (#1272)
                self.last_stop = ("it was waiting for its usage limit; that automatic resume is cancelled and it stays "
                                  "stopped" if planned else
                                  "its usage-limit wait had already been cancelled, so nothing would continue it; it is "
                                  "now marked stopped")
                return ""
            return f"it is not running ({self.state_of(sid)})"
        self.app.stop(sid)
        return ""


class AppState:
    MAX_BACKGROUND = 8  # number of chats that can run concurrently in the background
    # Message ids send_once remembers: the phone's outbox retries its oldest message first, so a lost answer is
    # retried long before hundreds of newer sends push its id out.
    SENT_IDS_MAX = 512
    STOP_GRACE = 10.0  # seconds to wait for job abandonment after Stop

    def __init__(self, cfg: Config, cwd: Path, mode: str, provider_factory=None):
        self.cfg = cfg
        self.bus = EventBus()
        from alice.app.reply_notify import Presence, ReplyNotifier
        from alice.app.wake_host import WakeHost
        from alice.app.watches import Watches

        # A finished reply or task notifies you when no ALICE page is in front (#1018); pages report via /api/focus.
        self.presence = Presence()
        self.reply_notify = ReplyNotifier(cfg.data, self.bus.publish, self.presence)
        self.watches = Watches(self)
        self.wakes = WakeHost(self)
        if hosts.place() == hosts.WEB:
            from alice.app.web_notify import WebNotify

            self.web_notify = WebNotify(self.bus, self.presence).start()
        self.router = Router(cfg, provider_factory=provider_factory,
                             on_event=lambda s: self.bus.publish({"type": "route", "text": str(s), "level": level_of(s)}))
        # Models picked by hand persist across restarts: previously they reverted to Automatic on every update. The
        # main model always did; the other roles (quick tasks, voice, images) only lasted until a restart.
        # The main model's is the default for new chats (#1213): [agent] default_model, else the older pinned_brain.
        for role in PINNABLE_ROLES:
            pin = default_model(cfg.agent) if role == "brain" else str(cfg.agent.get(pin_key(role)) or "")
            if pin.partition(":")[0] in self.router.providers_cfg and pin.partition(":")[2]:
                self.router.role_overrides[role] = [pin]
        self.decider = Decider.from_config(cfg, self.router)
        self.pc_keys = PcKeys(self._keys_changed)  # on the web: the keys of the person's own computer
        if hosts.place() == hosts.WEB:  # and the memory they share with it
            # here only: the sync modules bring the cryptography library, which a computer's start doesn't need
            from alice.app.web_notes import WebNotes

            self.web_notes = WebNotes(cfg)
        from alice.prompts import prune_scratch

        threading.Thread(target=prune_scratch, daemon=True, name="alice-scratch").start()  # model's old throwaway files
        from alice import give_back

        self.resting = give_back.track(RestingWindow(self.bus))
        self.tools = all_tools(cfg, lambda s: self.bus.publish({"type": "info", "text": str(s), "level": level_of(s)}))
        self.teams: dict[str, Any] = {}
        self.core_busy: Callable[[], bool] | None = None  # does the core carry out a scheduled job (set by the core)
        self.desktop_lock = DesktopLock()
        from alice.safety.killswitch import global_kill_switch

        global_kill_switch.register_callback(self._esc_twice)
        self._mcp_servers: list[Any] = []
        self._key_checks: dict[str, dict[str, str]] = {}  # key name -> the last try of the key saved under it (#1147)
        self._chats_lock = threading.RLock()
        self.background: dict[str, Chat] = {}  # chats that continue running after navigating away from foreground
        self._live_voice: Any = None
        self.hey_alice: Any = None  # "Hey Alice" as a second way into Live's chat (alice/voice/one_alice.py), set by the core
        self.live: Chat | None = None  # ALICE Live's own chat (#1546), made on first use and kept open
        self._report_lock = threading.Lock()  # a task's answer is marked reported once (_report_to_parent, #1400)
        self._reports_coming: dict[str, int] = {}  # chat -> reports of its tasks on their way to it (_tell_parent)
        # Deleted chats: prevent a Chat still in memory from saving them back to disk (a deleted chat used to reappear
        # on startup).
        self.deleted_sids: set[str] = set()
        self._on_the_way: list[tuple[str, str]] = []  # (chat, report) that deliver() is trying to hand over
        self.moving: set[str] = set()  # chats on their way to or from the cloud: nothing is written in them (chat_move.py)
        # client_message_id -> digest of the message it carried, for the last SENT_IDS_MAX sends (send_once, #1273).
        self._sent_ids: OrderedDict[str, str] = OrderedDict()
        self._sent_ids_lock = threading.Lock()
        # A mode given for this run (`alice app --mode yolo`) is what new chats start with until the app closes; the
        # usual start (the hosts pass start_mode) reads Settings' default each time, so a change there counts at once.
        self._mode_override = mode if mode in MODES and mode != start_mode(cfg) else ""
        self.chat = Chat(self, cwd, mode)
        self.token = secrets.token_urlsafe(24)
        self.account_name = ""  # on the web: what the account calls the person (alice/app/web_host.py)
        self.core: Any = None  # and the core that runs beside this
        # Preview URL key is separate: even if site code inspects it, it can only read project files.
        self.preview_token = secrets.token_urlsafe(18)
        self.allowed_hosts = {"127.0.0.1", "localhost"}  # LAN address is added in phone server
        self.watch_store = None  # phone server: watch data is written here
        self.quick_pending: dict[str, Any] | None = None  # text/image to fill when opening quick bar
        self.update: Any = None  # alice.updater.UpdateInfo: new version found at startup/in background
        self.restart_hook: Any = None  # when running inside host (alice/app/host.py), this is the host restart hook
        self._update_lock = threading.Lock()
        self._update_stop = threading.Event()  # stop background update loop on shutdown
        from alice.limitwait import Resumer

        # Chats and tasks stopped by a short (5-hour) usage limit continue by themselves after it resets (#966).
        self.resumer = Resumer(lambda sid, text: self.send(text, sid=sid, background=True)[0],
                               busy=lambda sid: bool((c := self.find_chat(sid)) is not None and c.busy),
                               on_done=self._resume_done)
        self._update_waits = (10.0, 60.0)  # initial check, subsequent rounds (s)
        self._stt = None
        self._stt_keys: int | None = None  # what the transcriber was made for; None: nobody made it here
        # MCP servers (npx launched ones can be slow) should not block the UI. Servers belong to the app, not chat:
        # a closing chat should not terminate them; their tools should pass to subsequent chats as well.
        self.run_in_worker(self._attach_mcp)
        self._start_cliproxy()
        self._open_main()

    def _open_main(self) -> None:
        """ALICE (the main chat) is one chat: at start ALICE opens it instead of a new one (work.main_sid)."""
        from alice import work

        try:
            sid = work.main_sid()
            if not sid:  # the first time: the chat the user was writing in becomes Everything
                files = sorted(sess.sessions_dir().glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
                sid = work.pick_main([f.stem for f in files[:60] if f.stem != sess.LIVE_SID],
                                     sess.load_meta()) or self.chat.sid
                work.set_main(sid)
            if sid == self.chat.sid:
                return
            if (sess.sessions_dir() / f"{sid}.json").exists():
                self.resume(sid)
            else:  # Everything has no message yet (or its file was deleted): an empty chat under the same id
                self.chat.switch_to(sid)
        except Exception:  # noqa: BLE001 - a new chat is better than no app
            log_error()

    def _watch_quota(self) -> None:
        """Notify once if subscription quota is about to run out (alice/quota_watch.py). [cliproxy] quota_warn = false
        disables this."""
        try:
            if not bool((self.cfg.data.get("cliproxy", {}) or {}).get("quota_warn", True)):
                return
            if getattr(self, "_quota_watch", None) is None:
                from alice.quota_watch import QuotaWatch

                # its own event, not "info": the app shows it as one quiet line over the message box (a
                # limit notice), not as a note in the chat
                self._quota_watch = QuotaWatch(lambda s: self.bus.publish({"type": "quota", "text": s}))
            self._quota_watch.maybe_check()
        except Exception:  # noqa: BLE001 - warning should not break turn completion
            pass

    def _start_cliproxy(self) -> None:
        """If local Claude Code proxy (CLIProxyAPI) is installed, automatically start it on launch."""
        try:
            cl = self.cfg.data.get("cliproxy", {}) or {}
            if not bool(cl.get("auto_start", True)):
                return
            from alice.app import cliproxy

            cliproxy.start_in_background(install=bool(cl.get("auto_install", True)),
                                         version=str(cl.get("version") or ""))
        except Exception:  # noqa: BLE001 - if proxy is missing, ALICE startup should not be affected
            pass

    def _attach_mcp(self) -> None:
        chat = self.chat
        before = set(chat.agent.tools)
        attach_mcp(chat.agent, chat.ctx, emit=lambda s: self.bus.publish({"type": "info", "text": str(s), "level": level_of(s)}))
        self._mcp_servers = chat.ctx.state.pop("mcp_servers", [])
        added = [t for n, t in chat.agent.tools.items() if n not in before]
        self.tools = self.tools + added
        with self._chats_lock:
            for c in self._open_chats():
                for t in added:
                    c.agent.tools.setdefault(t.name, t)

    # ------------------------------------------------------------------ MCP servers from Settings → Tools (#1158)
    def mcp_view(self) -> dict[str, Any]:
        from alice.mcp import tool_prefix

        running = {s.name for s in self._mcp_servers}
        out = []
        for name, spec in ((self.cfg.data.get("mcp") or {}).get("servers") or {}).items():
            if not isinstance(spec, dict):
                continue
            pre = tool_prefix(name)
            at = {"url": str(spec["url"]), "key": bool(spec.get("headers"))} if spec.get("url") else {}
            out.append({**at, "name": name, "command": str(spec.get("command", "")),
                        "args": [str(a) for a in spec.get("args") or []], "enabled": spec.get("enabled", True) is not False,
                        "running": name in running, "tools": sum(1 for t in self.agent.tools if t.startswith(pre))})
        return {"servers": out}

    def mcp_add(self, d: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Start the server first (one reached by its address: sign in to it) and list its tools: only one that answers is
        written to config.toml, and its tools join every open chat at once, without a restart."""
        from alice import mcp, mcp_login
        from alice.config import set_env_value

        name = str(d.get("name", "")).strip()
        secrets: dict[str, str] = {}
        if url := str(d.get("url", "")).strip():
            spec = mcp.remote_spec(name, url, str(d.get("key", "")), secrets)
        else:
            spec = mcp.server_spec(name, str(d.get("command", "")), d.get("args", ""), d.get("env", ""), secrets)
        servers = (self.cfg.data.get("mcp") or {}).get("servers") or {}
        if name in servers or any(t.startswith(mcp.tool_prefix(name)) for t in self.agent.tools):
            return {"ok": False, "error": _("there is already a server named {name}", name=name)}, 400
        if other := mcp.same_key(name, spec, servers):
            return {"ok": False, "error": _("{name} is too close to the name of your server {other}: both keys would be kept "
                                            "under one name. Choose another name.", name=name, other=other)}, 400

        def forget() -> None:
            for k in secrets:
                set_env_value(k, "")
            if url:
                mcp_login.forget(name)

        try:
            for k, v in secrets.items():
                set_env_value(k, v)
            srv, made = self._mcp_connect(name, spec)
        except Exception as e:  # noqa: BLE001 - whatever the server did, the answer says why and nothing is kept
            forget()
            return {"ok": False, "error": _("{name} didn't start: {error}", name=name, error=str(e)[:300])}, 400
        try:
            mcp.save_server(name, spec)
        except (ValueError, OSError) as e:
            srv.close()
            forget()
            return {"ok": False, "error": str(e)[:300]}, 400
        self.cfg.data.setdefault("mcp", {}).setdefault("servers", {})[name] = spec
        self._mcp_join(srv, made)
        return {"ok": True, "tools": [t.name for t in made]}, 200

    def _mcp_connect(self, name: str, spec: dict[str, Any], again: bool = False) -> tuple[Any, list[Any]]:
        """Start a server, with a sign-in in the browser when it asks for one. again: sign in even so."""
        from alice import mcp, mcp_login, places
        from alice.mcp_http import NeedsSignIn
        from alice.resources import idle_seconds

        def go() -> tuple[Any, list[Any]]:
            taken = {t for t in self.agent.tools if not t.startswith(mcp.tool_prefix(name))}  # its own are about to be replaced
            return mcp.connect(name, {**spec, "timeout": 30}, taken, idle_seconds(self.cfg, "mcp_idle_close"))

        challenge = ""
        if not again:
            try:
                return go()
            except NeedsSignIn as e:
                if spec.get("headers"):
                    raise ValueError(_("the server didn't accept the key")) from e
                if places.is_limited():
                    raise ValueError(_("this server wants a sign-in in the browser, which works in ALICE on your computer")) from e
                challenge = e.challenge
        mcp_login.sign_in(name, spec["url"], challenge)
        return go()

    def mcp_signin(self, d: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Sign in (again) to a server that is already in config.toml."""
        name = str(d.get("name", "")).strip()
        spec = ((self.cfg.data.get("mcp") or {}).get("servers") or {}).get(name)
        if not isinstance(spec, dict) or not spec.get("url") or spec.get("headers"):
            return {"ok": False, "error": _("no such server: {name}", name=name)}, 404
        try:
            srv, made = self._mcp_connect(name, spec, again=True)
        except Exception as e:  # noqa: BLE001 - the answer says why; the one that runs goes on with its old sign-in
            return {"ok": False, "error": _("{name} didn't start: {error}", name=name, error=str(e)[:300])}, 400
        self._mcp_leave(name)
        self._mcp_join(srv, made)
        return {"ok": True, "tools": [t.name for t in made]}, 200

    def _mcp_join(self, srv: Any, made: list[Any]) -> None:
        self._mcp_servers.append(srv)
        self.tools = self.tools + made
        with self._chats_lock:
            for c in self._open_chats():
                for t in made:
                    c.agent.tools.setdefault(t.name, t)

    def mcp_remove(self, d: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Stop the server, take its tools out of every chat and its table out of config.toml."""
        from alice import mcp_login
        from alice.config import remove_config_section, set_env_value
        from alice.mcp import own_keys

        name = str(d.get("name", "")).strip()
        servers = (self.cfg.data.get("mcp") or {}).get("servers") or {}
        if name not in servers:
            return {"ok": False, "error": _("no such server: {name}", name=name)}, 404
        if not remove_config_section(f"mcp.servers.{name}"):
            # written by hand in another shape (an inline table, a [mcp.servers] block): the file is the user's
            return {"ok": False, "error": _("{name} is written by hand in config.toml; remove it there", name=name)}, 400
        for k in sorted(own_keys(name, servers)):
            set_env_value(k, "")
        spec = servers.pop(name, None) or {}
        if spec.get("url"):
            mcp_login.forget(name)
        self._mcp_leave(name)
        return {"ok": True}, 200

    def _mcp_leave(self, name: str) -> None:
        from alice.mcp import tool_prefix

        for srv in [s for s in self._mcp_servers if s.name == name]:
            srv.close()
            self._mcp_servers.remove(srv)
        pre = tool_prefix(name)
        self.tools = [t for t in self.tools if not t.name.startswith(pre)]
        with self._chats_lock:
            for c in self._open_chats():
                for n in [n for n in c.agent.tools if n.startswith(pre)]:
                    del c.agent.tools[n]

    # Foreground chat: endpoints and other modules (quick bar, phone) operate through these.
    @property
    def agent(self) -> Agent:
        return self.chat.agent

    @property
    def ctx(self) -> ToolContext:
        return self.chat.ctx

    @property
    def ui(self) -> AppUI:
        return self.chat.ui

    @property
    def sid(self) -> str:
        return self.chat.sid

    @property
    def _queued(self) -> Any:
        return self.chat.queued

    @_queued.setter
    def _queued(self, v: Any) -> None:
        self.chat.queued = v

    def run_in_worker(self, fn, wait: float | None = None) -> None:
        self.chat.run(fn, wait)

    def running(self) -> list[str]:
        """Chats still running in the background (marked in the sidebar)."""
        with self._chats_lock:
            return [sid for sid, c in self.background.items() if c.busy or c.working]

    # ------------------------------------------------------------------ chat by device
    # Desktop, quick bar, and phone share the same app state, but each can display its own chat. Previously
    # there was only a single "foreground chat": opening a new chat on phone switched the PC screen as well, and
    # switching chats on PC routed phone messages to it (Nov 7). If request carries a sid, work is done in that chat;
    # if different from foreground, it runs in the background without changing the PC screen.
    _SID_RX = re.compile(r"[\w-]{6,64}")

    def new_mode(self) -> str:
        """The permission mode a new chat starts with (#1207): the mode given for this run, else the default."""
        return self._mode_override or start_mode(self.cfg)

    def find_chat(self, sid: str) -> "Chat | None":
        with self._chats_lock:
            if sid == self.chat.sid:
                return self.chat
            if sid == sess.LIVE_SID:
                return self.live
            return self.background.get(sid)

    def _open_chats(self) -> list["Chat"]:
        """Every chat open now: the front one, those working in the background and ALICE Live's."""
        return [self.chat, *self.background.values(), *([self.live] if self.live is not None else [])]

    @property
    def live_voice(self) -> Any:
        """The Live bar's microphone going straight to the live voice model; made on first use."""
        with self._chats_lock:
            if self._live_voice is None:
                from alice.app.live_voice import LiveVoice

                self._live_voice = LiveVoice(self)
            return self._live_voice

    def live_chat(self) -> "Chat":
        """ALICE Live's own chat (#1546): made on first use from its saved file and kept open, so what the bar sends
        never runs in the chat in front and the bar's mode is its own. It stays out of the chat list (sess.LIVE_SID)."""
        with self._chats_lock:
            if self.live is None or self.live.abandoned:
                loaded = sess.load(sess.LIVE_SID)
                cwd = sess.opened_cwd(sess.LIVE_SID) or Path.home()
                self.live = Chat(self, cwd, self.new_mode(), sid=sess.LIVE_SID,
                                 messages=loaded[1] if loaded else None, live=True)
                self.live.agent.keeps_on = True  # "ben dur diyene kadar devam et"
                meta = sess.load_meta().get(sess.LIVE_SID) or {}
                if meta.get("confirm_each"):  # ask before each step, chosen in the bar (#1560)
                    self.live.ctx.state["confirm_each"] = True
                if meta.get("live_mode"):  # the mode chosen in the bar last time
                    from alice.modes.policy import set_mode

                    try:
                        set_mode(self.live.ctx, str(meta["live_mode"]))
                    except ValueError:
                        pass  # a mode this version doesn't have: the default stays
                if not meta.get("title"):
                    sess.set_meta(sess.LIVE_SID, title="ALICE Live", live=True)
            if not self.live.busy:
                self._live_models(self.live.router)
            return self.live

    def _live_models(self, router: Any) -> None:
        """Live answers with the models of Settings as they are now. The bar has no model menu, so the one that was the
        default when Live's chat was first made stayed for good, and once it was gone every request ended there."""
        router.role_overrides = {role: list(refs) for role, refs in self.router.role_overrides.items()}
        router.task_fallback = True  # and when that one can't answer, another does: nobody can pick one in the bar

    def chat_for(self, sid: str, room: bool = True) -> "Chat | None":
        """Live chat for sid; otherwise opens background chat from disk (or creates new). Returns None if no room for
        one more that works (room=False: it is only looked at or set)."""
        if not self._SID_RX.fullmatch(sid or ""):
            return None
        if sid == sess.LIVE_SID:
            return self.live_chat()
        with self._chats_lock:
            live = self.find_chat(sid)
            if live is not None:
                return live
            if room and len(self.running()) >= self.MAX_BACKGROUND:
                return None
            loaded = sess.load(sid)
            # A saved chat opens in its own directory: even if the user switched to another project, PR watch tasks
            # are executed in that chat's repository.
            cwd = (sess.opened_cwd(sid) if loaded else None) or self.ctx.cwd
            if not loaded:  # deleted in one tab and written to in another: it is a new chat now, and it is kept
                self.deleted_sids.discard(sid)
            # Its own mode and model come back from its file; a new one starts with the defaults, not with whatever the
            # computer's front chat has (#1207, #1213).
            chat = Chat(self, cwd, self.new_mode(), sid=sid, messages=loaded[1] if loaded else [])
            self._relink_task(chat)
            self.background[sid] = chat
            return chat

    @contextmanager
    def at(self, sid: str = "", keep: bool = False) -> Iterator[Chat]:
        """The chat a page's request is about: the one that page shows (sid), or the front chat without one. Several tabs
        and devices show different chats at once; what is pressed in one must never reach the chat of another. A chat
        that isn't open is opened from its file and closed again after. keep: the request changed something that a new
        chat without a message can't have saved, so it stays open and its first message finds it.
        BadRequest: that can't be a chat."""
        if not sid:
            yield self.chat
            return
        if not self._SID_RX.fullmatch(sid):
            raise BadRequest(400, _("no such chat"))
        with self._chats_lock:
            opened = self.find_chat(sid) is None
            chat = self.chat_for(sid, room=False)
            if chat is None:
                raise BadRequest(400, _("no such chat"))
            chat.holds += 1
            chat.passing = chat.passing or opened
        try:
            yield chat
        finally:
            with self._chats_lock:
                chat.holds -= 1
                if keep and not (sess.sessions_dir() / f"{sid}.json").exists():
                    chat.passing = False
                last = chat.passing and not chat.holds  # not "who opened it": another request may still be at it then
            if last:
                self._drop_if_idle(chat)

    def _relink_task(self, chat: Chat) -> None:
        """A task chat reopened from its file still reports to the chat that started it: after a "message" to a finished
        task (or an app restart, or a Stop that hung) its next result used to go nowhere (#966)."""
        sid = chat.sid
        meta = sess.load_meta().get(sid) or {}
        task = meta.get("task") if isinstance(meta, dict) else None
        if not (isinstance(task, dict) and task.get("parent") and task["parent"] != sid):
            return
        chat.router.task_fallback = bool(self.cfg.agent.get("task_model_fallback", True))
        chat.ctx.state["report_to"] = task["parent"]
        if task.get("proposed"):
            chat.ctx.state["proposed"] = True
        if isinstance(task.get("works"), dict):
            chat.ctx.state.update(task["works"])
        chat.ctx.state["report_title"] = str(meta.get("title") or sid)
        chat.told = str(task.get("outcome") or "") if task.get("outcome") in TOLD else ""
        # the mode saved with it (a pick on its own pill), else the one ALICE picked when it started it
        picked = str(sess.load_extra(sid).get("permission_mode") or task.get("permission_mode") or "")
        link_task(self, chat, str(task["parent"]), str(meta.get("title") or sid), mode=picked if picked in MODES else "")

    def picture(self, sid: str, at: str, n: str) -> str:
        """One picture of one of the user's messages in that chat (chat_pictures.py), or ""."""
        if not sid or sid == self.chat.sid:
            messages = self.agent.messages
        elif (live := self.find_chat(sid)) is not None:
            messages = live.agent.messages
        else:
            loaded = sess.load(sid) if self._SID_RX.fullmatch(sid) else None
            messages = [{"role": "system"}, *loaded[1]] if loaded else []
        if not (at.isdecimal() and n.isdecimal() and int(at) < len(messages)):
            return ""
        return chat_pictures.data_url(messages[int(at)], int(n))

    def history_for(self, sid: str = "") -> list[dict[str, Any]]:
        """History to display: sid's live chat or record from disk; foreground chat if sid is not provided."""
        from alice import work

        if not sid or sid == self.chat.sid:
            return display_history(self.agent.messages, self.agent.tools, sess.load_archive(self.chat.sid),
                                   work.feed_for(self.chat.sid)) + _queued_items(self.agent)
        live = self.find_chat(sid)
        if live is not None:
            return display_history(live.agent.messages, live.agent.tools, sess.load_archive(live.sid),
                                   work.feed_for(live.sid)) + _queued_items(live.agent)
        try:
            loaded = sess.load(sid) if self._SID_RX.fullmatch(sid) else None
        except sess.ChatClosed as e:
            return [{"type": "info", "text": str(e)}]
        if not loaded:
            return []
        return display_history([{"role": "system", "content": ""}, *loaded[1]], self.agent.tools,
                               sess.load_archive(loaded[0]), work.feed_for(loaded[0]))

    # ------------------------------------------------------------------ chat switching
    @staticmethod
    def _at_work(chat: Chat) -> bool:
        """Its turn, its helpers, or a background command whose end it still has to hear about."""
        return chat.busy or chat.working or shell.pending(chat.ctx)

    def _make_room(self) -> str | None:
        """Move foreground chat to background if it is at work or a request holds it. None: the front chat is free to
        be reused. Returns error string if no room."""
        if not self._at_work(self.chat):
            if not self.chat.holds:
                return None
            # A request is in the middle of working with it: it must not turn into another chat under its hands.
            self.background[self.chat.sid] = self.chat
            self.chat.passing = True  # the last of those requests closes it
            return ""
        if len(self.running()) >= self.MAX_BACKGROUND:
            return _("the limit of {n} background chats is reached; you can't switch to a new one until one finishes",
                     n=self.MAX_BACKGROUND)
        self.background[self.chat.sid] = self.chat
        try:
            self.chat.save()  # show in sidebar even if its first step has not finished
        except OSError:
            pass  # saved again after the first step
        return ""

    def _swap_in(self, chat: Chat, old_busy: bool) -> None:
        """Bring new chat to front. If old front is idle, close it; if running, _make_room moved it to background."""
        old = self.chat
        self.chat = chat  # it keeps its own permission mode and model (#1207, #1213)
        if not old_busy and old is not chat:
            old.close()

    def read_only(self, sid: str) -> str:
        """Why nothing can be written in this chat, for the user, or "" when it can: it went on in the cloud, or it is
        on its way there right now (#1055)."""
        if sid in self.moving:
            return _("This chat is moving right now.")
        if moves.marks(sid)["moved_to"]:
            return _("This chat continues in the cloud. Here it can only be read.")
        return ""

    def delete_session(self, sid: str) -> dict[str, Any]:
        """Delete chat from history: file, archive, rewind checkpoints and title. (The memory is the beyin vault: what
        the chat wrote there are notes, which stay; they are deleted on the Memory page.)"""
        f = sess.sessions_dir() / f"{sid}.json"
        if not sid or f.parent != sess.sessions_dir() or not f.exists():
            return {"ok": True}
        from alice.tools import monitor, workflow

        workflow.stop_session(sid)
        monitor.stop_chat(sid)
        self.wakes.wakes.drop_chat(sid)
        self.deleted_sids.add(sid)
        self.resumer.cancel(sid)  # else the chat came back when its usage limit was over
        live = self.find_chat(sid)
        if live is not None:  # its helpers went on, unseen, and their report started a turn in a chat that is gone
            from alice import subagents

            for s in list(subagents.registry(live.ctx).values()):
                subagents.stop(s)
            self._retire(live)
        f.unlink(missing_ok=True)
        sess.archive_path(sid).unlink(missing_ok=True)
        sess.checkpoints_path(sid).unlink(missing_ok=True)
        sess.delete_pictures(sid)
        sess.delete_copies(sid)
        sess.forget_name(sid)
        traces.delete(sid)  # its model call trace and the snapshots only it used (#1779)
        sess.set_meta(sid, title="", pinned=False, auto_title="", moved_to=None, moved_from=None)
        self.bus.publish({"type": "chat_deleted", "id": sid})  # a window that shows it goes on in a new one: this one saves nothing more
        return {"ok": True}

    def _retire(self, chat: Chat) -> None:
        """Close a deleted chat that is not running a turn: nothing of it (a command, a report it waits for) goes on."""
        with self._chats_lock:
            if chat.busy or (chat is self.chat and not self._at_work(chat)):
                return  # an idle front chat stays: the window goes on in a new one with it
            chat.abandoned = True
            chat.held = None
            self.background.pop(chat.sid, None)
            if chat is self.live:
                self.live = None
            if chat is self.chat:
                self.chat = Chat(self, chat.ctx.cwd, self.new_mode())
        chat.close()

    def clear_session(self, sid: str = "") -> dict[str, Any]:
        """/clear: empty this chat in place. Its messages, the model's context, the summarized archive, rewind
        checkpoints and usage go; its id, folder, permission mode, model choice and a name the user gave it stay. Before
        (Dec 16), /clear opened a new empty chat and the one it was typed in kept everything."""
        sid = sid or self.chat.sid
        if not self._SID_RX.fullmatch(sid or ""):
            return {"ok": False, "error": _("this chat is not open")}
        if closed := self.read_only(sid):
            return {"ok": False, "error": closed}
        with self._chats_lock:
            chat = self.find_chat(sid)
            if chat is not None and (chat.busy or chat.working or shell.pending(chat.ctx)):
                return {"ok": False, "error": _("stop the current job first")}
            if chat is not None:
                from alice.app import live as live_bar

                live_bar.guide_control(chat, "stop")
                agent = chat.agent
                agent.reset()
                agent.stats = {k: 0 for k in agent.stats}
                agent.usage_models, agent.usage_tools = {}, {}
                agent.checkpoints = {}
                for k in ("subagents", "subagent_ids", "workflows", "workflow_budget"):
                    chat.ctx.state.pop(k, None)
                chat.started = time.time()
                chat._ckpt_sig = (0, 0)
        sess.archive_path(sid).unlink(missing_ok=True)
        sess.checkpoints_path(sid).unlink(missing_ok=True)
        sess.delete_pictures(sid)
        sess.delete_copies(sid)
        sess.forget_name(sid, own=False)
        traces.delete(sid)
        sess.set_meta(sid, auto_title="")  # the next first request names it again; a name the user gave stays
        if chat is not None:
            chat.save()
            chat._titled = False
        elif (sess.sessions_dir() / f"{sid}.json").exists():  # a saved chat that isn't open: its file is emptied
            kept = {k: v for k, v in sess.load_extra(sid).items() if k in ("settings", "permission_mode")}
            sess.save(sid, [{}], sess.saved_cwd(sid) or self.ctx.cwd, kept)
        self.bus.publish({"type": "cleared", "sid": sid})  # every page showing this chat empties it
        return {"ok": True, "sid": sid}

    def new_session(self, sid: str = "") -> str | None:
        """New chat, in the folder of the chat the page shows (sid; the front one without). Returns error text if any."""
        shown = self.find_chat(sid) if sid else self.chat
        cwd = shown.ctx.cwd if shown is not None else sess.saved_cwd(sid)
        err = self._new_session()
        if not err and cwd is not None and cwd != self.ctx.cwd and cwd.is_dir():
            self.set_cwd(cwd, self.chat)
        return err

    def _new_session(self) -> str | None:
        with self._chats_lock:
            err = self._make_room()
            if err:
                return err
            if err is None:  # foreground is idle: continue using the same agent (and browser connection)
                self.ctx.state.pop("team", None)  # team continues running as a project (Projects page)
                self.chat.switch_to(sess.new_session_id())
                return None
            self._swap_in(Chat(self, self.ctx.cwd, self.new_mode()), old_busy=True)
        return None

    def resume(self, sid: str) -> bool:
        if not sid or sid == sess.LIVE_SID:  # sess.load("") opens the latest chat: empty ID is not "that chat"
            return False  # ALICE Live's chat is read in the bar, never opened in front (#1546)
        with self._chats_lock:
            if sid == self.chat.sid:
                return True
            if sid in self.background:  # return to chat running in background: from live instance, not disk
                target = self.background.pop(sid)
                busy = self._at_work(self.chat) or bool(self.chat.holds)
                if busy and self._make_room():
                    self.background[sid] = target
                    return False
                self._swap_in(target, old_busy=busy)
                return True
            loaded = sess.load(sid)
            if not loaded:
                return False
            sid, msgs = loaded
            err = self._make_room()
            if err:
                return False
            if err is None:
                self.chat.switch_to(sid, msgs)
                self._relink_task(self.chat)  # a task stays one, with its chat's mode over it, wherever it is opened
                return True
            self._swap_in(Chat(self, sess.opened_cwd(sid) or self.ctx.cwd, self.new_mode(), sid=sid,
                               messages=msgs), old_busy=True)
            self._relink_task(self.chat)
            self.chat.apply_channel()
            return True

    def _finished(self, chat: Chat) -> None:
        """Chat's turn finished (in its own thread). If not foreground, it has no more work: closed."""
        self._watch_quota()
        with self._chats_lock:
            chat.queued = False
            # A command still running for this chat: closing would kill it, its end comes as a new turn.
            if chat is self.chat or chat is self.live or shell.pending(chat.ctx) or chat.working:
                return
            self.background.pop(chat.sid, None)
        chat.close()

    def procs_view(self, sid: str = "") -> dict[str, Any]:
        chat = self.find_chat(sid) if sid else self.chat
        return {"procs": shell.procs_view(chat.ctx) if chat is not None else []}

    def procs_action(self, what: str, d: dict[str, Any]) -> dict[str, Any]:
        """Status bar: move the running commands to the background, stop one, read its output."""
        sid = str(d.get("sid") or "")
        chat = self.find_chat(sid) if sid else self.chat
        if chat is None:
            return {"ok": False, "error": _("this chat is not open")}
        if what == "background":
            return {"ok": True, "moved": shell.background_foreground(chat.ctx, "user")}
        try:
            pid = int(d.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        proc = chat.ctx.state.get("bg_procs", {}).get(pid)
        if what == "output":
            return {"ok": proc is not None, "text": proc.text()[-8000:] if proc is not None else ""}
        if proc is not None:
            shell.ProcessStop().run(chat.ctx, pid)
            return {"ok": True}
        job = chat.ctx.state.get("fg_jobs", {}).get(pid)  # only commands ALICE started, never any other pid
        if job is None:
            return {"ok": False, "error": _("this command is not running")}
        shell.kill_tree(pid)
        return {"ok": True}

    # ------------------------------------------------------------------ durdurma
    def stop(self, sid: str = "") -> bool:
        """Stop button (foreground chat; if sid is provided, that chat). If a tool fails to terminate despite everything
        (unresponsive window/COM call), chat's thread would remain busy forever: in that case, the chat detaches from that thread
        (see _abandon). True if something was stopped: a running turn, or a wait for a usage limit.

        If sid is provided and that chat is not live (phone chat finished or never started), no other chat stops:
        previously it fell back to the foreground chat, and clicking Stop on phone cancelled running work on PC. Its wait
        for a usage limit does stop, live or not: a plan made by an earlier turn must not wake it after this Stop, and a
        task still marked as waiting with no plan left was shown as waiting forever and could not be stopped (#1272)."""
        chat = self.find_chat(sid) if sid else self.chat
        from alice.safety.killswitch import release_all_held

        release_all_held()  # Stop lifts any key/modifier/mouse button a computer-use action still holds (#1378)
        busy = chat is not None and chat.busy
        if chat is not None:
            # Before the wait is stopped: a turn that ends in between sees the Stop and plans no resume (#1284).
            chat.stopped_turn = chat.turn_no
            chat.agent.stop()
            from alice.app import live as live_bar

            live_bar.guide_control(chat, "stop")  # the guide tool runs in any chat, and its marks came back after Stop
        waited = self.stop_wait(sid or (chat.sid if chat is not None else ""))
        if chat is None:
            return waited
        if not busy and chat.held is not None:
            self._stop_helpers(chat)
            return True
        if busy:
            threading.Thread(target=self._unstick, args=(chat, chat.turn_no), daemon=True, name="alice-unstick").start()
        return busy or waited

    def _esc_twice(self) -> None:
        """The user pressed Esc twice: a chat that works on the screen in this turn stops as with its Stop button. Before,
        only its click stopped, and the model went on by other means. A chat that writes code somewhere goes on: two
        Escapes in a game are not about it."""
        from alice.safety.killswitch import global_kill_switch

        if not global_kill_switch.by_esc:
            return
        on_screen = self.desktop_lock.owners()
        for chat in self._open_chats():
            if chat.busy and any(chat.ctx is o for o in on_screen):
                threading.Thread(target=self.stop, args=(chat.sid,), daemon=True, name="alice-esc").start()

    def stop_wait(self, sid: str) -> bool:
        """Stop a chat's wait for its usage limit: the planned resume is cancelled (its card says Cancelled and
        _resume_done marks the task stopped), or, with the plan already gone, the task still marked as waiting is
        marked stopped. True if there was a wait to stop."""
        if not sid:
            return False
        cancelled = self.resumer.cancel(sid)
        return self._end_limit_wait(sid) or cancelled

    def _end_limit_wait(self, sid: str) -> bool:
        """A wait for a usage limit that ended without a resume (its card's Cancel, a Stop, a plan lost) leaves the task
        stopped, not waiting: its kept outcome "limit" said "continues by itself" forever while nothing would continue
        it, and Stop refused it as not running (#1272). A running turn is left alone: it writes its own outcome when it
        ends. True if the task was marked stopped."""
        live = self.find_chat(sid)
        if live is not None and live.busy:
            return False
        ended = False
        if live is not None and live.outcome == "limit":
            live.outcome, ended = "stopped", True
        try:
            t = (sess.load_meta().get(sid) or {}).get("task")
            if isinstance(t, dict) and t.get("outcome") == "limit":
                sess.change_task(sid, lambda now: {**now, "outcome": "stopped"})
                ended = True
        except OSError:
            pass  # the row reads as stopped anyway (waits_for_limit): only the saved outcome stays behind
        return ended

    def task_status(self, row: dict[str, Any]) -> dict[str, Any]:
        """A task row with its phase, wait or stop reason and latest activity (#1396), from its open chat when it runs."""
        from alice import work

        sid = str(row.get("id") or "")
        chat = self.find_chat(sid)
        live = None
        if chat is not None:
            ui = chat.ui
            live = {"busy": chat.busy, "last_step": chat.last_step, "activity": getattr(ui, "activity", None),
                    "pending": list(getattr(ui, "pending", {}).values())}
        try:
            at = float(self.resumer.planned(sid) or 0)
        except (TypeError, ValueError):
            at = 0.0
        return work.task_status(row, live, at)

    def request_model(self, chat: Chat, chain: list[str]) -> str:
        """Change a task chat's model (#1398). While its turn runs the change waits for the turn to end (a later request
        replaces it); when idle it applies now. Returns one line for the model and the chat saying what happened."""
        chain = [str(r) for r in chain if str(r)]
        if not chain:
            raise ValueError("no model")
        current = list(chat.router.role_overrides.get("brain") or [])
        if not chat.busy:
            chat.router.role_overrides["brain"] = chain
            chat.pending_model = None
            self.publish_status(chat.sid)
            return f"its model is now {chain[0]}"
        old = (chat.pending_model or {}).get("chain") or []
        if chain == current:
            chat.pending_model = None  # asked for what it already uses: nothing waits any more
            note = f"it already uses {chain[0]}" + (f"; the pending change to {old[0]} is dropped" if old else "")
        else:
            chat.pending_model = {"chain": chain, "at": time.time()}
            note = (f"its model changes from {current[0] if current else 'the default'} to {chain[0]} when this turn "
                    "ends" + (f" (this replaces the pending change to {old[0]})" if old and old != chain else ""))
            chat.ui.info(_("The model changes to {model} when this turn ends; the work goes on until then.",
                           model=chain[0]))
        try:
            chat.save()  # kept if the app closes before the turn ends
        except OSError:
            pass  # the change still applies at the turn's end; only a restart before then would lose it
        self.publish_status(chat.sid)
        return note

    def apply_pending_model(self, chat: Chat) -> str:
        """At the end of a turn: the model asked for while it ran takes over, for the next turn of the same task."""
        pending, chat.pending_model = chat.pending_model, None
        chain = (pending or {}).get("chain") or []
        if not chain:
            return ""
        chat.router.role_overrides["brain"] = list(chain)
        chat.ui.info(_("The model is now {model}, from the next turn on.", model=chain[0]))
        self.publish_status(chat.sid)
        return str(chain[0])

    def waits_for_limit(self, sid: str) -> bool:
        """Whether a task kept as "limit" still waits: only while its resume is planned, as with no plan left nothing
        continues it. A running turn may not have planned its resume yet: it still counts."""
        live = self.find_chat(sid)
        return bool(live is not None and live.busy) or bool(self.resumer.planned(sid))

    def _unstick(self, chat: Chat, turn: int) -> None:
        deadline = time.monotonic() + self.STOP_GRACE
        while time.monotonic() < deadline:
            if not chat.busy or chat.turn_no != turn:
                return  # over; a turn that began right after it was abandoned in its place
            time.sleep(0.2)
        self._abandon(chat)

    def _abandon(self, chat: Chat) -> None:
        """Abandon the stuck thread: chat is saved and if in foreground, the same chat is opened with a new thread.
        If the old thread ever returns, it does not save, write to the UI, or hold the screen."""
        try:
            chat.agent._repair_after_interrupt()  # prevent unanswered tool call from staying in history
            chat.save()
        except Exception:  # noqa: BLE001 - better than hanging even if save fails
            log_error()
        msgs = chat.agent.messages[1:]
        if chat.held is not None:  # stopped by hand: no report comes, now or at the next start
            chat.held, chat.outcome = None, "stopped"
            self._note_outcome(chat)
        chat.agent.take_inbox()  # dropped, as after any Stop: the page must not show them as queued for ever
        for rid in chat.agent.taken_ids:
            chat.ui.publish({"type": "receipt", "mid": rid, "state": "dropped"})
        chat.agent.taken_ids = []
        with self._chats_lock:
            chat.abandoned = True
            chat.ui.publish = lambda event: None
            self.desktop_lock.release(chat.ctx)
            b = chat.ctx.state.get("browser")
            if b is not None and hasattr(b, "abort"):
                b.abort("stop")
            self.background.pop(chat.sid, None)
            if chat is self.live:
                self.live = None  # opened again from its file on the next request (live_chat)
            if chat is self.chat:
                self.chat = Chat(self, chat.ctx.cwd, chat.agent.permissions.mode, sid=chat.sid, messages=msgs)
                self._relink_task(self.chat)
        self._deliver_later(chat, reopened=True)  # what waited for the turn goes to the reopened chat
        self._parent_waits_no_more(chat)
        self.bus.publish({"type": "info", "level": "warn", "text": _("a tool could not be stopped; the chat was saved and reopened where it left off"),
                          "sid": chat.sid})
        self.bus.publish({"type": "busy", "value": False, "sid": chat.sid})
        self.bus.publish({"type": "status", **self.status()})

    _builtin: Any = None
    _builtin_lock = threading.Lock()

    def builtin_browser(self) -> Any:
        """Built-in browser (singleton, opened on first use): both agent and panel connect to the same instance."""
        with self._builtin_lock:
            if self._builtin is None:
                from alice.app.builtin_browser import BuiltinBrowser
                from alice.resources import idle_seconds

                self._builtin = BuiltinBrowser()
                self._builtin.idle_close = idle_seconds(self.cfg, "browser_idle_close")
            return self._builtin

    def shutdown(self) -> None:
        self.resumer.stop()
        self.wakes.stop()
        self.watches.stop()  # before the chats close and their background commands with them: that is no end of a job
        if self._builtin is not None:
            try:
                self._builtin.stop()
            except Exception:  # noqa: BLE001 - errors on shutdown can be ignored
                pass
        self._update_stop.set()
        with self._chats_lock:
            chats = self._open_chats()
        for c in chats:
            c.agent.stop()
        for c in chats:
            self._keep_unread(c)
        shown = {c.sid for c in chats}
        for sid in {s for s, _text in list(self._on_the_way)} - shown:
            self._keep_for_closed(sid)
        from alice import tools
        from alice.hook_runs import later

        later.until = time.monotonic() + tools.HOOKS_WAIT  # for all chats together, not for each
        try:
            for c in chats:
                c.close(wait=10 if c is self.chat else 2)
        finally:
            later.until = None
        from alice.mcp import close_all

        close_all(self._mcp_servers)

    def _keep_for_closed(self, sid: str) -> None:
        """The same for a chat that isn't open: its report was waiting for room."""
        try:
            loaded = sess.load(sid) if self._SID_RX.fullmatch(sid or "") and sid not in self.deleted_sids else None
            if not loaded:
                return
            extra = sess.load_extra(sid, to_change=True)
            before = extra.get("waiting")
            extra["waiting"] = [*(before if isinstance(before, list) else []), *(t[:20_000] for s, t in list(self._on_the_way) if s == sid)][-20:]
            sess.save(sid, [{"role": "system", "content": ""}, *loaded[1]], Path(sess.load_cwd(sid) or self.ctx.cwd), extra)
        except OSError:
            pass  # as above

    def _keep_unread(self, chat: Chat) -> None:
        """ALICE closes: a report that is still on its way to this chat, and a command that ends with ALICE, are told with
        the chat's next message."""
        notes = [text for sid, text in list(self._on_the_way) if sid == chat.sid]
        notes += [f"[Command pid={p.pid} was ended because ALICE closed]\n{p.command[:300]}"
                  for p in list(chat.ctx.state.get("bg_procs", {}).values()) if p.notify and p.popen.poll() is None]
        if notes:
            chat.ctx.state.setdefault("bg_notes", []).extend(notes)
        if len(chat.agent.messages) > 1 and chat.unread():
            try:
                chat.save()
            except OSError:
                pass  # the disk is full or gone: closing goes on

    def status(self, sid: str = "") -> dict[str, Any]:
        """The app's state as the chat `sid` sees it (the computer's front chat without one). Each device asks for the
        chat it shows, so the computer and the phone show the same model and mode for the same chat (#1207, #1213);
        before, the phone was told the front chat's, whatever chat it had open."""
        a = self.agent
        from alice import work

        out = {
            "main": work.main_sid(),
            "version": __version__,
            **places.view(),
            "mode": a.permissions.mode,
            "ctx_tokens": a.context_tokens(),
            "ctx_limit": a.compact_at,
            "today_requests": sum(r["requests"] for r in self.router.usage.today().values()),
            "decider": self.decider.names[0] if self.decider.names else "",
            "cwd": str(self.ctx.cwd),
            "branch": git_branch(self.ctx.cwd),
            "busy": a.busy or self._queued,
            "session": self.sid,
            "speech_tag": speech_tag(self.cfg.data.get("voice", {}).get("language", "auto")),  # the phone's own voice reads in it
            **moves.marks(sid if sid and self._SID_RX.fullmatch(sid) else self.sid),
            "started": self.chat.started,
            "running": self.running(),
            # Includes chat ID of prompt: UI shouldn't draw background card in foreground. list(): iterating
            # over the dictionary while prompts were added/removed in agent thread caused RuntimeError.
            "pending": [{**p, "sid": ui.sid} for ui in self.all_uis() for p in list(ui.pending.values())],
            **self._choices(self.chat.router),
            "stats": self.agent.stats_view(),
            "user": self.user_name(),
            "checkpoints": sorted(self.agent.checkpoints),
            "team": self.team_snapshot(),
            "update": self.update.as_dict() if self._update_shown() else None,
            "update_mode": self._update_mode(),
            "language": ui_language(),
            # what new chats start with (Settings)
            "default_model": (self.router.role_overrides.get("brain") or [""])[0],
            "default_mode": self.new_mode(),
            "pending_model": ((self.chat.pending_model or {}).get("chain") or [""])[0],
        }
        if not sid or sid == self.chat.sid or not self._SID_RX.fullmatch(sid):
            return out
        live = self.find_chat(sid)
        if live is not None:
            la = live.agent
            out.update(self._choices(live.router), mode=la.permissions.mode, ctx_tokens=la.context_tokens(),
                       ctx_limit=la.compact_at, cwd=str(live.ctx.cwd), branch=git_branch(live.ctx.cwd),
                       busy=bool(la.busy or live.queued), session=sid, started=live.started,
                       stats=la.stats_view(), checkpoints=sorted(la.checkpoints),
                       # the model a running task switches to when its turn ends (#1398); "" when none waits
                       pending_model=((live.pending_model or {}).get("chain") or [""])[0])
            return out
        # A chat that isn't open (the phone's, between messages): its saved choices, without opening it.
        router, mode = self._saved_choices(sid)
        cwd, seen = sess.saved_cwd(sid), sess.load_extra(sid).get("shown")
        seen = seen if isinstance(seen, dict) else {}  # a chat saved before this was kept
        out.update(self._choices(router), mode=mode, busy=False, session=sid, pending_model="",
                   ctx_tokens=seen.get("ctx_tokens", 0), checkpoints=seen.get("checkpoints", []),
                   stats=seen.get("stats", {}), started=seen.get("started", time.time()),
                   **({"cwd": str(cwd), "branch": git_branch(cwd)} if cwd is not None else {}))
        return out

    def user_name(self) -> str:
        """Whom ALICE greets: [ui] name, else the computer's user. On the web there is no such user: what they told ALICE,
        else their account's name, else nobody by name."""
        name = " ".join(str((self.cfg.data.get("ui") or {}).get("name") or "").split())[:60]
        if name or hosts.place() != hosts.WEB:
            return name or _user_name()
        return _profile_name() or self.account_name

    def here(self, d: dict[str, Any]) -> dict[str, Any]:
        """What a page on the web says of the browser it is in, when it opens: the time zone, which the server doesn't
        know (alice/clock.py). The page used last counts, so it follows a journey."""
        from alice import clock
        from alice.config import set_config_value

        zone = clock.check(d.get("time_zone"))
        if hosts.place() != hosts.WEB or not zone:
            return {"ok": False, "error": _("unknown setting: {name}", name="time_zone")}
        ui = self.cfg.data.setdefault("ui", {})
        if ui.get("time_zone") != zone:
            ui["time_zone"] = zone
            set_config_value("ui", "time_zone", zone)
            clock.apply(zone)
        return {"ok": True, "time_zone": zone}

    def idle_view(self) -> dict[str, Any]:
        """For the account server alone, which stops this ALICE while nobody is there (alice/account/webapps.py): does
        anything work, does a command run on, and when is there something to do again?"""
        from alice.app.host import working
        from alice.core.due import next_due

        core = self.core
        alone = core is not None and (core.running_tasks or core.standing.running or any(
            t is not None and t.is_alive() for t in (core.kairos._thread, core._memory_thread, core._prwatch_thread,
                                                     getattr(core, "_care_thread", None))))
        with self._chats_lock:
            chats = self._open_chats()
        return {"busy": bool(alone) or working(self) or any(c.busy for c in chats),
                "commands": any(shell.pending(c.ctx) for c in chats), "due": next_due(self.cfg)}

    def _saved_choices(self, sid: str, depth: int = 0) -> tuple[ChatRouter, str]:
        """The model, effort and mode a chat that isn't open has: from its file, else the defaults (a new chat)."""
        from alice.subagents import capped

        router = ChatRouter(self.router)
        extra = sess.load_extra(sid)
        router.restore(extra.get("settings"))
        mode = str(extra.get("permission_mode") or "")
        mode = mode if mode in MODES and mode != "plan" else self.new_mode()
        task = (sess.load_meta().get(sid) or {}).get("task")
        if isinstance(task, dict) and task.get("parent") and task["parent"] != sid and depth < 5:  # a task: capped
            parent = self.find_chat(str(task["parent"]))
            ceiling = (parent.agent.permissions.mode if parent is not None
                       else self._saved_choices(str(task["parent"]), depth + 1)[1])
            mode = capped(mode, ceiling)
        return router, mode

    def _choices(self, router: Any) -> dict[str, Any]:
        """One chat's model, effort and ultracode as the pills show them."""
        ref = router.model_for("brain")
        return {
            # Selected model button (pinned model immediately); bottom bar shows model that actually served response.
            # Previously both were the serving model: newly selected model was not visible until the next response.
            "model": (router.role_overrides.get("brain") or [None])[0] or ref,  # the chat's pick, even while it stands down
            "served_model": router.last_ref.get("brain") or "",
            "ctx_window": router.context_limit(ref) if ref else 0,
            "brain_chain": router.chain("brain"),
            "brain_pinned": "brain" in router.role_overrides,
            "thinking": router.thinking_level("brain"),
            "ultracode": bool(router.ultracode),
            **self._thinking_options(router),
        }

    def _skill_where(self, folder: Path | None, kind: str, cwd: Path | None = None) -> str:
        """user: ~/.alice/<kind>; project: <project>/.alice/<kind>; other: the memory vault or a .claude folder, which
        a save from Settings leaves alone (it writes a copy that wins)."""
        if folder is None:
            return "other"
        if folder == alice_home() / kind:
            return "user"
        return "project" if folder == Path(cwd or self.ctx.cwd) / ".alice" / kind else "other"

    def tools_switch(self, d: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Turn one tool, or every tool of one MCP server (name "mcp__<server>__*"), on or off (#1158). The list is
        [agent] tools_off in config.toml, which every chat and the core read again at each turn."""
        from alice.config import _WRITE_LOCK, set_config_value

        name, on = str(d.get("name", "")).strip(), bool(d.get("on"))
        with _WRITE_LOCK:  # read and write in one piece: two switches at once lost one of them
            off = self.agent.tools_off()
            known = name in self.agent.tools or (name.startswith("mcp__") and name.endswith("__*") and any(
                t.startswith(name[:-1]) for t in self.agent.tools))
            if not known and not (on and name in off):  # one that is gone can still be taken off the list
                return {"ok": False, "error": _("no such tool: {name}", name=name)}, 404
            if on and name not in off and tool_is_off(name, off):
                return {"ok": False, "error": _("{name} is off with its whole MCP server; turn the server on first",
                                                name=name)}, 400
            new = [o for o in off if o != name] + ([] if on else [name])
            self.cfg.data.setdefault("agent", {})["tools_off"] = new
            set_config_value("agent", "tools_off", new)
            return {"ok": True}, 200

    def subagents_view(self, chat: Chat | None = None) -> dict[str, Any]:
        """Agents panel: the chat's subagents (the front one's without it) and custom subagent definitions."""
        from alice import subagents
        from alice.skills import load_agents

        ctx = (chat or self.chat).ctx
        home = str(alice_home() / "agents")
        defs = [{"name": a.name, "description": a.description, "prompt": a.prompt, "tools": a.tools, "model": a.model,
                 "max_steps": a.max_steps, "path": str(a.path or ""),
                 "where": "user" if a.path is not None and str(a.path).startswith(home) else "project"}
                for a in load_agents(ctx.cwd).values()]
        return {"subs": subagents.snapshots(ctx), "defs": defs, "cwd": str(ctx.cwd)}

    def subagents_action(self, path: str, d: dict[str, Any], chat: Chat | None = None) -> tuple[dict[str, Any], int]:
        from alice import skills, subagents
        from alice.tools.base import ToolError

        ctx = (chat or self.chat).ctx
        try:
            if path == "/api/subagents/stop":
                sub = subagents.registry(ctx).get(str(d.get("id", "")))
                if sub is None:
                    return {"ok": False, "error": _("no such subagent")}, 404
                return {"ok": subagents.stop(sub, by_user=True)}, 200
            if path == "/api/subagents/send":
                text = str(d.get("text", "")).strip()
                if not text:
                    return {"ok": False, "error": _("message is empty")}, 400
                sub = subagents.resume(ctx, str(d.get("id", "")), text, background=True)
                return {"ok": True, "note": _("{id} is continuing; its result comes to the chat when it finishes",
                                              id=sub.id)}, 200
            if path == "/api/agents/save":
                a = skills.save_agent(str(d.get("name", "")), str(d.get("description", "")), str(d.get("prompt", "")),
                                      [str(t) for t in d.get("tools") or []], str(d.get("model", "")),
                                      int(d.get("max_steps") or 40), str(d.get("where") or "user"), ctx.cwd)
                return {"ok": True, "note": _("{name} saved", name=a.name)}, 200
            if path == "/api/skills/read":
                sk = skills.load_skills(ctx.cwd, include_off=True).get(str(d.get("name", "")).strip().lower())
                if sk is None:
                    return {"ok": False, "error": _("no such skill: {name}", name=d.get("name", ""))}, 404
                return {"ok": True, "name": sk.name, "description": sk.description, "body": sk.body(),
                        "files": sk.files(), "where": self._skill_where(sk.path.parent.parent, "skills", ctx.cwd)}, 200
            if path == "/api/skills/save":
                sk = skills.save_skill(str(d.get("name", "")), str(d.get("description", "")), str(d.get("body", "")),
                                       str(d.get("where") or "user"), ctx.cwd)
                return {"ok": True, "note": _("{name} saved", name=sk.name)}, 200
            if path == "/api/skills/switch":
                kind = {"skill": "skills", "agent": "agents"}.get(str(d.get("kind", "")), "")
                skills.set_off(kind, str(d.get("name", "")), not bool(d.get("on")), ctx.cwd)
                return {"ok": True}, 200
            if path == "/api/agents/delete":
                skills.delete_agent(str(d.get("name", "")), ctx.cwd)
                return {"ok": True, "note": _("deleted")}, 200
        except (ToolError, ValueError, TypeError, OSError) as e:  # TypeError: e.g. a list as max_steps
            return {"ok": False, "error": str(e)[:300]}, 400
        return {"ok": False, "error": _("unknown action")}, 404

    # ------------------------------------------------------------------ one chat's choices
    # The permission mode, the model, the effort and ultracode belong to the chat they are picked in (#1207, #1213):
    # saved in its session file, given back when it is reopened (after a restart or an update too) and shown the same
    # on the computer and the phone, which each ask for the chat they show (status(sid)). What new chats start with is
    # set in Settings (default_model, default_permission_mode). Before, a pick reached the computer's front chat and the
    # phone's chat both (#1058), and a message from the phone copied the front chat's choices into the phone's chat: two
    # chats couldn't keep two models, and a chat in full access dropped to whatever the computer's chat had.
    def setting_chats(self, sid: str = "") -> list[Chat]:
        """The chat a pick applies to: the chat `sid` (the phone's), opened from its file when it isn't open, else the
        computer's front chat. A list for the callers' loops; empty when it can't be opened."""
        if not sid or sid == self.chat.sid:
            return [self.chat]
        chat = self.chat_for(sid, room=False)  # only set: a pick needs no room to work
        return [chat] if chat is not None else []

    def keep_pick(self, chat: Chat) -> None:
        """Save a pick with its chat. A chat opened only for the pick is closed again; a new chat with no message yet
        isn't written (it would show in the list as an empty chat) and stays open, so its first message finds it."""
        if len(chat.agent.messages) <= 1 and not (sess.sessions_dir() / f"{chat.sid}.json").exists():
            return
        try:
            chat.save()
        except OSError:
            pass  # saved with the next step
        if chat is not self.chat:
            self._drop_if_idle(chat)

    def set_mode(self, mode: str, sid: str = "") -> None:
        """The chat's own permission mode (the front chat's without `sid`); other chats keep theirs. Its tasks follow it
        as it is now (link_task): a task ALICE picked a mode for stays capped by it, a task without one has it."""
        with self._chats_lock:
            for c in self.setting_chats(sid):
                c.agent.permissions.mode = mode
                self.keep_pick(c)

    def publish_status(self, sid: str = "") -> None:
        """Tell every screen the new status, not only the one that made the change: the front chat's (no sid, as the
        computer's window and the quick bar expect it) and, when the change was in another chat (the phone's), that
        chat's too, marked with its sid so the computer doesn't draw it into its front chat."""
        self.bus.publish({"type": "status", **self.status()})
        if sid and sid != self.chat.sid and self._SID_RX.fullmatch(sid):
            self.bus.publish({"type": "status", **self.status(sid), "sid": sid})

    def detect_thinking_again(self, sid: str = "") -> None:
        """Forget what was learned about the thinking setting of the chat's model and detect it again (#1227)."""
        from alice.providers import reasoning_caps

        for c in self.setting_chats(sid):
            ref = c.router.model_for("brain")
            if ref:
                reasoning_caps.clear(ref)
                c.router.no_thinking.discard(ref)
                reasoning_caps.caps(c.router, ref)  # starts the detection; the status shows it as checking

    def set_thinking_style(self, style: str, sid: str = "") -> str:
        """Say by hand how the chat's model takes its thinking setting ([models."ref"] thinking_style, #1227); "" goes
        back to what is detected. Returns an error, or ""."""
        return self.set_model_settings({"thinking_style": style}, sid)

    # What "Set by hand" can say about the chat's model ([models."provider:model"], #1227), and the largest context
    # window it takes: a typo of a few zeros would make ALICE send far more than any model holds.
    MODEL_SETTINGS = ("thinking_style", "context", "tools", "vision")
    MAX_CONTEXT = 100_000_000

    def set_model_settings(self, changes: dict[str, Any], sid: str = "") -> str:
        """Set by hand what ALICE got wrong about the chat's model (#1227): thinking_style (one of thinking.STYLES),
        context (tokens), tools and vision (true / false). Each wins over every detection layer; None or "" goes back
        to what is detected. Written to config.toml as [models."provider:model"]. Returns an error, or ""."""
        from alice.config import remove_config_value, set_config_value
        from alice.providers import thinking

        clean: dict[str, Any] = {}
        for key, value in changes.items():
            if key not in self.MODEL_SETTINGS:
                return _("unknown model setting: {key}", key=key)
            if value is None or value == "":
                clean[key] = None
            elif key == "thinking_style":
                if value not in thinking.STYLES:
                    return _("unknown thinking style")
                clean[key] = value
            elif key == "context":
                try:
                    size = int(value)
                except (TypeError, ValueError):
                    return _("the context window is a number of tokens")
                if isinstance(value, bool) or not 1024 <= size <= self.MAX_CONTEXT:
                    return _("the context window is between 1024 and {max} tokens", max=self.MAX_CONTEXT)
                clean[key] = size
            elif isinstance(value, bool):
                clean[key] = value
            else:
                return _("{key} is true or false", key=key)
        for c in self.setting_chats(sid):
            ref = c.router.model_for("brain")
            if not ref:
                continue
            section = f"models.{json.dumps(ref)}"
            rows = [self.cfg.data.setdefault("models", {}).setdefault(ref, {})]
            data = getattr(getattr(c.router, "config", None), "data", None)
            if isinstance(data, dict) and data is not self.cfg.data:
                rows.append(data.setdefault("models", {}).setdefault(ref, {}))
            for key, value in clean.items():
                if value is None and key != "thinking_style":
                    remove_config_value(section, key)
                    for row in rows:
                        row.pop(key, None)
                    continue
                value = "" if value is None else value
                set_config_value(section, key, value)
                for row in rows:
                    row[key] = value
            # what was learned at runtime gives way to what the user says now
            if "thinking_style" in clean:
                c.router.no_thinking.discard(ref)
            if clean.get("tools") is True:
                c.router.no_tools.discard(ref)
            if clean.get("vision") is True:
                c.router.no_vision.discard(ref)
        return ""

    def set_ultracode(self, on: bool, sid: str = "") -> None:
        """The switch next to the effort: any effort works with it. It belongs to the chat and is saved with it."""
        for c in self.setting_chats(sid):
            c.router.ultracode = on
            ref = ((c.router.role_overrides.get("brain") or [None])[0] or c.router.last_ref.get("brain") or "")
            self.keep_pick(c)
            if on and ":" in ref and getattr(self.router, "_real_clients", False):
                # The agent names the provider's other models to the model: have the list ready.
                threading.Thread(target=self.router._catalog_refs, args=([ref.partition(":")[0]],), daemon=True,
                                 name="alice-catalog").start()

    def set_default_model(self, ref: str) -> None:
        """Settings → ALICE → Models → Default model: what new chats start with (#1213). Open chats keep theirs."""
        if ref == "reset":
            self.router.role_overrides.pop("brain", None)
        else:
            parse_ref(ref)
            self.router.role_overrides["brain"] = [ref]
        value = "auto" if ref == "reset" else ref  # "" would fall back to the older pinned_brain
        self.cfg.data.setdefault("agent", {})[DEFAULT_MODEL_KEY] = value
        from alice.config import set_config_value

        try:
            set_config_value("agent", DEFAULT_MODEL_KEY, value)  # persist across restarts
        except OSError:
            pass  # the default for this run only

    def workflows_view(self, sid: str = "") -> dict[str, Any]:
        """Workflow runs of the foreground chat (or of sid), newest first."""
        from alice.tools import workflow

        chat = self.find_chat(sid) if sid else self.chat
        if chat is not None:
            return {"runs": workflow.snapshots(chat.ctx)}
        if not self._SID_RX.fullmatch(sid):
            return {"runs": []}
        return {"runs": workflow.revived(sess.load_extra(sid).get("workflows") or [])[::-1]}  # a chat that isn't open

    def workflows_action(self, path: str, d: dict[str, Any]) -> tuple[dict[str, Any], int]:
        from alice.tools import workflow
        from alice.tools.base import ToolError

        sid, run_id = str(d.get("sid") or ""), str(d.get("id") or "")
        chat = self.chat if not sid else self.find_chat(sid)
        entry = workflow.registry(chat.ctx).get(run_id) if chat is not None else workflow.live(run_id, sid)
        try:
            if path == "/api/workflows/stop":
                if entry is None:
                    return {"ok": False, "error": pick("no such workflow run", "böyle bir iş akışı çalışması yok")}, 404
                entry.by_user = getattr(getattr(entry, "run", None), "status", "") == "running"
                if workflow.stop(entry):
                    return {"ok": True}, 200
                return {"ok": False, "error": pick("it is not running any more", "artık çalışmıyor")}, 200
            if path == "/api/workflows/resume":
                if chat is None:
                    return {"ok": False, "error": pick("open the chat first", "önce sohbeti aç")}, 400
                if entry is None:
                    return {"ok": False, "error": pick("no such workflow run", "böyle bir iş akışı çalışması yok")}, 404
                new = workflow.start(chat.ctx, workflow.source_of(chat.ctx, resume_from=run_id), resume_from=run_id)
                return {"ok": True, "id": new.run.id}, 200
        except (ToolError, OSError) as e:
            return {"ok": False, "error": str(e)[:300]}, 400
        return {"ok": False, "error": _("unknown action")}, 404

    def pr_panel(self, force: bool = False, chat: Chat | None = None) -> dict[str, Any]:
        """PR panel: watched PRs (with live status) and unwatched open PR of the current branch (to start watching)."""
        from alice import prwatch
        from alice.tools.base import ToolError
        from alice.tools.github import GitHubAPI, current_branch, github_token, origin_repo

        watches = prwatch.load()
        out: dict[str, Any] = {"ok": True, "watching": [], "suggest": None, "error": ""}
        try:
            api = GitHubAPI(github_token(self.cfg))
        except ToolError as e:
            out.update(ok=False, error=str(e)[:200])
            api = None
        for w in watches:
            row = {"repo": w.repo, "number": w.number, "status": w.status, "history": w.history[-5:],
                   "session": w.session, "finished": w.finished,
                   **{f: getattr(w, f) for f in prwatch.FLAGS}}
            if api is not None:
                try:
                    row.update(prwatch.live_status(api, w.repo, w.number, cache=not force))
                except Exception as e:  # noqa: BLE001 - a single PR error should not take down the panel
                    row["error"] = str(e)[:160]
            out["watching"].append(row)
        if api is not None:
            try:
                cwd = (chat or self.chat).ctx.cwd
                repo, branch = origin_repo(cwd), current_branch(cwd)
                if repo and branch:
                    owner = repo.split("/")[0]
                    prs = api.get(f"/repos/{repo}/pulls", head=f"{owner}:{branch}", state="open")
                    if prs and not any(w.repo == repo and w.number == prs[0]["number"] for w in watches):
                        out["suggest"] = {"repo": repo, "number": prs[0]["number"], "title": prs[0]["title"],
                                          "url": prs[0]["html_url"], "head": branch}
            except Exception:  # noqa: BLE001 - not a git repository, no network
                pass
        return out

    def _thinking_options(self, router: Any = None) -> dict[str, Any]:
        """Thinking modes and effort levels the chat's model (the front chat's without `router`) really accepts,
        detected per model (alice/providers/reasoning_caps.py): the menus only show these. thinking_levels /
        thinking_kind / thinking_effective are the older single-axis view (phone app, settings page)."""
        from alice.providers import reasoning_caps, thinking

        router = router or self.chat.router
        ref = router.model_for("brain")
        value = router.thinking_level("brain")
        if not ref:
            levels, kind = list(thinking.LEVELS), "graded"
            return {"thinking_levels": levels, "thinking_kind": kind, "thinking_effective": thinking.fit(value, levels),
                    "thinking_modes": ["default", *thinking.MODES], "effort_levels": ["default", *thinking.EFFORTS],
                    "thinking_mode": thinking.split(value)[0], "effort": thinking.split(value)[1],
                    "effort_when_off": True}
        caps = reasoning_caps.caps(router, ref)  # never waits: a detection it starts shows up on the next status
        if ref in getattr(router, "no_thinking", set()):
            # model rejected the setting (learned at runtime)
            caps = thinking.ReasoningCaps(source="rejected", note=reasoning_caps.NOTE_REJECTED)
        levels, kind = thinking.legacy_levels(caps)
        mode, effort = thinking.resolve(caps, value)
        legacy = "off" if mode == "off" and "off" in levels else (effort or ("high" if mode == "on" else "default"))
        info = reasoning_caps.describe(caps)
        return {"thinking_levels": levels, "thinking_kind": kind, "thinking_effective": thinking.fit(legacy, levels),
                "thinking_modes": info["modes"], "effort_levels": info["efforts"],
                # What is sent ("default" = nothing, the model's own); the stored choice is "thinking".
                "thinking_mode": mode or "default", "effort": effort or "default",
                "effort_when_off": info["effort_when_off"], "thinking_source": info["source"],
                "thinking_note": self._thinking_note(router, ref, info["note"]),
                "thinking_checking": reasoning_caps.checking(ref),
                "thinking_style": str(reasoning_caps.override(router, ref).get("thinking_style") or ""),
                "model_info": self._model_info(router, ref)}

    @staticmethod
    def _model_info(router: Any, ref: str) -> dict[str, Any]:
        """Context window, tools and vision of the chat's model for "Set by hand" (#1227): what ALICE uses, where it
        comes from (manual, server, database, or "" for the provider's setting) and what the user set."""
        from alice.providers import reasoning_caps

        known = reasoning_caps.info(router, ref)
        own = reasoning_caps.override(router, ref)
        out: dict[str, Any] = {"context": router.context_limit(ref), "context_source": known.get("context_source", ""),
                               "tools": not router.tools_off(ref), "vision": router.supports_vision(ref)}
        for k in ("tools", "vision"):
            out[f"{k}_source"] = known.get(f"{k}_source", "")
        out["set"] = {k: own[k] for k in ("context", "tools", "vision") if k in own}
        return out

    @staticmethod
    def _thinking_note(router: Any, ref: str, note: str) -> str:
        """Why the thinking menu looks the way it does, in the interface language (reasoning_caps.NOTE_*)."""
        from alice.providers import reasoning_caps

        if note == reasoning_caps.NOTE_UNCONFIRMED:
            return _("This model thinks, but how its server takes the setting is not confirmed yet.")
        if note == reasoning_caps.NOTE_UNDETECTED:
            return _("Could not detect how this model's thinking is set; you can set it by hand.")
        if note == reasoning_caps.NOTE_REJECTED:
            pc = getattr(router, "providers_cfg", {}).get(ref.partition(":")[0])
            rej = reasoning_caps.rejected(ref, str(getattr(pc, "base_url", "") or "")) if pc is not None else None
            text = _("The server rejected the thinking setting, so it is no longer sent.")
            return f"{text} ({rej['reason']})" if rej and rej.get("reason") else text
        return ""

    # ----------------------------------------------------------------- connections
    def connections(self) -> dict[str, Any]:
        """Connections: service statuses and monitoring feeds."""
        from alice.connect.manifest import discover
        from alice.connect.runner import ready
        from alice.core.feeds import load_feeds, state_path

        manifests, errors = discover(self.cfg)
        rows = []
        for m in sorted(manifests.values(), key=lambda x: x.name):
            ok, note = ready(m)
            # a built-in service's title and description are English in its file; the interface language shows them translated
            rows.append({"name": m.name, "title": _(m.label) if m.label else m.name, "kind": m.auth.kind, "ready": ok, "status": note,
                         "env": m.auth.env or m.auth.client_id_env, "help": _(m.auth.help) if m.auth.help else "", "docs": m.docs,
                         "actions": sorted(m.actions), "description": _(m.description) if m.description else ""})
        feeds, feed_errors = load_feeds()
        try:
            fstate = json.loads(state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            fstate = {}
        frows = [{"name": f.name, "connector": f.connector, "action": f.action, "every_minutes": f.every_minutes,
                  "enabled": f.enabled, "agent": bool(f.agent), "describe": f.describe(),
                  "held": len((fstate.get(f.name) or {}).get("held") or []),
                  "last": float((fstate.get(f.name) or {}).get("last") or 0),
                  "error": str((fstate.get(f.name) or {}).get("error") or "")} for f in feeds]
        from alice import actionlog

        sent = [{"text": actionlog.format_row(r), "outcome": r.get("outcome", "")} for r in actionlog.recent(10)]
        return {"connectors": rows, "feeds": frows, "errors": errors + feed_errors, "actions": sent}

    def connect_auth(self, name: str) -> dict[str, Any]:
        """Start OAuth flow in the background: opens consent page in browser, reports completion as an event."""

        from alice.connect import oauth, openrouter
        from alice.connect.manifest import discover

        if name == openrouter.NAME:
            threading.Thread(target=self._openrouter_key, daemon=True, name="alice-oauth-openrouter").start()
            return {"ok": True, "note": _("opening the permission page for {label} in the browser", label=openrouter.LABEL)}
        m = discover(self.cfg)[0].get(name)
        if m is None:
            return {"ok": False, "error": _("no such connection: {name}", name=name)}
        if m.auth.kind != "oauth2":
            return {"ok": False, "error": _("{label} works with a key: enter {env} on its line under Connections → Services", label=m.label, env=m.auth.env)}
        cid, secret = oauth.client_to_connect(m.name, m.auth.client_id_env, m.auth.client_secret_env)
        if not cid:
            return {"ok": False, "error": _("{env} is missing; enter it on its line under Connections → Services", env=m.auth.client_id_env)}

        def run() -> None:
            say = lambda s: self.bus.publish({"type": "info", "text": f"{m.label}: {s}"})  # noqa: E731
            try:
                oauth.authorize(m.auth, m.name, cid, secret, emit=say)
            except oauth.OAuthError as e:
                say(str(e))
                return
            say(_("connection complete"))
            self.bus.publish({"type": "connect", "name": m.name, "ready": True})

        threading.Thread(target=run, daemon=True, name=f"alice-oauth-{name}").start()
        return {"ok": True, "note": _("opening the permission page for {label} in the browser", label=m.label)}

    def _openrouter_key(self) -> None:
        """Sign in with OpenRouter in this computer's browser; the key goes where a pasted one goes."""
        import webbrowser

        from alice.connect import oauth, openrouter

        def say(text: str) -> None:
            self.bus.publish({"type": "info", "text": f"{openrouter.LABEL}: {text}"})

        try:
            code, _redirect, verifier = oauth.ask_browser(openrouter.permission_url, 0, 240.0, webbrowser.open, lambda _s: None, "localhost")
            kept = self.add_key(openrouter.KEY, openrouter.key_for(code, verifier))
        except oauth.OAuthError as e:
            return say(str(e))
        say(_("connection complete") if kept.get("ok") else str(kept.get("error")))
        self.bus.publish({"type": "connect", "name": openrouter.NAME, "ready": bool(kept.get("ok"))})

    def connect_logout(self, name: str) -> dict[str, Any]:
        from alice.connect import store

        return {"ok": store.forget(name)}

    # ------------------------------------------------------------------ updater
    def _update_mode(self) -> str:
        from alice import updater

        return str(updater.settings(self.cfg).get("mode", "auto"))

    # ------------------------------------------------------------------ Assistant tab
    # (section, key) -> the values the Settings window may save; only these can be changed from the UI. A tuple is one of
    # those values; a word is a kind alice/app/setting_kinds.py checks (a span of hours, a key, a short text, a subset).
    ASSISTANT_SETTINGS: dict[tuple[str, str], tuple[Any, ...] | str] = {
        ("agent", "sandbox"): ("off", "auto", "on"),
        ("agent", "taint_guard"): (True, False),
        ("agent", "confirm_outward"): (True, False),
        ("agent", "http_hooks"): (True, False),
        ("agent", "search_grounding"): (True, False),
        ("agent", "turn_token_budget"): (0, 200_000, 500_000, 1_000_000, 2_000_000),
        ("agent", "max_steps"): (80, 150, 300, 500),
        ("agent", "session_max_steps"): (200, 400, 800, 1500),
        ("agent", "resume_after_limit"): (True, False),
        ("core", "task_permission_mode"): ("ask", "auto", "yolo"),
        ("agent", "default_permission_mode"): ("ask", "auto", "yolo"),  # new chats (#1207); plan is never a default
        ("core", "quiet_hours"): "hours",
        ("ui", "name"): "text",  # whom ALICE greets; "" is the computer's user, or on the web the account's name
        ("core", "desktop_notifications"): (True, False),
        ("notify", "replies"): (True, False),
        ("notify", "tasks"): (True, False),
        ("notify", "reply_min_seconds"): (0, 10, 30, 60),
        ("notify", "phone_away_minutes"): (0, 5, 15, 30),
        ("greeting", "enabled"): (True, False),
        ("greeting", "away_minutes"): (60, 90, 120, 180),
        ("greeting", "quiet_hours"): "hours",
        ("gmail", "notify"): (True, False),
        ("buddy", "enabled"): (True, False),
        ("buddy", "chatter"): (True, False),
        ("thinking", "default"): ("off", "low", "medium", "high", "default"),
        ("thinking", "fast"): ("off", "low", "medium", "high", "default"),
        ("thinking", "voice"): ("off", "low", "medium", "high", "default"),
        ("thinking", "vision"): ("off", "low", "medium", "high", "default"),
        ("voice", "volume"): (0.25, 0.5, 0.75, 1.0),
        ("voice", "alert_volume"): (0.25, 0.5, 0.75, 1.0),
        ("voice", "ptt_key"): "key or off",
        ("voice", "follow_up"): (0, 3, 5),
        ("voice", "live_backend"): ("auto", "chatgpt", "gemini"),  # who hears "Hey Alice" (#1686)
        ("voice", "live_prepare"): (True, False),  # read the window while the user talks (#1360)
        ("voice", "input_device"): "device",  # which microphone listens
        ("voice", "stt_hints"): "names",  # names speech recognition should spell right (#1548)
        ("images", "providers"): "subset",
        ("kairos", "daily_wakes"): (8, 16, 24, 48),
        ("kairos", "daily_tokens"): (0, 200_000, 400_000, 1_000_000),
        ("kairos", "quiet_hours"): "hours",
        ("kairos", "sources"): "subset",
        ("night", "enabled"): (True, False),
        ("brief", "city"): "text",
        ("quick", "enabled"): (True, False),
        ("quick", "hotkey"): "hotkey",
        ("quick", "region_hotkey"): "hotkey",
        ("quick", "clipboard_hotkey"): "hotkey",
        ("hud", "enabled"): (True, False),
        ("hud", "mode"): ("auto", "all", "game", "quiet"),
        ("hud", "monitor"): (0, 1, 2),
        ("hud", "opacity"): (0.6, 0.75, 0.92, 1.0),
        ("hud", "hotkey"): "hotkey",
        ("hud", "mode_hotkey"): "hotkey",
        ("hud", "history_hotkey"): "hotkey",
        ("timeline", "enabled"): (True, False),
        ("timeline", "every"): (15, 30, 60, 120),
        ("timeline", "keep_days"): (7, 30, 90),
        # Computer control (#1375, #1378, #1380, #1383): Settings → Computer control
        ("drive", "allow_drive_mode"): (True, False),
        ("drive", "own_pointer"): (True, False),
        ("drive", "speed"): ("deliberate", "balanced", "fast"),
        ("drive", "takeover_tolerance"): (4, 8, 16, 32),
        ("drive", "on_takeover"): ("pause", "stop"),
        ("drive", "resume_after"): (1.5, 2.5, 4, 8),
        ("live", "hotkey"): "hotkey",
        ("live", "keep_focus"): (True, False),
        ("live", "instructions"): "note",
        ("live", "auto_stop"): (0, 0.8, 1.2, 2),
        ("live", "talk_key"): ("", "<f9>", "<f10>", "<pause>", "<scroll_lock>"),
        ("live", "stream"): (True, False),
        ("live", "direct_voice"): (True, False),
        ("live", "one_model"): (True, False),
        ("live", "one_alice"): (True, False),
        ("live", "one_model_thinking"): ("auto", "low", "medium", "high"),
        ("computer_use", "drive_takeover_guard"): (True, False),
        ("computer_use", "guide_mode"): (True, False),
        ("hud", "start_for_guide"): (True, False),
        ("hud", "guide_tint"): ("aqua", "blue", "green", "yellow", "orange", "pink", "violet"),
        ("hud", "guide_label_size"): ("normal", "large"),
        ("hud", "guide_label_background"): ("glass", "light", "dark"),
        ("hud", "guide_label_near"): (True, False),
        ("hud", "pointer_text"): (True, False),
        ("computer_use", "instant_commands"): (True, False),
        ("computer_use", "diff_perception"): (True, False),
        ("computer_use", "verify_outcomes"): (True, False),
        ("computer_use", "stream_commands"): (True, False),
        ("computer_use", "background_mode"): (True, False),
        ("safety", "kill_switch"): (True, False),
        ("safety", "hide_password_managers"): (True, False),
        ("safety", "never_capture_apps"): "names",
        ("safety", "private_target_only"): "names",
    }
    # Numbers that may also be a value of your own (Settings, #1095): any whole number in this range
    ASSISTANT_RANGES = {
        ("agent", "turn_token_budget"): (10_000, 20_000_000),
        ("agent", "max_steps"): (10, 2000),
        ("agent", "session_max_steps"): (20, 10_000),
        ("notify", "reply_min_seconds"): (1, 600),
        ("notify", "phone_away_minutes"): (1, 240),
        ("greeting", "away_minutes"): (5, 1440),
        ("kairos", "daily_wakes"): (1, 200),
        ("kairos", "daily_tokens"): (10_000, 20_000_000),
        ("timeline", "every"): (5, 3600),
        ("timeline", "keep_days"): (1, 365),
        ("drive", "takeover_tolerance"): (1, 64),
    }

    def assistant_values(self) -> dict[str, Any]:
        """The config.toml values the Settings window may change, as "section.key": value. Pages that show only these
        read them here, without the health checks and lists /api/assistant also builds."""
        from alice import timeline

        return {**{f"{sec}.{key}": (self.cfg.data.get(sec) or {}).get(key) for sec, key in self.ASSISTANT_SETTINGS},
                "timeline.supported": timeline.recording_supported()}

    def assistant(self) -> dict[str, Any]:
        from alice.connect import oauth, store
        from alice.doctor import run_all
        from alice.permissions import Permissions, project_rules, project_rules_trusted
        from alice.skills import load_agents, load_skills
        from alice.tools import gmail

        cfg_rules = self.cfg.data.get("permissions") or {}
        proj = project_rules(self.ctx.cwd, include_untrusted=True)
        trusted = project_rules_trusted(self.ctx.cwd)
        rules = [{"kind": k, "rule": r, "source": "config"} for k in ("allow", "ask", "deny")
                 for r in cfg_rules.get(k, []) or []]
        rules += [{"kind": k, "rule": r, "source": "project", "untrusted": k == "allow" and not trusted}
                  for k in ("allow", "ask", "deny") for r in proj.get(k, [])]
        return {
            "checks": [c.__dict__ for c in run_all(self.cfg, self.ctx.cwd, network=False)],
            "settings": self.assistant_values(),
            "rules": rules,
            "rule_problems": [text for file in Permissions().files(self.ctx) if (text := file.text())],
            "project": str(self.ctx.cwd),
            "gmail": [{"account": a, "email": store.get(gmail.PREFIX + a).get("email", ""),
                       "ended": oauth.needs_sign_in(gmail.PREFIX + a)} for a in gmail.accounts()],
            "google_ready": bool(os.environ.get("GOOGLE_CLIENT_ID", "").strip()),
            # off ones too, so Settings can turn them back on (#1158); where: which folder a save would change
            "skills": [{"name": k.name, "description": k.description, "path": str(k.path.parent), "off": k.off,
                        "where": self._skill_where(k.path.parent.parent, "skills")}
                       for k in load_skills(self.ctx.cwd, include_off=True).values()],
            "agents": [{"name": a.name, "description": a.description, "path": str(a.path), "off": a.off,
                        "where": self._skill_where(a.path.parent if a.path else None, "agents")}
                       for a in load_agents(self.ctx.cwd, include_off=True).values()],
        }

    # ------------------------------------------------------------------ BUDDY and KAIROS
    def buddy_view(self) -> dict[str, Any]:
        from alice import buddy

        try:
            router = self.agent.router
        except AttributeError:
            router = None
        return buddy.view(self.cfg, router=router)

    def buddy_action(self, action: str, value: str = "") -> dict[str, Any]:
        from alice import buddy

        if action not in ("pet", "feed", "rename", "play", "reroll"):
            return {"ok": False, "error": _("unknown action")}
        return {"ok": True, "text": buddy.act(action, value), "buddy": buddy.view(self.cfg)}

    def kairos_view(self) -> dict[str, Any]:
        from alice import kairos

        return {**kairos.view(cfg=self.cfg), "enabled": kairos.is_enabled(self.cfg)}

    def kairos_action(self, action: str) -> dict[str, Any]:
        from alice import kairos

        if action == "wake":
            if not kairos.request_wake(cfg=self.cfg):  # off: nothing would wake, say so instead of a silent no-op
                return {"ok": False, "reason": "off", **self.kairos_view()}
        elif action in ("on", "off"):
            kairos.set_enabled(self.cfg, action == "on")
            self.cfg.data.setdefault("kairos", {})["enabled"] = action == "on"
        else:
            return {"ok": False, "error": _("unknown action")}
        return {"ok": True, **self.kairos_view()}

    def assistant_set(self, section: str, key: str, value: Any) -> bool:
        from alice.app import setting_kinds
        from alice.config import set_config_value

        allowed = self.ASSISTANT_SETTINGS.get((section, key))
        if allowed is None:
            return False
        if isinstance(allowed, str):
            value = setting_kinds.check(allowed, value, setting_kinds.CHOICES.get((section, key), ()))
            if value is None:
                return False
        else:
            if isinstance(value, bool) != isinstance(allowed[0], bool):
                return False
            span = self.ASSISTANT_RANGES.get((section, key))
            own = span is not None and type(value) is int and span[0] <= value <= span[1]
            if value not in allowed and not own:
                return False
            if isinstance(allowed[0], float):
                value = float(value)  # the page's 1 is the volume 1.0; config.toml keeps the kind it had
        self.cfg.data.setdefault(section, {})[key] = value
        set_config_value(section, key, value)
        return True

    def assistant_refusal(self, section: str, key: str, value: Any) -> str:
        """Why assistant_set refused this value, in words the Settings window shows (#1145)."""
        from alice.app import setting_kinds

        allowed = self.ASSISTANT_SETTINGS.get((section, key))
        if allowed is None:
            return _("unknown setting: {name}", name=f"{section}.{key}")
        if isinstance(allowed, str):
            return setting_kinds.refusal(allowed, setting_kinds.CHOICES.get((section, key), ()))
        if isinstance(allowed[0], bool):
            return _("this setting is on or off")
        span = self.ASSISTANT_RANGES.get((section, key))
        if span is not None:
            return _("a whole number from {low} to {high}", low=f"{span[0]:,}", high=f"{span[1]:,}")
        return _("one of: {choices}", choices=", ".join(str(x) for x in allowed))

    def assistant_action(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        from alice.connect import oauth, store
        from alice.tools import gmail

        if action == "rules_trust":
            from alice.permissions import NotSaved, trust_project_rules

            try:
                return {"ok": trust_project_rules(self.ctx.cwd)}
            except (NotSaved, OSError) as e:
                return {"ok": False, "error": str(e)}
        if action == "rule_delete":
            from alice.permissions import NotSaved, remove_project_rule

            try:
                return {"ok": remove_project_rule(self.ctx.cwd, str(d.get("kind")), str(d.get("rule")))}
            except (NotSaved, OSError) as e:
                return {"ok": False, "error": str(e)}
        if action == "gmail_logout":
            return {"ok": store.forget(gmail.PREFIX + str(d.get("account", "")))}
        if action == "gmail_connect":
            acc = str(d.get("account", "")).strip().lower()
            if not re.fullmatch(r"[a-z0-9_-]{1,30}", acc):
                return {"ok": False, "error": _("the name may only use letters, digits, - and _ (e.g. school)")}
            if not oauth.client_to_connect(gmail.PREFIX + acc, "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET")[0]:
                return {"ok": False, "error": _("set up Google first: Connections → Services → Google")}

            def run() -> None:
                try:
                    email = gmail.connect(acc, emit=lambda s: None)
                    self.ui.info(_("Gmail connected: {account}", account=acc) + (f" ({email})" if email else ""))
                except Exception as e:  # noqa: BLE001
                    self.ui.info(_("Gmail could not connect ({account}): {error}", account=acc, error=e), "err")

            threading.Thread(target=run, daemon=True, name="alice-gmail-connect").start()
            return {"ok": True, "started": True}
        return {"ok": False, "error": _("unknown action: {action}", action=action)}

    # ------------------------------------------------------------------ Voice tab
    # One short sample per speech language: a Turkish sample should not be played to an English speaker.
    PREVIEW_TEXTS = {
        "en": "Hi, I'm Alice. What are we doing today? Want me to tidy up those downloads first?",
        "tr": "Selam, ben Alice. Bugün ne yapıyoruz? İstersen önce şu indirmeleri bir toparlayayım.",
    }

    @staticmethod
    def preview_text(language: str) -> str:
        """Sample sentence for a speech language, with English as the fallback for unknown ones."""
        return AppState.PREVIEW_TEXTS.get(language) or AppState.PREVIEW_TEXTS["en"]

    @staticmethod
    def preview_path(name: str, language: str) -> Path:
        """Cache file per voice and language so a sample made in one language is never reused in another."""
        return alice_home() / "voice" / "previews" / f"{name}-{language}.wav"

    def voice_view(self) -> dict[str, Any]:
        from alice.voice.tts import ALL_GEMINI_VOICES

        v = self.cfg.data.get("voice", {})
        key_env = self.cfg.data.get("providers", {}).get("gemini", {}).get("api_key_env", "GEMINI_API_KEY")
        from alice.voice import one_model

        return {"live": str(v.get("live_voice", "Kore")), "speaker": self._live_speaker(), "one_model": one_model.enabled(self.cfg),
                "chatgpt_voice": str(v.get("live_realtime_voice", "marin")), "tts": str(v.get("tts_cloud", "gemini:Aoede")),
                "can_preview": bool(os.environ.get(key_env, "").strip()),
                "voices": [{"name": n, "desc": _(d)} for n, d in ALL_GEMINI_VOICES.items()]}

    def _live_speaker(self) -> str:
        """Whose voice "Hey Alice" speaks with, as far as it shows without asking: "ChatGPT", or "" for Gemini."""
        from alice.voice import one_model

        backend = str((self.cfg.data.get("voice", {}) or {}).get("live_backend", "auto")).strip().lower()
        if backend == "gemini" or one_model.enabled(self.cfg):
            return ""
        try:
            from alice.voice.live_chatgpt import RealtimeSession

            return "ChatGPT" if RealtimeSession(self.cfg, None).available else ""
        except Exception:  # noqa: BLE001 - not set up: Gemini speaks
            return ""

    def voice_preview(self, name: str) -> dict[str, Any]:
        """Short sample in the speech language with this voice (wav, base64), cached per voice and language."""
        import base64

        from alice.i18n import speech_language
        from alice.voice.tts import ALL_GEMINI_VOICES, TTSError, make_cloud

        if name not in ALL_GEMINI_VOICES:
            return {"ok": False, "error": _("unknown voice: {name}", name=name)}
        language = speech_language(self.cfg.data.get("voice", {}).get("language", "auto"))
        path = self.preview_path(name, language)
        if not path.is_file():
            tts = make_cloud(self.cfg, f"gemini:{name}")
            if tts is None:
                return {"ok": False, "error": _("a Gemini key is needed for the sample (Connections → Model keys and accounts)")}
            try:
                audio = tts.synth(self.preview_text(language), "happy")
            except TTSError as e:
                return {"ok": False, "error": _("could not make the sample: {error}", error=e)}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(audio.to_wav())
        return {"ok": True, "audio": base64.b64encode(path.read_bytes()).decode()}

    def set_voice(self, name: str) -> dict[str, Any]:
        """Make Live and standard spoken responses use the same voice."""
        from alice.config import set_config_value
        from alice.voice.tts import ALL_GEMINI_VOICES

        if name not in ALL_GEMINI_VOICES:
            return {"ok": False, "error": _("unknown voice: {name}", name=name)}
        v = self.cfg.data.setdefault("voice", {})
        v["live_voice"], v["tts_cloud"] = name, f"gemini:{name}"
        set_config_value("voice", "live_voice", name)
        set_config_value("voice", "tts_cloud", f"gemini:{name}")
        return {"ok": True}

    _setup = None

    @property
    def setup(self):
        """/api/setup: the one-time jobs (models' check, Google, phone, DCS, plugins, shortcut) of the pages they are on."""
        if self._setup is None:
            from alice.app.setup_panel import SetupPanel

            self._setup = SetupPanel(self.cfg, self.router, self.system)
        return self._setup

    _features = None

    @property
    def features(self):
        """First-run wizard and Settings → System → Core → Manage features: optional features installed from the app."""
        if self._features is None:
            from alice.app.features_panel import FeaturesPanel

            self._features = FeaturesPanel(self)
        return self._features

    _account = None

    @property
    def account(self):
        """Settings → Connections → Cloud and phone: this PC's ALICE account, devices and recovery code."""
        if self._account is None:
            from alice.app.account_panel import AccountPanel

            self._account = AccountPanel()
        return self._account

    _journal = None

    @property
    def journal(self):
        """Notes (the Memory page), the morning summary and weekly report (Automations), and System → Activity."""
        if self._journal is None:
            from alice.app.journal import Journal

            self._journal = Journal(self.cfg)
        return self._journal

    _tasks = None

    @property
    def tasks(self):
        """Tasks ("Görevler"): standing background responsibilities and the approvals inbox."""
        if self._tasks is None:
            from alice.app.tasks_panel import TasksPanel

            self._tasks = TasksPanel(self.cfg, self.router)
        return self._tasks

    _automations = None

    @property
    def automations(self):
        """Automations → Rules and tasks: rules, scheduled tasks, feeds."""
        if self._automations is None:
            from alice.app.automations import Automations

            self._automations = Automations(self.router, self.cfg, wakes=self.wakes.wakes)
        return self._automations

    _system = None

    @property
    def system(self):
        """System → Core: background ALICE and voice assistant."""
        if self._system is None:
            from alice.app.system import SystemPanel

            self._system = SystemPanel(self.cfg, restart_core=self._restart_core)
        return self._system

    def _restart_core(self) -> bool:
        """System panel: restart core if app is running inside core (path used during updates)."""
        if self.restart_hook is None:
            return False
        threading.Thread(target=self._restart_soon, daemon=True, name="alice-restart").start()
        return True

    _enroll = None

    @property
    def enroll(self):
        """Settings → ALICE → Voice → Voiceprint (GUI version of alice voice enroll)."""
        if self._enroll is None:
            from alice.voice.enroll import EnrollSession

            self._enroll = EnrollSession()
        return self._enroll

    def enroll_action(self, action: str) -> dict[str, Any]:
        fn = {"start": self.enroll.start, "test": self.enroll.test, "install": self.enroll.install,
              "cancel": self.enroll.cancel, "remove": self.enroll.remove, "done": self.enroll.done,
              "skip": self.enroll.skip}.get(action)
        return fn() if fn else {"ok": False, "error": _("unknown action: {action}", action=action)}

    # ------------------------------------------------------------------ Memory tab
    @property
    def calls(self) -> Any:
        """Voice call with phone (alice/app/call.py); initialized on first use."""
        if getattr(self, "_calls", None) is None:
            from alice.app.call import CallManager

            self._calls = CallManager(self)
        return self._calls

    def live_voice_action(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        voice, tid = self.live_voice, str(d.get("id") or "")
        if action == "start":
            return voice.start(open_mic=d.get("open") is True, one=d.get("one") is True, mic=str(d.get("mic") or ""), rate=d.get("rate"))
        if action == "note":
            return voice.note(d)
        if action == "mic":
            try:
                return voice.mic(tid, base64.b64decode(str(d.get("pcm", "")), validate=True), d.get("plain") is True)
            except ValueError:
                return {"ok": False, "live": False}
        if action == "attach":
            return voice.attach(tid, d.get("attached"))
        if action == "files":
            return voice.attach_files(tid, d.get("files"), d.get("images"))
        if action == "end":
            return voice.end(tid)
        if action == "cancel":
            return voice.cancel(tid)
        return {"ok": False, "error": _("unknown action: {action}", action=action)}

    def call_action(self, action: str, d: dict[str, Any]) -> dict[str, Any]:
        mgr = self.calls
        cid = str(d.get("id", ""))
        try:
            if action == "start":
                return mgr.start()
            if action == "ring":  # ALICE calls the user (desktop test, automation)
                return mgr.ring(str(d.get("reason", "")), str(d.get("message", "")) or "Selam, ben ALICE.")
            if action == "answer":
                return mgr.answer(cid)
            if action == "decline":
                return mgr.decline(cid)
            if action == "say":
                return mgr.say(cid, str(d.get("text", "")), typed=bool(d.get("typed")))
            if action == "hangup":
                return mgr.hangup(cid)
            if action == "mic":
                try:
                    pcm = base64.b64decode(str(d.get("pcm", "")), validate=True)
                except ValueError:
                    return {"ok": False, "error": _("corrupt audio")}
                return mgr.mic(cid, pcm)
            if action == "interrupt":
                return mgr.interrupt(cid)
        except KeyError as e:
            return {"ok": False, "error": str(e.args[0]) if e.args else _("no call")}
        return {"ok": False, "error": _("unknown action: {action}", action=action)}

    def all_uis(self) -> list[Any]:
        """UIs of all live chats: foreground, background workers, and phone call. Permission and choice responses
        route to the asking chat (previously routed only to foreground chat, leaving background prompts unanswered)."""
        with self._chats_lock:
            chats = self._open_chats()
        calls = getattr(self, "_calls", None)
        c = calls.active() if calls is not None else None
        if c is not None and c.chat is not None:
            chats.append(c.chat)
        return [ch.ui for ch in chats]

    # ------------------------------------------------------------------ Keys tab
    def keys(self) -> dict[str, Any]:
        """API keys: which are populated, where to obtain them. Full values are never sent to browser.
        Also includes additional keys (GEMINI_API_KEY_2...) and pool status for model providers."""
        from alice.config import env_catalog, env_path, mask_secret, overridden_keys, read_env

        in_file, overridden = read_env(), set(overridden_keys())
        cfgs = self.router.providers_cfg
        providers = {pc.api_key_env: name for name, pc in cfgs.items() if pc.api_key_env}
        catalog = env_catalog()
        known = {e["key"] for e in catalog}
        keyless = self._keyless_servers()
        providers.update(keyless)
        for name, pc in cfgs.items():  # custom providers added via UI
            # a server added without a key gets its row too, under the key name it would use (#1231)
            env = pc.api_key_env or self._server_key_env(name)
            if pc.custom and env not in known and (pc.api_key_env or env in keyless):
                catalog.append({"key": env, "label": name, "url": "", "help": pc.base_url, "group": "model",
                                "part_of": env, "field": _("Key")})
        pools = self.router.key_status()
        rows = []
        for e in catalog:
            key = e["key"]
            val = in_file.get(key) or ""
            env_val = os.environ.get(key, "").strip()
            source = "file" if val else "pc" if self.pc_keys.uses(key) else ("env" if env_val else "")
            row = {**e, "set": bool(source), "source": source, "preview": mask_secret(val or env_val),
                   "provider": providers.get(key, "")}
            if key in overridden:  # said where the page shows the key's end, and in the row's hint
                hint = _("another {key} in the system's environment variables is used in place of this one", key=key)
                row["preview"] += " · " + hint
                row["help"] = " ".join(t for t in (hint + ".", row["help"]) if t)
            if source and key in self._key_checks:
                row["check"] = self._key_checks[key]
            if row["provider"]:
                pc = cfgs[row["provider"]]
                row["custom"] = pc.custom
                if pc.custom:
                    row["context"] = self._server_context(row["provider"])
                if key in keyless and not row["set"]:
                    row["keyless"] = True  # it works without a key; one can still be added later
                row["extra"] = [{"key": k, "preview": mask_secret(os.environ.get(k, "")),
                                 "source": "file" if k in in_file else "pc" if self.pc_keys.uses(k) else "env"}
                                for k in self._extra_keys(key)]
                row["pool"] = pools.get(row["provider"], [])
            rows.append(row)
        return {"path": str(env_path()), "keys": rows, "pc_hint": self.pc_keys.hint(),
                "strategy": str(self.cfg.agent.get("key_strategy") or "round-robin")}

    @staticmethod
    def _server_key_env(name: str) -> str:
        """The .env name of an added server's key: LMSTUDIO_API_KEY for lmstudio."""
        return re.sub(r"[^A-Z0-9]", "_", name.upper()) + "_API_KEY"

    def _keyless_servers(self) -> dict[str, str]:
        """Servers added from the interface without a key (#1231): the key name each would use -> the server. Only
        names no other provider or catalog key already uses, so a key typed on that row can't land on another one."""
        from alice.config import env_catalog

        cfgs = self.router.providers_cfg
        taken = {e["key"] for e in env_catalog()} | {pc.api_key_env for pc in cfgs.values() if pc.api_key_env}
        out: dict[str, str] = {}
        for name, pc in cfgs.items():
            env = self._server_key_env(name)
            if pc.custom and not pc.api_key_env and env not in taken and env not in out:
                out[env] = name
        return out

    def _server_context(self, provider: str) -> dict[str, int]:
        """The context window ALICE uses for an added server's models (#1226, #1227): the smallest and the largest, since
        each model has its own. Empty while its models are not known yet."""
        pc = self.router.providers_cfg[provider]
        ids = list(pc.models or []) or sorted(self.router.current_models(provider) or [])
        sizes = [self.router.context_limit(f"{provider}:{m}") for m in ids[:200]]
        return {"min": min(sizes), "max": max(sizes), "models": len(sizes)} if sizes else {}

    @staticmethod
    def _extra_keys(base: str) -> list[str]:
        """BASE_2, BASE_3...: names of populated additional keys in environment (in order)."""
        rx = re.compile(rf"{re.escape(base)}_(\d+)")
        found = [(int(m.group(1)), k) for k, v in os.environ.items() if (m := rx.fullmatch(k)) and v.strip()]
        return [k for _order, k in sorted(found)]

    def _key_owner(self, key: str) -> tuple[str, str] | None:
        """Is it a writable key name: (base name, provider). Catalog or UI-added provider key
        and their secondary keys (GEMINI_API_KEY_2 ... _50)."""
        from alice.config import env_catalog

        known = {e["key"] for e in env_catalog()}
        bases = {pc.api_key_env: name for name, pc in self.router.providers_cfg.items() if pc.api_key_env}
        known |= {k for k, n in bases.items() if self.router.providers_cfg[n].custom}
        keyless = self._keyless_servers()  # a key added later to a server added without one (#1231)
        bases.update(keyless)
        known |= set(keyless)
        if key in known:
            return key, bases.get(key, "")
        m = re.fullmatch(r"(.+)_(\d+)", key)
        if m and m.group(1) in bases and 2 <= int(m.group(2)) <= 50:
            return m.group(1), bases[m.group(1)]
        return None

    def set_key(self, key: str, value: str) -> dict[str, Any]:
        """Write to .env and use right away: provider initialized with new key in session, its model list read.
        A model key is tried first (#1147): one the provider turns away is not written, and the reason comes back."""
        from alice.config import set_env_value

        owner = self._key_owner(key)
        if owner is None:
            return {"ok": False, "error": _("unknown key: {key}", key=key)}
        check = self._try_key(owner[1], value) if owner[1] and value.strip() and not any(c in value for c in "\r\n\x00") else None
        if check and check["state"] == "rejected":
            return {"ok": False, "check": check,
                    "error": _("{provider} didn't accept this key: {error}", provider=owner[1], error=check["error"])}
        try:
            set_env_value(key, value)
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}
        self.pc_keys.again()  # deleted here: the computer's counts again
        self._git_name({key})
        server = self._keyless_servers().get(key)
        if server and value.strip():
            # a server added without a key now has one: it reads it from here on (#1231)
            from alice.config import set_config_value

            set_config_value(f"providers.{server}", "api_key_env", key)
            self.cfg.data.setdefault("providers", {}).setdefault(server, {})["api_key_env"] = key
            self.router.reload_providers(server)
        if check:
            self._key_checks[key] = check
        else:
            self._key_checks.pop(key, None)
        for name, pc in self.router.providers_cfg.items():
            if pc.api_key_env == owner[0] or (key in pc.base_url):
                # Previous invalid key may have shut down provider with "auth"; recreate pool with the new key.
                self.router.reload_providers(name)
        if value.strip():
            # its models join the orders as soon as its list has been read (in the background)
            self.router.read_lists([n for n, pc in self.router.providers_cfg.items()
                                    if pc.api_key_env == owner[0] or key in pc.base_url])
        return {"ok": True, "check": check} if check else {"ok": True}

    @staticmethod
    def _git_name(names: set[str]) -> None:
        """A new GitHub key says who the person's commits are by (web_git.py)."""
        from alice.tools.github import TOKEN_ENVS

        if hosts.place() == hosts.WEB and names & set(TOKEN_ENVS):
            from alice.app import web_git

            web_git.learn()

    def _keys_changed(self, names: set[str]) -> None:
        """Keys that came from the person's computer, or went (pc_keys.py): no client goes on with an old one."""
        self._git_name(names)
        mine = [n for n, pc in self.router.providers_cfg.items() if any(
            k in pc.base_url or pc.api_key_env and re.fullmatch(re.escape(pc.api_key_env) + r"(_\d+)?", k) for k in names)]
        for k in names:
            self._key_checks.pop(k, None)
        for router in (self.router, getattr(self.core, "_router", None)):
            for n in mine if router is not None else ():
                router.reload_providers(n)
        self.router.read_lists(mine)

    def _try_key(self, provider: str, value: str) -> dict[str, str] | None:
        """A short request with this key alone: the provider's model list, which costs nothing and sends no message.
        works / rejected (the provider said the key is wrong) / untried (no answer, the network, an error that says
        nothing about the key). None when the provider can't be asked that way (no model list, address not complete)."""
        from alice.providers.openai_compat import ProviderError

        pc = self.router.providers_cfg.get(provider)
        if pc is None or "${" in pc.base_url or pc.auth:
            return None
        try:
            client = self.router.client_with_key(provider, value.strip())
        except Exception as e:  # noqa: BLE001 - a client that can't be made is a key we couldn't try
            return {"state": "untried", "error": str(e)}
        lister = getattr(client, "list_models", None)
        out: dict[str, str] = {}

        def close() -> None:
            shut = getattr(client, "close", None)
            if callable(shut):
                try:
                    shut()
                except Exception:  # noqa: BLE001
                    pass

        if not callable(lister):
            close()
            return None

        def run() -> None:
            try:
                lister()
                out["state"] = "works"
            except ProviderError as e:
                out.update(state="rejected" if e.kind == "auth" else "untried",
                           error=re.sub(r"^\[\w+\] ", "", str(e)))
            except Exception as e:  # noqa: BLE001
                out.update(state="untried", error=str(e) or type(e).__name__)
            finally:
                close()

        t = threading.Thread(target=run, name="alice-key-try", daemon=True)
        t.start()
        t.join(KEY_TRY_TIMEOUT)
        if "state" not in out:
            return {"state": "untried", "error": _("no answer in {n} s", n=f"{KEY_TRY_TIMEOUT:g}")}
        return dict(out)

    def add_key(self, base: str, value: str) -> dict[str, Any]:
        """Add another key to provider (pool): into the first vacant slot. Duplicate key is not added."""
        owner = self._key_owner(base)
        if owner is None or owner[0] != base or not owner[1]:
            return {"ok": False, "error": _("extra keys can't be added to this key: {base}", base=base)}
        value = value.strip()
        if not value:
            return {"ok": False, "error": _("key is empty")}
        pc = self.router.providers_cfg[owner[1]]
        if value in pc.api_keys:
            return {"ok": False, "error": _("this key is already added")}
        if not os.environ.get(base, "").strip():
            return self.set_key(base, value)
        n = 2
        while os.environ.get(f"{base}_{n}", "").strip():
            n += 1
        return {**self.set_key(f"{base}_{n}", value), "key": f"{base}_{n}"}

    def set_key_strategy(self, strategy: str) -> dict[str, Any]:
        from alice.config import set_config_value

        if strategy not in ("round-robin", "fill-first"):
            return {"ok": False, "error": _("round-robin or fill-first")}
        self.cfg.data.setdefault("agent", {})["key_strategy"] = strategy
        set_config_value("agent", "key_strategy", strategy)
        for pool in [c for c in self.router._clients.values() if hasattr(c, "strategy")]:
            pool.strategy = strategy
        return {"ok": True}

    def add_provider(self, d: dict[str, Any]) -> dict[str, Any]:
        """Add an OpenAI-compatible server from the UI (LM Studio, vLLM, LiteLLM, custom proxy, another cloud).
        Attempts /models first; if unresponsive, it is not saved (force saves anyway)."""
        from alice.config import ProviderConfig, set_config_value, set_env_value
        from alice.providers.openai_compat import OpenAICompatProvider, ProviderError

        name = str(d.get("name", "")).strip().lower()
        base_url = str(d.get("base_url", "")).strip().rstrip("/")
        key = str(d.get("key", "")).strip()
        models = [m.strip() for m in str(d.get("models", "")).replace("\n", ",").split(",") if m.strip()]
        if not re.fullmatch(r"[a-z][a-z0-9_-]{1,23}", name):
            return {"ok": False, "error": _("the name must use lowercase letters, digits, - or _ (e.g. lmstudio)")}
        if name in self.router.providers_cfg and not self.router.providers_cfg[name].custom:
            return {"ok": False, "error": _("{name} is already a built-in provider", name=name)}
        try:
            ctx = int(str(d.get("max_input_tokens") or "").replace("_", "").replace(",", "").strip() or 0)
        except ValueError:
            ctx = -1
        if ctx and not 1000 <= ctx <= 10_000_000:
            return {"ok": False, "error": _("the context window must be a number of tokens, e.g. 128000")}
        if not re.fullmatch(r"https?://[^\s\"']+", base_url):
            return {"ok": False, "error": _("the address must start with http:// or https:// (e.g. http://localhost:1234/v1)")}
        env = self._server_key_env(name)
        found: list[str] = []
        try:
            client = OpenAICompatProvider(ProviderConfig(name=name, base_url=base_url, key_override=key), timeout=15)
            try:
                found = [str(m.get("id")) for m in client.list_models() if m.get("id")]
            finally:
                client.close()
        except ProviderError as e:
            if not d.get("force"):
                return {"ok": False, "error": _("the server did not answer: {error}", error=e), "can_force": True}
        sec = f"providers.{name}"
        set_config_value(sec, "base_url", base_url)
        set_config_value(sec, "api_key_env", env if key else "")
        set_config_value(sec, "custom", True)
        # Left empty: known models use their own window, others the 32000 default (#1226). Adding the same server
        # again empty overwrites an earlier value with 32000, which config reads as unset on a custom server.
        if ctx or "max_input_tokens" in (self.cfg.data.get("providers", {}).get(name) or {}):
            set_config_value(sec, "max_input_tokens", ctx or 32000)
        set_config_value(sec, "auto", bool(d.get("auto", True)))
        if models:
            set_config_value(sec, "models", models)
        if key:
            set_env_value(env, key)
        self.cfg.data.setdefault("providers", {})[name] = {
            "base_url": base_url, "api_key_env": env if key else "", "custom": True,
            "auto": bool(d.get("auto", True)), **({"max_input_tokens": ctx} if ctx else {}),
            **({"models": models} if models else {})}
        self.router.reload_providers(name)
        self.router.read_lists([name])
        return {"ok": True, "name": name, "models": models or found[:50]}

    def remove_provider(self, name: str) -> dict[str, Any]:
        from alice.config import remove_config_section, set_env_value

        pc = self.router.providers_cfg.get(name)
        if pc is None or not pc.custom:
            return {"ok": False, "error": _("only servers added from the interface can be removed")}
        remove_config_section(f"providers.{name}")
        for k in [pc.api_key_env, *self._extra_keys(pc.api_key_env)] if pc.api_key_env else []:
            set_env_value(k, "")
        self.cfg.data.get("providers", {}).pop(name, None)
        self.router.reload_providers(name)
        return {"ok": True}

    def set_update_mode(self, mode: str) -> bool:
        """Persist update behavior (config.toml [update] mode)."""
        from alice.config import set_config_value

        if mode not in ("auto", "notify", "off"):
            return False
        self.cfg.data.setdefault("update", {})["mode"] = mode
        set_config_value("update", "mode", mode)
        return True

    def _update_shown(self) -> bool:
        u = self.update
        return u is not None and (u.available or u.stale)

    def check_update(self, details: bool = True) -> dict[str, Any]:
        """Is there a new commit on the GitHub branch? Keeps result in state and publishes to the UI."""
        from alice import updater

        with self._update_lock:
            info = updater.check(self.cfg, details=details)
        self.update = info
        data = info.as_dict()
        if info.available or info.stale:
            self.bus.publish({"type": "update", **data})
        return data

    def apply_update(self, force: bool = False) -> dict[str, Any]:
        """Pull the update. On success, application restarts (a new window opens)."""
        from alice import updater

        from alice.app.host import working

        if working(self) or (self.core_busy is not None and self.core_busy()):
            return {"ok": False, "error": _("stop the current job first")}
        with self._update_lock:
            info = self.update if self._update_shown() else updater.check(self.cfg)
            if info.stale and not info.available:
                # Code is already downloaded (core or manual git pull): nothing to pull, restarting is sufficient.
                ok, msg = True, _("the new version is already downloaded ({sha})", sha=info.local[:7])
            else:
                ok, msg = updater.apply_update(info, self.cfg, force=force,
                                               emit=lambda s: self.bus.publish({"type": "info", "text": _("update: {text}", text=s)}))
        if ok:
            self.update = None
            self.bus.publish({"type": "info", "text": _("{message} — restarting ALICE", message=msg)})
            threading.Thread(target=self._restart_soon, daemon=True, name="alice-restart").start()
        return {"ok": ok, "note": msg, "restarting": ok}

    def _restart_soon(self) -> None:
        """Wait briefly for response to reach the UI, then restart with the same command."""
        import sys

        from alice import updater

        time.sleep(1.2)
        try:
            self.shutdown()
        except Exception:  # noqa: BLE001 - shutdown error should not block restarting
            pass
        if self.restart_hook is not None:
            self.restart_hook()  # core: releases lock and restarts, window moves to new address
            return
        # Allow new process to check again at launch: do not forward the flag.
        updater.restart([sys.executable, "-m", "alice", *sys.argv[1:]],
                        env={"ALICE_RESTARTED": ""})

    def watch_updates(self, first: Any = None) -> None:
        """Periodic background update check; notifies UI when an update is found. Also starts the planned
        usage-limit resumes (alice/limitwait.py), tells of tasks whose helpers ended with the last run and goes on with the
        saved watches and the wakes: these run only in the real app, not in tests."""
        from alice import updater

        self.resumer.start()
        self.tell_lost_helpers()
        self.wakes.start()  # before the watches: one that can't go on is an event too
        self.watches.start()
        if updater.settings(self.cfg).get("mode") == "off":
            return
        self.update = first
        def loop() -> None:
            if first is not None and (getattr(first, "available", False) or getattr(first, "stale", False)):
                time.sleep(2.0)  # wait until UI connects
                self.bus.publish({"type": "update", **first.as_dict()})
            wait = self._update_waits[0]  # first check right after launch, then minute intervals
            first_round = first is None  # if not checked at launch (notify mode, disabled check) check immediately
            last = 0.0
            while not self._update_stop.wait(wait):
                wait = self._update_waits[1]
                try:
                    u = self.update
                    # If new version is waiting for CI, check every few minutes instead of hourly: ALICE launched
                    # after merge kept saying "CI running" and hid the new version for an hour.
                    waiting_ci = u is not None and getattr(u, "ci", "") == "pending" and \
                        time.monotonic() - last >= updater.CI_RECHECK
                    if (first_round or waiting_ci or updater.due(self.cfg)) and not (self.agent.busy or self._queued):
                        first_round = False
                        last = time.monotonic()
                        self.check_update()
                except Exception:  # noqa: BLE001 - update check should not crash the app
                    pass

        threading.Thread(target=loop, daemon=True, name="alice-update").start()

    def team_snapshot(self) -> dict[str, Any] | None:
        """Mini card in chat: ALICE's last project; if finished, the newest active project."""
        team = self.ctx.state.get("team")
        if team is None or not team.active():
            live = sorted((t for t in self._teams().values() if t.active()), key=lambda t: -t.created)
            team = live[0] if live else team
        return team.snapshot() if team is not None else None

    # -------------------------------------------------------------- projects
    def _teams(self) -> dict[str, Any]:
        return self.ctx.state.setdefault("teams", {})

    def get_team(self, pid: str):
        """Return the live project or project from disk (loading it)."""
        from alice.team import Team
        from alice.tools.base import ToolError

        teams = self._teams()
        if pid in teams:
            return teams[pid]
        try:
            team = Team.load(pid, self.ctx, int(self.cfg.agent.get("team_max_parallel", 5)), self.bus.publish)
        except (OSError, ValueError, KeyError) as e:
            raise ToolError(_("project not found: {pid}", pid=pid)) from e
        teams[team.id] = team
        return team

    def projects(self) -> list[dict[str, Any]]:
        from alice.team import list_projects

        live = {t.id: t for t in self._teams().values()}
        rows = []
        for row in list_projects():
            t = live.pop(row["id"], None)
            rows.append(self._project_row(t) if t is not None else {**row, "active": False})
        rows = [self._project_row(t) for t in live.values()] + rows
        return rows

    @staticmethod
    def _project_row(t) -> dict[str, Any]:
        from alice.team_store import ROW_FIELDS

        return {"id": t.id, "title": t.title, "goal": t.goal, "created": t.created, "updated": time.time(),
                "origin": t.origin, "cwd": str(t.cwd), "active": t.active(), "status": t.status(),
                "questions": sum(1 for q in t.questions if not q.get("answer")),
                "members": [{k: getattr(m, k) for k in ROW_FIELDS} for m in list(t.members.values())]}

    def project_detail(self, pid: str, member: str = "") -> dict[str, Any]:
        team = self.get_team(pid)
        out = team.snapshot()
        out["log"] = [{"from": x.sender, "to": x.to, "text": x.text, "at": x.at} for x in team.log[-300:]]
        from alice.site import find_entry, last_change

        entry = find_entry(team.cwd)
        if entry:
            out["preview"] = {"entry": entry, "base": f"/preview/{self.preview_token}/{team.id}/"}
            if member == "__preview":
                out["preview"]["changed"] = last_change(team.cwd)
        if member == "__preview":
            return out  # if site is not found, UI closes the preview
        if member == "__council":  # project-level councils: plan, final, ask council
            out["council_list"] = team.councils
            return out
        if member == "__timeline":
            out["timeline"] = team.timeline_view()
            return out
        if member:
            from alice.team import LEAD, LeadAssign, LeadDiff, LeadReview, TeamSend, TeamWait

            view = team.thread_view(member)
            agent = team.lead_agent if member == LEAD else team.members[member].agent
            tools = {**self.agent.tools, **({"team_send": TeamSend(team, member), "team_wait": TeamWait(team, member),
                                             "message": TeamSend(team, LEAD), "assign": LeadAssign(team),
                                             "review": LeadReview(team), "diff": LeadDiff(team)}
                                            if agent is None else agent.tools)}
            out["member"] = {**{k: v for k, v in view.items() if k != "messages"},
                             "history": display_history(view["messages"], tools)}
        return out

    def tell_phone(self, title: str, text: str) -> None:
        """A reminder that is due, to the phone app at once: also when you are at the computer. The app reads it from
        /api/remote/status too and shows it once, so the text is cut the same way there."""
        from uuid import uuid4

        self.bus.publish({"type": "reply_done", "sid": f"job-{uuid4().hex[:8]}", "title": title,
                          "text": text[:240], "task": True, "phone": True, "job": True})

    def create_project(self, d: dict[str, Any]) -> str:
        from alice.team import THINKING, Team
        from alice.tools.base import ToolError

        goal = str(d.get("goal") or "").strip()
        specs = [a for a in d.get("agents") or [] if isinstance(a, dict)]
        if not goal:
            raise ToolError(_("the goal is empty"))
        if len(specs) > 8:
            raise ToolError(_("at most 8 agents"))
        with self.at(str(d.get("sid") or "")) as shown:  # the folder of the chat that page shows
            cwd = shown.ctx.resolve(str(d["cwd"])) if d.get("cwd") else shown.ctx.cwd
        if not cwd.is_dir():
            raise ToolError(_("folder not found: {path}", path=cwd))
        lead_model = str(d.get("lead_model") or "auto").strip()
        lead_thinking = str(d.get("lead_thinking") or "default")
        team = Team(self.ctx, goal, int(self.cfg.agent.get("team_max_parallel", 5)), self.bus.publish, origin="user",
                    review=d.get("review") is not False, council=d.get("council") is not False, lead_model=lead_model,
                    check=str(d.get("check") or ""), pr=bool(d.get("pr")),
                    lead_thinking=lead_thinking if lead_thinking in THINKING else "default", cwd=cwd)
        team._check_model(lead_model, _("lead"))
        team.plan_council = d.get("plan_council") is not False
        for spec in specs:
            team.add(spec)
        self._teams()[team.id] = team
        team.start(plan=not specs)
        return team.id

    def project_action(self, pid: str, action: str, name: str = "", text: str = "",
                       agent: dict[str, Any] | None = None, files: Any = None) -> str:
        from alice.team import USER
        from alice.tools.base import ToolError

        team = self.get_team(pid)
        if action == "stop":
            if name and name not in team.members:
                raise ToolError(_("there is no '{name}' in the project", name=name))
            team.stop(name or None)
            return _("stopped")
        if action == "resume":
            team.resume()
            return _("resuming")
        if action == "send":
            if files:
                from alice.app import attachments

                try:
                    text = f"{text}\n\n{attachments.paths_note(files)}".strip()
                except attachments.UploadError as e:
                    raise ToolError(str(e)) from None
            return team.send(USER, name or "all", text)
        if action == "answer":
            team.answer(name, text)  # name: question ID
            return _("answer sent")
        if action in ("approve", "revise"):
            return team.review_member(name, action == "approve", text, by=USER)
        if action == "save_template":
            tpl = team.save_template(text or team.title)
            return _("template saved: {name}", name=tpl["name"])
        if action == "vote":
            dec = team.user_vote(name, text, str((agent or {}).get("note") or ""))
            return _("vote counted; council decision: {decision}", decision=dec)
        if action == "council":
            team.ask_council(name)
            return _("the council is meeting")
        if action == "restart":
            team.restart(name)
            return _("{name} started over", name=name)
        if action == "revert":
            files = team.revert(name)
            return _("{n} files reverted", n=len(files))
        if action == "add":
            m = team.add_member(agent or {})
            return _("{name} added", name=m.name)
        if action == "delete":
            if team.active():
                raise ToolError(_("stop the project first"))
            # Flag and deletion under save lock: an agent thread in the process of shutting down might be inside save()
            # (having passed the flag check); deleting without lock rewrote the file, reopening the deleted project
            # (observed in Windows CI).
            with team._save_lock:
                team.deleted = True
                team.path().unlink(missing_ok=True)
            team.cleanup()
            team.drop_worktrees()
            self._teams().pop(team.id, None)
            if self.ctx.state.get("team") is team:
                self.ctx.state.pop("team", None)
            return _("deleted")
        raise ToolError(_("unknown action: {action}", action=action))

    def send(self, text: str, images: list[str] | None = None, sid: str = "",
             background: bool = False, files: list[dict[str, Any]] | None = None,
             client: str = "", note: str = "", mid: str = "", first: str = "",
             timing: dict[str, Any] | None = None, pasted: list[str] | None = None) -> tuple[bool, str | None]:
        """background: a result of ALICE's own background work, not something the user typed.
        files: files attached to the message (already checked by attachments.clean_files).
        client: where the user wrote it ("phone" from the phone app, "" on this computer): ALICE is told, so it doesn't
        act as if the user could see this computer's screen.
        note: a line only the model reads with the message (FOCUS_NOTE); the chat shows the message as written.
        mid: the message's id (the phone's client_message_id); a message for a working chat gets one if it has none,
        and its receipt (queued, delivered, read, or dropped) follows it as "receipt" events (#1397).
        first: ALICE Live only, the key of the first step the live voice model chose for this message
        (alice/app/live_voice.py).
        pasted: the parts the page saw being pasted: the model reads them as text from elsewhere.
        timing: ALICE Live only, how the message came in and what the bar measured before it (#1584,
        alice/telemetry/request.py)."""
        from alice.app import live as live_bar
        from alice.modes import dry_run as preview
        from alice.modes.policy import current_mode

        if closed := self.read_only(sid or self.chat.sid):
            return False, closed
        if background and sid and (sid in self.deleted_sids or self._gone(sid)):  # a late report would bring the chat back
            return False, _("this chat was deleted")
        try:
            chat = self.chat if not sid or sid == self.chat.sid else self.chat_for(sid)
        except sess.ChatClosed as e:
            return False, str(e)
        aside = text.split(" ", 1)[0].lower() == "/btw"  # a side question is no turn: the waiting work still goes on by itself
        if chat is not None and not background and not aside:
            # The user writes to a chat waiting for a usage limit: they take over. The chat answers with its own model
            # and mode, the ones both devices show for it: before (#1058), a message from the phone copied the
            # computer's front chat's model and mode into the phone's chat, so a chat in full access dropped to
            # whatever the computer's chat had (#1207).
            # Not "Cancelled": the user didn't press Cancel, they went on themselves (#1225).
            self.resumer.cancel(chat.sid, how="taken_over")
        if chat is None:
            return False, _("the limit of {n} background chats is reached; try again when one finishes",
                            n=self.MAX_BACKGROUND)
        if not background and not chat.busy and preview.active(chat.ctx) and live_bar.drive_allowed(self):
            preview.go_ahead(chat.ctx, text)
        if pasted:
            chat.agent.pastes[text] = pasted
        if text.split(" ", 1)[0].lower() == "/btw":
            question = text[4:].strip()
            if not question:
                self._drop_if_idle(chat)
                return False, _("usage: /btw <question>")
            threading.Thread(target=self._side_question, args=(chat, question), daemon=True, name="alice-btw").start()
            return True, None
        if background:
            with chat.later_lock:  # the end of the turn takes the queue under the same lock: nothing falls in between
                if chat.busy:
                    chat.later.append(text)
                    return True, None
        if chat.busy and files:
            # A steered message carries no files, and the chat would show their whole content: the page queues it.
            return False, _("ALICE is running right now; send the file when the work is done")
        if chat.busy and chat.live and stop_words(text):  # "dur": no model is asked, and nothing waits for a step (#1582)
            chat.ui.publish({"type": "user", "text": text, "mi": None, "images": [], "steer": True, **({"mid": mid} if mid else {})})
            chat.agent.interjection.took_effect("stop")
            floor.stop_all(floor.BAR)
            self.stop(chat.sid)
            return True, None
        if chat.live and not background and not images and live_bar.guide_word(chat, text):
            return True, None
        if chat.live and not chat.busy and not background and not images and stop_words(text):
            live_bar.guide_control(chat, "stop")
            # Nothing runs here: it is for ALICE's voice or for work begun elsewhere (#1640)
            floor.stop_all(floor.BAR)
            chat.ui.publish({"type": "live_said", "text": _("Stopped")})
            return True, None
        if chat.busy and text.startswith(sess.OWN_STEP) and not self._turn_ends(chat):
            return False, _("ALICE is running right now")  # nothing the user wrote: it is not to steer the job as their words
        if chat.busy:
            # If ALICE is waiting for an answer on a question card, the sent message is the answer to that question.
            # Previously message went to inbox; since agent waited in question tool, inbox unread, message was "lost".
            choice = next((p for p in list(chat.ui.pending.values())
                           if p.get("type") == "ask_choice" and not p.get("later")), None)
            if choice and not text.startswith("/") and chat.ui.answer_choice(choice["id"], text):
                chat.ui.publish({"type": "user", "text": text, "mi": None, "images": [], "steer": True, **({"mid": mid} if mid else {})})
                return True, None
            rid = mid or "m" + secrets.token_hex(6)
            if not text.startswith("/") and chat.agent.steer(text, images, note=note, mid=rid):
                # Delivered to the running turn: ALICE sees this on the next step without stopping work. Previously
                # the message waited in the UI queue, never reaching ALICE until work finished. Until the turn takes
                # it in, it is only queued, and its label says so (#1397).
                chat.ui.publish({"type": "user", "text": text, "mi": None, "images": (images or [])[:6],
                                 "steer": True, "rid": rid, "receipt": "queued"})
                # The user also gets an answer now, not when the work ends: a question is answered, an instruction
                # acknowledged, like a coordinator who keeps talking while the job runs (quick reply).
                if self.cfg.agent.get("quick_replies", True):
                    threading.Thread(target=self._quick_reply, args=(chat, text), daemon=True,
                                     name="alice-quick-reply").start()
                return True, None
            if background or not self._turn_ends(chat):
                return False, _("ALICE is running right now")
        prompt = said = text
        if chat.live and not text.startswith("/"):
            # ALICE Live (#1562): a request that starts with a custom command's phrase runs that command
            from alice.commands import match_phrase

            hit = match_phrase(text)
            if hit is not None:
                prompt = hit[0].expand(hit[1])
        if text.startswith("/"):
            from alice.commands import builtin_prompt, expand_custom

            prompt = expand_custom(text, chat.ctx.cwd)  # user's command first (built-ins are already excluded)
            if prompt is None:
                prompt = builtin_prompt(text)
                if prompt is None:
                    self._drop_if_idle(chat)
                    return False, _("unknown command: {command}", command=text.split()[0])
        if files:
            from alice.app.attachments import display_with_files, words_with_files

            # The files themselves are read in the turn's own thread (_start_turn), apart from the user's words: an
            # "@path", a command or a budget written inside a file is not something the user wrote.
            prompt, text = words_with_files(prompt, files), display_with_files(text, files)
        if (files or images) and chat.live and not background and self._live_voice is not None:
            self._live_voice.took_files()
        if chat.live and self.hey_alice is not None:
            self.hey_alice.step_aside()  # a voice conversation in this chat ends; what it did is in the chat by now
        if chat.live and not background:
            clock = chat.ctx.state[request.STATE_KEY] = request.RequestClock(timing)
        # Said to the one live model, which was shown the files: it begins, and the chat model goes on if it hands over (#1726)
        shown = bool(files and first and self.live_voice.knows(first, said))
        if chat.live and not background and (shown or prompt == text and not images and not files):
            # The first step is already known: the turn starts with it, not with a model call
            self.live_voice.begin(chat, said, first)
            if chat.agent.pilot is not None:
                clock.via = "one-model"
                clock.note("model", getattr(chat.agent.pilot, "model", ""))
            if chat.agent.first is not None:  # who chose the first step: the voice model, or the words alone
                clock.note("first", "voice" if first else "rules")
            elif chat.agent.pilot is None:
                self._read_beside(chat, text)
        elif chat.live and not background and not files and len(prompt) <= self.live_voice.READS:
            # something attached, or a command of the user's own: the live model answers this as well
            self.live_voice.begin(chat, "", "")
            if chat.agent.pilot is not None:
                clock.via = "one-model"
        elif not (chat.live or background or files or images or client) and prompt == text:
            from alice.app.live_voice import plain_first

            chat.agent.first = plain_first(chat, said)
        if chat.live and not background and current_mode(chat.ctx) == "guide":
            note = f"{note}\n{live_bar.GUIDE_NOTE}" if note else live_bar.GUIDE_NOTE
        chat.ctx.state["msg_client"] = "" if background else client
        self._start_turn(chat, text, prompt, images or [], background=background, note=note, files=files, mid=mid)
        return True, None

    @staticmethod
    def _turn_ends(chat: Chat, wait: float = 1.0) -> bool:
        """The chat's turn is just ending, or was stopped: wait a moment for it, and the message starts the next one. It
        was refused in those milliseconds, and what had been said to the Live bar was gone."""
        end = time.monotonic() + wait
        while chat.busy and time.monotonic() < end:
            if chat.agent.busy and not chat.agent.cancel.is_set():
                return False
            time.sleep(0.01)
        return not chat.busy

    def send_once(self, mid: str, text: str, images: list[str] | None = None, sid: str = "",
                  files: list[dict[str, Any]] | None = None, client: str = "",
                  pasted: list[str] | None = None) -> tuple[int, dict[str, Any]]:
        """send() for a message carrying a client_message_id (the phone, #1273): the phone's outbox sends a message
        again with the same id when the answer got lost (a relay timeout, the app killed mid-send), so a second send of
        the same id and message is answered as done (duplicate) instead of running the turn twice; the same id with
        another message is refused (409, code id_reused), as the cloud backend does (alice/account/cloud_chat.py).
        Only an accepted send is remembered: one refused (busy, a limit) can be tried again with the same id."""
        digest = hashlib.sha256(json.dumps([sid, text, images or [], files or []], ensure_ascii=False,
                                           sort_keys=True).encode("utf-8", "replace")).hexdigest()
        # Held across send(): a retry that arrives while the first send is still being taken waits for its outcome.
        with self._sent_ids_lock:
            old = self._sent_ids.get(mid)
            if old is not None:
                if old != digest:
                    return 409, {"ok": False, "error": _("this message id was already used for another message"),
                                 "code": "id_reused"}
                return 200, {"ok": True, "error": None, "client_message_id": mid, "duplicate": True}
            kw: dict[str, Any] = {"files": files} if files else {}
            if client:
                kw["client"] = client
            if pasted:
                kw["pasted"] = pasted
            ok, err = self.send(text, images, sid, mid=mid, **kw)
            if not ok:
                return 409, {"ok": False, "error": err, **({"code": "moved"} if moves.marks(sid)["moved_to"] else {})}
            self._sent_ids[mid] = digest
            while len(self._sent_ids) > self.SENT_IDS_MAX:
                self._sent_ids.popitem(last=False)
            return 200, {"ok": True, "error": None, "client_message_id": mid, "duplicate": False}

    def _drop_if_idle(self, chat: Chat) -> None:
        """Close background chat opened by chat_for if it stalled without starting a turn (unknown command, /btw).
        Background chats only closed on turn finish: if turn never started, thread and agent stayed forever."""
        with self._chats_lock:
            if (chat is self.chat or chat is self.live or chat.busy or chat.holds or self.background.get(chat.sid) is not chat
                    or shell.pending(chat.ctx) or chat.working):
                return
            self.background.pop(chat.sid, None)
        chat.close()

    def _suggest(self, chat: Any) -> list[str]:
        """User's likely next message after turn ends (up to 2 short suggestions). Displayed as buttons in UI; clicking
        populates the input box for the user to edit and send. No suggestions if not confident."""
        msgs = [m for m in chat.agent.messages[1:] if m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str) and m["content"].strip()
                and not (m.get("role") == "user" and sess.hidden_kind(m))]  # a task's report isn't the user (#1219)
        if len(msgs) < 2 or msgs[-1].get("role") != "assistant":
            return []
        lines = [f"{'User' if m['role'] == 'user' else 'ALICE'}: {' '.join(m['content'].split())[:600]}"
                 for m in msgs[-8:]]
        prompt = ("Guess the user's most likely next message in the conversation below. At most 2 suggestions; each "
                  "in the user's own voice, at most 8 words, in the language of the conversation. If ALICE asked a "
                  "question, likely answers; if the work is done, the sensible next step. If unsure, an empty list. "
                  "JSON only: {\"items\": [\"...\"]}\n\n"
                  + "\n".join(lines))
        try:
            res = chat.agent.router.chat("fast", [{"role": "user", "content": prompt}], max_tokens=120,
                                         response_format={"type": "json_object"})
            raw = res.text or ""
            data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1] or "{}")
            items = [" ".join(str(x).split())[:80] for x in data.get("items") or [] if str(x).strip()][:2]
        except Exception:  # noqa: BLE001 - no suggestions means no buttons
            items = []
        if items and not chat.busy:
            chat.ui.publish({"type": "suggest", "items": items})
        return items

    def recap(self, sid: str = "") -> dict[str, Any]:
        """"While you were away" and /recap: 1-3 sentence summary of where a chat left off (sid: the phone's chat;
        none: the one in front). Only inspects last ~30 messages; not written to chat. Generated once for the same
        conversation state."""
        chat = self.find_chat(sid) if sid and sid != self.chat.sid else self.chat
        if chat is not None:
            sid, messages = chat.sid, chat.agent.messages
        else:  # a chat only on disk
            loaded = sess.load(sid) if self._SID_RX.fullmatch(sid) else None
            if not loaded:
                return {"text": ""}
            messages = [{"role": "system", "content": ""}, *loaded[1]]
        if not sess.recap_prompt(messages):
            return {"text": ""}
        key = (sid, len(messages))
        cached = getattr(self, "_recap_cache", None)
        if cached and cached[0] == key:
            return {"text": cached[1]}
        text = sess.recap_text(self.chat.agent.router, messages)
        self._recap_cache = (key, text)
        return {"text": text}

    _feed_busy = False

    def feed_tick(self, sid: str = "") -> list[str]:
        """ALICE's own chat, the day's cards (the morning brief and "Tool of the day"): the app asks when it shows the main
        chat; whatever is due today is made in the background and arrives as a "card" event. Not while the chat in
        front is working: the card would land in the middle of a turn."""
        from alice import work

        due, main = work.due_cards(), work.main_sid()
        if not due or AppState._feed_busy or (sid or self.chat.sid) != main:
            return []  # the day cards belong to Everything, not a session, channel or task
        chat = self.find_chat(main)
        if chat is not None and (chat.busy or chat.working):
            return []
        AppState._feed_busy = True
        after = len(chat.agent.messages) if chat is not None else len((sess.load(main) or ("", []))[1]) + 1

        def run() -> None:
            try:
                for kind in due:
                    data = self._brief_card() if kind == "brief" else self._tool_card()
                    card = work.add_card(main, len(chat.agent.messages) if chat is not None else after, kind, data)
                    self.bus.publish({"type": "card", "card": card, "sid": main})
            except Exception:  # noqa: BLE001 - no card today is better than a broken app
                log_error()
            finally:
                AppState._feed_busy = False

        threading.Thread(target=run, name="alice-day-cards", daemon=True).start()
        return due

    def _tool_card(self) -> dict[str, Any]:
        from alice import work

        rows = [self.task_status(t) for t in
                work.list_tasks(sess.load_meta(), set(self.running()), sess.sessions_dir())]
        own = work.tool_from_work(rows)
        if own:
            return {**own, "index": work.next_tool()[0], "total": len(work.day_tools()), "past": []}
        i, t = work.next_tool()
        return {"index": i, "total": len(work.day_tools()), "key": t["key"], "icon": t["icon"],
                "line": _(t["line"]), "title": _(t["title"]), "body": _(t["body"]),
                "go": t.get("go", ""), "send": _(t["send"]) if t.get("send") else "",
                "past": [x["icon"] for x in work.day_tools()[:i]]}

    def _brief_facts(self) -> dict[str, Any]:
        """What is waiting today: tasks to review, running ones, suggestions, scheduled jobs, approvals."""
        from alice import work

        from alice import day as today

        tasks = [self.task_status(t) for t in
                 work.list_tasks(sess.load_meta(), set(self.running()), sess.sessions_dir())]
        facts: dict[str, Any] = {
            "ready_for_review": [t["title"] for t in tasks if t["state"] == "ready"][:4],
            "running": [t["title"] for t in tasks if t["state"] == "running"][:4],
            "suggested": [g["title"] for g in work.list_suggestions()][:3],
            "priorities": today.for_model(today.priorities(tasks)),
        }
        if self.cfg:
            from alice.extras.brief import calendar_today
            from alice.presence import unread_mail

            events = calendar_today(self.cfg, today.datetime.now())
            if events:
                facts["calendar"] = events
            mail = unread_mail(self.cfg)
            if mail:
                facts["unread_important_mail"] = mail
        try:  # agent teams: running ones, and finished ones from the last week that wait for a look
            week = time.time() - 7 * 86400
            for p in self.projects():
                st, upd = p.get("status"), float(p.get("updated") or 0)
                if st == "running":
                    facts["running"].append(str(p.get("title") or ""))
                elif st == "done" and upd >= week:
                    facts["ready_for_review"].append(str(p.get("title") or ""))
        except Exception:  # noqa: BLE001 - the brief goes on without the teams
            pass
        try:
            view = self.tasks.view()
            facts["scheduled"] = [f"{t.get('name')} ({t.get('when')})" for t in view.get("tasks") or []
                                  if t.get("enabled", True)][:4]
            facts["approvals_waiting"] = len(view.get("approvals") or [])
        except Exception:  # noqa: BLE001 - the brief goes on without the scheduled jobs
            pass
        try:  # last night's memory care: what was tidied, and the questions only the user can answer
            from alice import kasa_care

            care = kasa_care.for_brief()
            if care:
                facts["memory_care"] = care
        except Exception:  # noqa: BLE001 - the brief goes on without it
            pass
        bcfg = (self.cfg.data.get("brief") or {}) if self.cfg else {}
        day = (bcfg.get("days") or {}).get(["pazartesi", "salı", "çarşamba", "perşembe", "cuma", "cumartesi",
                                            "pazar"][time.localtime().tm_wday])
        if day:
            facts["today"] = day
        if bcfg.get("city"):
            from alice.extras.brief import weather

            facts["weather"] = weather(str(bcfg["city"]))
        return facts

    def _brief_card(self) -> dict[str, Any]:
        """The morning brief: a greeting, one or two warm sentences about the day, the things waiting as a short list."""
        from alice import work

        name = _profile_name() or self.user_name()
        facts = self._brief_facts()
        lead, items, foot = "", [], ""
        if any(facts.values()):
            from alice import i18n

            lang = i18n.LANGUAGE_NAMES.get(i18n.language(), i18n.language())
            prompt = (f"Write the user's short morning card in {lang} (the app's language; the card's title and "
                      "buttons are in it too), warm and plain, like a friend who keeps their day. JSON only: {\"lead\": \"one or two "
                      "sentences: the main thing today\", \"items\": [{\"title\": \"short action\", \"body\": \"one or "
                      "two sentences: where it stands, what to do\"}], \"foot\": \"optional one sentence\"}. At most 3 "
                      "items, only from the facts, never invent. priorities come first, in their order: where it stands, what "
                      "is the user's to do, what you already did. Decide, don't report: leave out what changes nothing "
                      "today. If memory_care has questions, one item asks them plainly (the user "
                      "answers in the chat). No greeting (it is shown above).\n\nFacts:\n"
                      + json.dumps(facts, ensure_ascii=False))
            try:
                res = self.agent.router.chat("fast", [{"role": "user", "content": prompt}], max_tokens=500,
                                             response_format={"type": "json_object"})
                raw = res.text or ""
                data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1] or "{}")
                lead = " ".join(str(data.get("lead") or "").split())[:400]
                items = [{"title": " ".join(str(x.get("title") or "").split())[:100],
                          "body": " ".join(str(x.get("body") or "").split())[:400]}
                         for x in data.get("items") or [] if isinstance(x, dict) and x.get("title")][:3]
                foot = " ".join(str(data.get("foot") or "").split())[:300]
            except Exception:  # noqa: BLE001 - the plain card below
                pass
        if not lead:
            ready, running = facts.get("ready_for_review") or [], facts.get("running") or []
            if ready:
                lead = _("{n} tasks are waiting for you to look at.", n=len(ready))
                items = items or [{"title": t, "body": _("Ready for review in Focus.")} for t in ready[:3]]
            elif running:
                lead = _("ALICE is still working on {n} tasks.", n=len(running))
            else:
                lead = _("Nothing is waiting for you today. Write what you want to get done and ALICE starts on it.")
        return {"title": work.greeting(name), "lead": lead, "items": items, "foot": foot}

    def _drop_looking(self, chat: Any) -> None:
        """ALICE answered in words: the 👀 ("looking into it") she put on the user's messages comes off, the way a
        person swaps the placeholder for the answer."""
        from alice.tools.react import LOOKING, event, set_reaction

        msgs = chat.agent.messages
        for i in range(max(0, len(msgs) - 60), len(msgs)):
            if LOOKING in (msgs[i].get("_reactions") or []):
                chat.ui.publish(event(msgs, i, set_reaction(msgs, i, LOOKING, remove=True)))

    def _quick_reply(self, chat: Any, text: str) -> str:
        """Answer a message the user wrote while the chat's turn works, at once and from the whole conversation (no
        tools): the answer shows in the chat as ALICE's reply and joins the history with the message (Agent.note_reply),
        so the working turn doesn't answer it again and the chat remembers it. The work goes on and takes the message
        into account. Nothing is shown if no model answers: the turn still sees the message as before."""
        msgs = side_history(chat.agent.messages)
        msgs.append({"role": "user", "content": QUICK_REPLY_NOTE + text})
        try:
            res = chat.agent.router.chat(chat.agent.role, msgs, max_tokens=600)
            reply = (res.text or "").strip()
        except Exception:  # noqa: BLE001 - the working turn still answers the message
            log_error()
            return ""
        if not reply or chat.abandoned:
            return ""
        chat.agent.note_reply(text, reply)
        chat.ui.publish({"type": "reply", "text": reply})
        return reply

    def _side_question(self, chat: Any, question: str) -> None:
        """/btw: side question while work is ongoing. Answered with current conversation state (no tools);
        not saved to chat or memory, doesn't interrupt turn. Mostly read from cache due to shared prefix."""
        pub = chat.ui.publish
        pub({"type": "btw", "q": question, "a": "", "pending": True})
        try:
            msgs = side_history(chat.agent.messages)
            msgs.append({"role": "user", "content": (
                "[Side question: the user asks this without interrupting the ongoing work. Answer briefly from what you "
                "know, without tools, in the user's language; don't continue the work or change the plan.]\n" + question)})
            res = chat.agent.router.chat(chat.agent.role, msgs, max_tokens=800)
            answer = (res.text or "").strip() or _("(no answer)")
        except Exception as e:  # noqa: BLE001 - failure of side question should not affect ongoing work
            answer = _("could not answer: {error}", error=str(e)[:300])
        pub({"type": "btw", "q": question, "a": answer, "pending": False})
        self._drop_if_idle(chat)

    # What ALICE reads with a task's or subagent's report (#1390): while other work she started still runs, her turn on
    # it is not shown, so she doesn't answer the user once per report; the last one gets one summary of them all.
    QUIET_NOTE = ("\n\n[Other background work you started is still running: {left}. Your reply to this report is not "
                  "shown to the user: take in what it means and act on it if needed, without addressing the user. "
                  "When the last one reports, you give the user one summary of all the results.]")
    LAST_NOTE = ("\n\n[This was the last of the background work you were waiting for; {n} earlier report{s} came in "
                 "while the user saw nothing. Give the user one summary of all the results now, not a reply per task.]")
    # What a task reads with a result that comes in after its turn ended (#1390). Its report goes to the chat that started
    # it once, so it either stands or is written again as a whole.
    WAITED_NOTE = ("\n\n[No helper of this task works any more, and your earlier answer has not been sent to the chat "
                   "that started the task yet. Write the complete report now, everything in one. If your earlier answer "
                   f"still stands as it is, reply only {CHECK_OK} and that one is sent.]")
    LATE_NOTE = ("\n\n[You already gave the chat that started this task your report. Do what this asks of you, if "
                 "anything. If it changes the report, write the complete updated report, everything in one. If it doesn't, "
                 f"reply only {CHECK_OK}: nobody is told then.]")
    NOTHING_NEW = "(nothing changed in the report it gave before)"
    _REPORT_ABOUT = (re.compile(r"\[Session finished\] '[\s\S]*?' \(([^)\s]*)\)"),
                     re.compile(r"\[Subagent (\S+) · "), re.compile(r"\[Workflow (\S+) · "))

    def _work_left(self, chat: Chat, report: str) -> list[str]:
        """Background work this chat started that still runs, other than the one this report is about (#1390):
        background subagents, workflows and tasks (sessions that report to it). Empty for anything but a report."""
        if sess.injected_kind(report) != sess.TASK_RESULT:
            return []
        head = report.lstrip()
        return self._still_works(chat, next((m.group(1) for rx in self._REPORT_ABOUT if (m := rx.match(head))), ""))

    def _still_works(self, chat: Chat, about: str = "") -> list[str]:
        """What this chat started in the background and still gets a report from, other than `about`."""
        from alice import subagents
        from alice.tools import workflow

        left = [f"{s.id} ({s.label})" for s in list(subagents.registry(chat.ctx).values())
                if s.status == "running" and s.background and s.id != about]
        for e in list(workflow.registry(chat.ctx).values()):
            snap = e.snapshot() or {}
            if e.status == "running" and str(snap.get("id") or "") != about:
                left.append(f"{snap.get('id')} ({snap.get('name')})")
        with self._chats_lock:
            chats = self._open_chats()
        # a task that may have nothing to add (late) isn't waited for: no last report might come
        left += [f"'{c.ctx.state.get('report_title') or c.sid}'" for c in chats
                 if c is not chat and c.sid != about and c.ctx.state.get("report_to") == chat.sid
                 and ((c.busy and not c.late) or c.held is not None) and not c.abandoned]
        return left

    @staticmethod
    def _helpers(chat: Chat) -> list[str]:
        """The helpers whose results this chat still gets: subagents and workflows that work, that are handing in their
        result, or whose result waits for the turn to end."""
        from alice import subagents
        from alice.tools import workflow

        out = [f"{s.id} ({s.label})" for s in list(subagents.registry(chat.ctx).values())
               if s.background and (s.status == "running" or s.telling)]
        for e in list(workflow.registry(chat.ctx).values()):
            if e.status == "running" or e.telling:
                snap = e.snapshot() or {}
                out.append(f"{snap.get('id')} ({snap.get('name')})")
        with chat.later_lock:
            waiting = chat.delivering or any(sess.injected_kind(t) == sess.TASK_RESULT for t in chat.later)
        return out or (["a result that just came in"] if waiting else [])

    def _helper_gone(self, chat: Chat) -> None:
        """A helper ended without starting a turn (stopped, its result could not be delivered): if the task's report
        waited only for it, it goes out now. Then the chat closes if nothing keeps it open."""
        if self._update_stop.is_set():
            return  # ALICE is closing: the next start tells it (tell_lost_helpers)
        if chat.held is not None and not chat.busy and not chat.abandoned and not self._helpers(chat):
            with self._report_lock:
                held, chat.held, chat.trouble = chat.held, None, ""
            if held is not None:
                from alice import subagents

                gone = [f"{s.id} ({s.label})" for s in list(subagents.registry(chat.ctx).values())
                        if s.background and s.status == "stopped"]
                chat.outcome = chat.told = "done"
                self._note_outcome(chat)
                self._tell_parent(chat, held, f" (stopped before they reported: {', '.join(gone)})" if gone else "")
                self._notify_done(chat)
        self._sum_up(chat)
        self._drop_if_idle(chat)

    # What ALICE reads when the last piece of work she waited for was stopped (LAST_NOTE goes with it)
    STOPPED_REPORT = "[Subagent work stopped]\nThe background work you were still waiting for was stopped before it reported."

    def _sum_up(self, chat: Chat | None) -> None:
        """Reports the user saw nothing of (#1390) wait for the last one to be summed up with. When that one is stopped, no
        report comes any more: ALICE is told, and sums them up now (#1710)."""
        if (chat is None or chat.abandoned or chat.busy or chat.summing or self._update_stop.is_set()
                or not chat.ctx.state.get("quiet_reports") or self._reports_coming.get(chat.sid) or self._helpers(chat) or self._still_works(chat)):
            return
        with chat.later_lock:
            if chat.summing:
                return
            chat.summing = True  # until that turn begins
        threading.Thread(target=self.deliver, args=(chat.sid, self.STOPPED_REPORT), daemon=True, name="alice-sum-up").start()

    def _parent_waits_no_more(self, chat: Chat) -> None:
        """This task was stopped: no report of it comes. It may be the last one the chat that started it waited for."""
        parent = chat.ctx.state.get("report_to")
        if parent and parent != chat.sid:
            self._sum_up(self.find_chat(str(parent)))

    def _stop_helpers(self, chat: Chat) -> None:
        """Stop on a task that only waits for its helpers: they stop, and nobody waits for its report any more."""
        from alice import subagents
        from alice.tools import workflow

        with self._report_lock:
            chat.held, chat.told, chat.trouble = None, "", ""
        chat.turn_since, chat.turn_background = None, False
        chat.outcome = "stopped"
        self._note_outcome(chat)
        for s in list(subagents.registry(chat.ctx).values()):
            subagents.stop(s)
        for e in list(workflow.registry(chat.ctx).values()):
            workflow.stop(e)
        self._parent_waits_no_more(chat)

    def tell_lost_helpers(self) -> None:
        """At the start: tasks whose report waited for helpers that ended with the last run of ALICE. No result comes for
        them any more, so the parent gets the answer kept back, with why it isn't complete."""
        for sid, m in sess.load_meta().items():
            t = m.get("task") if isinstance(m, dict) else None
            if not isinstance(t, dict) or "held" not in t or self.find_chat(sid) is not None:
                continue
            held, parent = str(t.get("held") or ""), str(t.get("parent") or "")
            try:
                sess.change_task(sid, lambda now: {**{k: v for k, v in now.items() if k != "held"}, "outcome": "unfinished"})
            except OSError:
                continue  # it would be told at every start
            if parent and all((sess.sessions_dir() / f"{x}.json").exists() for x in (sid, parent)):  # not deleted
                text = (f"[Session finished] '{m.get('title') or sid}' ({sid}) {OUTCOME_TEXT['waiting']}:\n"
                        + (guard.wrap("task", held[:3000]) if held else "(no answer)"))  # what it read isn't known any more
                threading.Thread(target=self.deliver, args=(parent, text), daemon=True, name="alice-report").start()

    REPORT_WAIT = 6 * 3600.0  # s a report waits for room in the background chats

    def deliver(self, sid: str, text: str, tries: int = 30, still: Callable[[], bool] | None = None) -> str:
        """Message to chat from background (watch event, detached session result): steered into work if chat is running,
        starts a new turn if idle. Retries a few times if turn finishes at that exact moment. Empty: delivered.
        still: asked before each try; once it says no, the answer is "dropped" (a wake that was paused meanwhile)."""
        if still is not None:  # the wake keeps it until it is delivered (alice/core/wakes.py): not in the chat's next message too
            return self._deliver(sid, text, tries, still)
        mine = (sid, text)
        self._on_the_way.append(mine)
        try:
            return self._deliver(sid, text, tries)
        finally:
            self._on_the_way.remove(mine)

    def _deliver(self, sid: str, text: str, tries: int, still: Callable[[], bool] | None = None) -> str:
        from alice.core.wakes import DROPPED

        err = ""
        full = _("the limit of {n} background chats is reached; try again when one finishes", n=self.MAX_BACKGROUND)
        moving = _("This chat is moving right now.")  # it stays here when the move fails; when it went, the next try says so
        closed = str(sess.ChatClosed())
        waited = 0.0
        attempt = 0
        while True:
            if still is not None and not still():
                return DROPPED
            ok, err = self.send(text, sid=sid, background=True)
            if ok:
                return ""
            # No room for the chat right now, or it is on its way: wait for it, the result would be lost otherwise.
            if err in (full, moving, closed):
                if waited >= self.REPORT_WAIT:
                    break
                pause = 1.0 if waited < 600 else 10.0
                waited += pause
                time.sleep(pause)
                continue
            attempt += 1
            if attempt > tries or not any(w in (err or "") for w in ("çalışıyor", "running")):
                break
            time.sleep(1.0)
        return err or _("could not deliver")

    def _gone(self, sid: str) -> bool:
        """Was this chat deleted before ALICE was started again? Nothing of it is open or on disk."""
        return sid not in (self.chat.sid, sess.LIVE_SID) and self.find_chat(sid) is None \
            and not (sess.sessions_dir() / f"{sid}.json").exists()

    def _report_to_parent(self, chat: Chat) -> bool:
        """If detached session finished its turn, report result to parent chat (do not report if user stopped). True if
        the parent was told.

        One answer is reported once (#1400): only an answer the turns that just ended wrote counts, and it is marked
        when reported (kept in the saved chat). Before, a later turn that wrote nothing of its own (ALICE's follow-up
        on a command's report or a watch event, the task reopened from disk) reported the last answer in the history
        again, and the parent stored the same report three times.

        A piece of work is reported once too (#1390): while helpers of the task still work, its answer is kept back and
        the end of the last one's turn reports. Every result a helper brought used to end in a report of its own. An
        error, a limit or a question goes through at once. What comes in after the report is told only if the task has
        something new to say (LATE_NOTE)."""
        # Kept over turns: an answer held back, or a later one, can still rest on what an earlier turn read.
        if source := guard.tainted(chat.ctx):
            chat.ctx.state["report_outside"] = source
        since, chat.report_from = chat.report_from, None
        late, chat.late = chat.late, False
        parent = chat.ctx.state.get("report_to")
        if not parent or parent == chat.sid or chat.agent.cancel.is_set() or chat.abandoned:
            if not self._update_stop.is_set():  # closing isn't the user's Stop: the next start tells what was kept back
                chat.held, chat.trouble = None, ""
                self._note_outcome(chat)
            return False  # never to itself: its own report would start a turn whose end reports again
        msgs = chat.agent.messages
        low = since if since is not None and since <= len(msgs) else 0  # a summary shortened the history: look at all
        answer = next((m for m in reversed(msgs[low:]) if m.get("role") == "assistant"
                       and isinstance(m.get("content"), str) and m["content"].strip()), None)
        steered = any(m.get("_steer") for m in msgs[low:])  # a message joined the turn: it gets its report
        late = late and not steered
        outcome = chat.outcome or "done"
        new = "" if answer is None or says_nothing(answer["content"]) else str(answer["content"])
        stands = late and outcome == chat.told and (chat.quiet or not new)  # the question told before is still open
        trouble = "" if stands or outcome in ("done", "unfinished") else outcome
        waits = self._helpers(chat)
        with self._report_lock:  # the end-of-turn callback running twice for one answer delivers it once
            if answer is not None and answer.get("_reported"):
                return False
            if waits:
                # An answer to a result is ALICE's working note while others work: the kept answer stays the last full one.
                if not late or trouble or (new and not chat.quiet):
                    if chat.held is None or not chat.woken:
                        chat.held = "\n\n".join(t for t in (chat.held, new) if t)
                tell = bool(trouble) and trouble != chat.trouble
                chat.trouble = trouble or chat.trouble
                final = new
            else:
                if not new and not trouble and chat.held is None and (late or (chat.turn_background and not steered)):
                    return False  # ALICE's own follow-up wrote nothing new: the parent already has the task's answer
                kept, chat.held, chat.trouble = chat.held, None, ""
                # An error or question doesn't replace the answer kept back, nor does a quiet turn's working note (it is the
                # last one only when the helper it waited for was stopped).
                final = "\n\n".join(t for t in (new, kept) if t) if trouble or chat.quiet else new or kept or ""
                if not final and answer is not None:
                    final = self.NOTHING_NEW
                chat.told = outcome if outcome in TOLD else ""
                tell = True
            if answer is not None:
                answer["_reported"] = True
        if waits and chat.held is not None and not trouble:
            chat.outcome = "waiting"
        self._note_outcome(chat)
        if answer is not None:
            try:
                chat.save()  # the mark outlives the chat: reopened from disk, it doesn't report the answer again
            except OSError:
                pass  # best effort, like the save at the end of the turn
        if not tell:
            return False
        # Every end is reported (done, step limit, budget, refused actions, provider or unexpected error), with how it
        # ended: a task that stopped half done used to look the same as a finished one, or not report at all.
        how = "" if outcome == "done" else f" {OUTCOME_TEXT.get(outcome, outcome)}"
        if chat.last_error:
            how += f" ({chat.last_error[:300]})"
        if waits:
            how += " (its helpers still work; one report follows when they are done)"
        else:
            hooks.tell(chat.ctx, "TaskEnd", lambda: {
                "kind": "task", "name": str(chat.ctx.state.get("report_title") or chat.sid), "ok": outcome == "done",
                "result": hooks.part(final or chat.last_final or "", 3000)})
        self._tell_parent(chat, final or chat.last_final, how)
        return True

    def _tell_parent(self, chat: Chat, final: str, how: str = "") -> None:
        title = chat.ctx.state.get("report_title") or chat.sid
        text = f"[Session finished] '{title}' ({chat.sid}){how}:\n"
        text += guard.result(str(chat.ctx.state.get("report_outside") or ""), (final or "(no answer)")[:3000])
        parent = str(chat.ctx.state.get("report_to"))
        # Not the end: a word on the way while its helpers work, a short limit it goes on after, a question to the user
        if not self._helpers(chat) and chat.outcome not in ("limit", "needs_user"):
            happened.tell(happened.Happening("task", str(title), (final or "")[-3000:], parent, chat.sid, (chat.outcome or "done") == "done"))
        with self._report_lock:
            self._reports_coming[parent] = self._reports_coming.get(parent, 0) + 1

        def run() -> None:
            try:
                self.deliver(parent, text)
            finally:
                with self._report_lock:
                    self._reports_coming[parent] -= 1

        threading.Thread(target=run, daemon=True, name="alice-report").start()

    def _plan_resume(self, chat: Chat, reset: float) -> None:
        """Plan the automatic "continue" after a short usage limit and show it in the chat as a card with Continue
        now / Cancel (alice/limitwait.py)."""
        from alice import work

        at = self.resumer.plan(chat.sid, reset)
        if chat.agent.cancel.is_set():  # Stop pressed while this turn was ending: no automatic resume after it
            self.resumer.cancel(chat.sid)
            return
        data = {"at": int(at), "reset": int(reset)}
        try:
            # One card per stop: the turns that hit the limit again while it waits (a task's report arriving, a retry)
            # move the open card's time instead of adding a copy; the chat showed five of them within a second (#1225).
            open_card = next((c for c in reversed(work.feed_for(chat.sid))
                              if c.get("kind") == "resume" and not c.get("answer")), None)
            row = (work.update_card(str(open_card["id"]), data) if open_card is not None else None) \
                or work.add_card(chat.sid, len(chat.agent.messages), "resume", data)
            chat.ui.publish({"type": "card", "card": row})
        except OSError:
            pass  # the plan still runs; only the card is missing

    def resume_answer(self, sid: str, action: str) -> bool:
        """The resume card's buttons: "now" continues at once, "cancel" drops the plan. The card shows the result
        through _resume_done."""
        if action == "now":
            return self.resumer.now(sid)
        if action == "cancel":
            return self.resumer.cancel(sid)
        return False

    def _resume_done(self, sid: str, how: str) -> None:
        """A planned resume ended (continued / cancelled): its card in the chat says so instead of offering buttons."""
        from alice import work

        if how == "cancelled":  # nothing continues it now: stopped, not "continues by itself" forever (#1272)
            self._end_limit_wait(sid)
        label = {"continued": _("Continued"), "taken_over": _("Continued with your message")}.get(how, _("Cancelled"))
        try:
            open_cards = [c for c in work.feed_for(sid) if c.get("kind") == "resume" and not c.get("answer")]
            for c in open_cards:
                row = work.answer_card(str(c["id"]), label)
                if row is not None:
                    self.bus.publish({"type": "card", "card": row, "sid": sid})
        except OSError:
            pass  # only the card's look; the plan itself is done

    def _note_outcome(self, chat: Chat) -> None:
        """A task chat keeps how its last turn ended in its meta, for the session tool after the chat was closed, and the
        answer kept back for its helpers, for tell_lost_helpers."""
        if chat.held is not None and self._update_stop.is_set():
            return  # closing stopped the turn, not the user: the meta keeps saying what it waited for
        try:
            def kept(t: dict[str, Any]) -> dict[str, Any]:
                new = {**t, "outcome": chat.outcome or t.get("outcome") or ""}
                new.pop("held", None)
                if chat.held is not None:
                    new["held"] = chat.held[:3000]
                return t if new == {"outcome": "", **t} else new

            sess.change_task(chat.sid, kept)
        except OSError:
            pass  # best effort: the live chat still knows its outcome until it is closed

    def _tell_cards(self, chat: Chat) -> None:
        """Before the user's message goes in, the day cards shown since the last turn join the model's history as
        ALICE's own turns (card_notes, #984)."""
        from alice import work

        try:
            notes = card_notes(chat.agent.messages, work.feed_for(chat.sid))
        except (OSError, ValueError, TypeError):
            return  # a broken feed only costs the model the cards' context
        chat.agent.messages.extend(notes)

    @staticmethod
    def _task_moves(chat: Chat) -> None:
        """A message reached the task: what it said it waited for, or that it was finished, is not true any more."""
        from alice import work

        try:
            work.update_task(chat.sid, waiting_on="", done_note="")
        except OSError:
            pass  # only the row in Focus

    def _start_turn(self, chat: Chat, text: str, prompt: str, images: list[str], background: bool = False,
                    note: str = "", files: list[dict[str, Any]] | None = None, mid: str = "") -> None:
        agent, pub = chat.agent, chat.ui.publish
        # Background work's text is a task's result or a system note, never the user's message (#1219)
        kind = (sess.injected_kind(text) or sess.SYSTEM_NOTE) if background else sess.SYSTEM_NOTE if text.startswith(sess.OWN_STEP) else ""
        lead = note  # run() has its own "note" (the model's switch)
        left = self._work_left(chat, text) if kind == sess.TASK_RESULT else []
        quiet, noted = bool(left), prompt
        if quiet:
            prompt += self.QUIET_NOTE.format(left=", ".join(left))
            chat.ctx.state["quiet_reports"] = int(chat.ctx.state.get("quiet_reports") or 0) + 1
        elif kind == sess.TASK_RESULT and chat.ctx.state.get("quiet_reports"):
            n = int(chat.ctx.state.pop("quiet_reports"))
            prompt += self.LAST_NOTE.format(n=n, s="" if n == 1 else "s")
        chat.woken, chat.quiet, chat.summing = background, quiet, False
        task = bool(chat.ctx.state.get("report_to"))
        chat.late = task and background and bool(chat.told) and chat.held is None
        maybe_silent = False  # the turn may end with "nothing changed", which nobody should see
        if not background and task:
            self._task_moves(chat)
        if not background:
            chat.told = chat.trouble = ""  # a message: its answer is a report of its own
        elif not quiet and chat.late:
            prompt, maybe_silent = noted + self.LATE_NOTE, True
        elif not quiet and task and chat.held is not None and kind == sess.TASK_RESULT:
            prompt, maybe_silent = noted + self.WAITED_NOTE, True
        chat.turn_no += 1
        chat.queued = True
        agent.expect_turn()
        if getattr(chat, "report_from", None) is None:
            chat.report_from = len(chat.agent.messages)
        if getattr(chat, "turn_since", None) is None:  # a turn that takes the messages left in the inbox keeps the first start
            chat.turn_since, chat.turn_background = time.monotonic(), background

        def run() -> None:
            start: int | None = None
            try:
                chat.apply_channel()  # it may have become the main chat, a task or a scene since the last turn
                self._tell_cards(chat)
                if quiet or maybe_silent:
                    pass  # neither the report nor anything of this turn reaches the chat (#1390); or not yet
                elif kind:  # only ALICE's reply shows; the page may hang the task's label on it (lumiere.js addReport)
                    pub({"type": "report", "kind": kind, "text": text})
                else:
                    pub({"type": "user", "text": text, "mi": len(agent.messages), "images": images[:6], **({"mid": mid} if mid else {})})
                chat.ctx.state["msg_kind"] = kind
                if lead:
                    chat.ctx.state["msg_note"] = lead
                if FOCUS_NOTE in lead:
                    chat.ctx.state["msg_from"] = "chat"
                pub({"type": "busy", "value": True})
                start = len(agent.messages)
                given = list(images)
                saved = chat_pictures.keep(chat.sid, images)  # so the chat can show them again after a restart
                chat.ctx.state["msg_picture_files"] = saved
                if files:
                    from alice.app import attachments

                    # half of what this chat's model can hold, at about three characters a token
                    room = min(attachments.MAX_TOTAL, max(20_000, int(agent.compact_at * 1.5)))
                    chat.ctx.state["msg_attached"], pictures = attachments.render(
                        files, room, attachments.MAX_IMAGES - len(given))
                    given += pictures
                    chat.ctx.state["msg_picture_files"] = saved + [  # attached picture files are kept already
                        f["path"] for f in files if str(f.get("path", "")).lower().endswith(chat_pictures.SUFFIXES)]
                chat.outcome, chat.last_final, chat.last_error = "", "", ""
                # The chat's own model unavailable (key removed, server down): the default answers this turn, said in
                # one line, and the chat keeps its choice (#1213).
                note = chat.router.begin_turn() if isinstance(chat.router, ChatRouter) else ""
                if note:
                    chat.ui.info(note, "warn")
                shown = agent.ui
                if quiet:  # its text and tool steps stay out of the chat; permission questions still reach the user
                    agent.ui = _HiddenUI(shown)
                elif maybe_silent:
                    agent.ui = _HeldTextUI(shown)
                turn_started = time.time()
                try:
                    chat.last_final = agent.run_turn(prompt, images=given or None) or ""
                finally:
                    agent.ui = shown
                if chat.live and not quiet and not agent.cancel.is_set():
                    from alice.hud.companion import ALICE, tint_of

                    ALICE.answered(self.cfg, chat.last_final, tint_of(chat.ctx))
                # A progress reply or a pause for confirmation never ends the task as done (#1349, #1382); a Stop
                # that came while the turn ran into a usage limit wins over "limit" (#1284).
                chat.outcome = turn_outcome(halt_reason=agent.halt_reason, cancelled=agent.cancel.is_set(),
                                            detached=bool(chat.ctx.state.get("report_to")),
                                            todos=chat.ctx.state.get("todos"), final=chat.last_final,
                                            state=chat.ctx.state, since=turn_started)
                silent = task and says_nothing(chat.last_final)
                if silent:
                    chat.last_final = ""
                if chat.late and (silent or quiet) and chat.outcome in ("done", "unfinished"):
                    chat.outcome = chat.told  # nothing new ended: it still stands as it was told
                if maybe_silent and not silent:
                    pub({"type": "report", "kind": kind, "text": text})
                    if chat.last_final:
                        shown.stream_start()
                        shown.stream_delta(chat.last_final)
                        shown.stream_end(chat.last_final, "")
                if prompt != text:  # for custom commands, display what the user actually typed (not injected text)
                    for m in agent.messages[start:]:
                        if m.get("role") == "user" and not m.get("_image") and not m.get("_steer"):
                            m["_display"] = text
                            break
            except Exception as e:  # noqa: BLE001 - errors within thread should not crash the app
                chat.ui.publish({"type": "info", "text": _("unexpected error: {error}", error=e), "level": "err"})
                chat.outcome, chat.last_error = "error", f"{type(e).__name__}: {e}"
                log_error()
            finally:
                if quiet and start is not None:
                    asked = False  # a message joined the quiet turn and no quick reply answered it: this answer does
                    for m in agent.messages[start:]:
                        if m.get("_steer"):
                            asked = not m.get("_reply")
                        else:
                            m["_quiet"] = True  # and it stays out when the chat is opened again (display_history)
                    if asked and chat.last_final:
                        pub({"type": "reply", "text": chat.last_final})
                        for m in reversed(agent.messages[start:]):
                            if m.get("role") == "assistant" and m.get("content"):
                                m.pop("_quiet", None)
                                break
                elif maybe_silent and start is not None and not chat.last_final:
                    for m in agent.messages[start:]:
                        if m.get("_kind") or (m.get("role") == "assistant" and says_nothing(m.get("content"))):
                            m["_quiet"] = True
                if isinstance(chat.router, ChatRouter):
                    chat.router.end_turn()
                try:  # a model asked for while this turn ran takes over now, between turns (#1398)
                    self.apply_pending_model(chat)
                except Exception:  # noqa: BLE001 - the change waits for the next turn's end rather than lose the turn
                    log_error()
                self._end_clock(chat)
                if (chat.last_final or "").strip():
                    self._drop_looking(chat)
                try:
                    chat.save()
                except OSError:
                    pass  # saving is best effort when the turn ends
                self._note_outcome(chat)
                if chat.outcome == "limit" and agent.limit_reset and not chat.abandoned:
                    self._plan_resume(chat, agent.limit_reset)
                # If turn ended before taking an incoming message (error, step limit), do not lose message: start
                # a new turn in the same chat. Must decide before chat closes: when background chat closed in _finished,
                # jobs queued to it never ran. Pending messages are discarded if user clicked Stop.
                left = agent.take_inbox()
                if left and not agent.cancel.is_set() and not chat.abandoned:
                    joined = "\n\n".join(t for t, _ts in left)
                    agent.next_turn_ids = list(agent.taken_ids)  # delivered when the new turn takes them (#1397)
                    if agent.taken_own is not None:  # some of it came from the chat that started this task
                        chat.ctx.state["msg_from"] = "mixed" if agent.taken_own else "chat"
                        chat.ctx.state["msg_own"] = agent.taken_own
                    self._start_turn(chat, joined, joined, [img for _ts, imgs in left for img in imgs][:6])
                else:
                    for rid in agent.taken_ids:  # stopped before the turn took them: say so, never "delivered"
                        chat.ui.publish({"type": "receipt", "mid": rid, "state": "dropped"})
                    agent.taken_ids = []
                    told = self._report_to_parent(chat)
                    self._notify_done(chat, told)
                    self._finished(chat)
                    if chat.held is not None:  # its last helper may have been stopped while this turn ended
                        self._helper_gone(chat)
                    self._deliver_later(chat)
                    if chat.outcome == "stopped" or agent.cancel.is_set():
                        self._parent_waits_no_more(chat)
                    self._sum_up(chat)
                    chat.ui.publish({"type": "busy", "value": False})
                    self.bus.publish({"type": "status", **self.status()})
                    if not agent.cancel.is_set() and not quiet and chat.last_final and self.cfg.agent.get("suggestions", True):
                        threading.Thread(target=self._suggest, args=(chat,), daemon=True,
                                         name="alice-suggest").start()

        chat.run(run)

    @staticmethod
    def _read_beside(chat: Chat, text: str) -> None:
        """ALICE Live (#1587): the request is about the screen and a model chooses the first step: the window is read
        while it does."""
        from alice.reflex.target import about_the_screen
        from alice.tools.meta import prepare_screen

        if "reflex" in chat.agent.tools and about_the_screen(text):
            chat.agent.meanwhile = lambda: prepare_screen(chat.ctx)

    @staticmethod
    def _end_clock(chat: Chat) -> None:
        """ALICE Live (#1584): the request this turn answered is over; where its time went is written down."""
        clock = chat.ctx.state.pop(request.STATE_KEY, None)
        if isinstance(clock, request.RequestClock):
            request.write(clock.finish(chat.outcome or "done"))

    def _deliver_later(self, chat: Chat, reopened: bool = False) -> None:
        """The turn is over: the results and notes that waited for it go in, each as a turn of its own (#1219). Also
        after a Stop: the user stopped this turn, not the task whose result was waiting. Results that came in together are
        read in one turn (#1390, #1710)."""
        with chat.later_lock:
            later, chat.later = chat.later, []
            chat.delivering = bool(later) and (reopened or not chat.abandoned)
        if not chat.delivering:
            return
        results = [t for t in later if sess.injected_kind(t) == sess.TASK_RESULT]
        if len(results) > 1:
            later = ["\n\n".join(results), *(t for t in later if t not in results)]

        def run() -> None:
            try:
                for t in later:
                    self.deliver(chat.sid, t)
            finally:
                chat.delivering = False
                if chat.held is not None:
                    self._helper_gone(chat)

        threading.Thread(target=run, daemon=True, name="alice-later").start()

    def _notify_done(self, chat: Chat, told: bool = True) -> None:
        """The chat's work ended: a notification if you are not looking (alice/app/reply_notify.py, #1018). Not for a
        Stop you pressed, and not for a turn ALICE's own background work started (a PR watch event, a task's report
        coming back): the task itself already notified when it finished. A task notifies when its parent is told
        (`told`), not each time one of its helpers reports to it (#1390)."""
        if chat.held is not None and not told:
            return  # still the same work: its clock goes on
        since, background = getattr(chat, "turn_since", None), getattr(chat, "turn_background", False)
        chat.turn_since, chat.turn_background = None, False
        if since is None or chat.agent.cancel.is_set() or chat.abandoned or chat.outcome == "stopped":
            return
        parent = chat.ctx.state.get("report_to")
        task_title = str(chat.ctx.state.get("report_title") or chat.sid) if parent and parent != chat.sid else ""
        if (background and not task_title) or (task_title and not told):
            return
        args = {"sid": chat.sid, "text": chat.last_final or "", "seconds": time.monotonic() - since,
                "task_title": task_title, "outcome": chat.outcome or "done"}

        def run() -> None:
            try:
                self.reply_notify.finished(**args)
            except Exception:  # noqa: BLE001 - a notification must never break the end of a turn
                log_error()

        threading.Thread(target=run, daemon=True, name="alice-reply-notify").start()

    def log_voice_timing(self, source: str, tail_ms: Any, stt_ms: int, size: int, text: str) -> None:
        """One line per recording in logs/voice-timing.log (#1553): how long the page took from the last word to the
        upload (tail_ms: the silence wait and the encoding) and the speech-to-text call, so a change to either shows.
        Only the lengths, never the words."""
        try:
            tail = max(0, min(int(tail_ms), 600000)) if tail_ms is not None else -1
        except (TypeError, ValueError):
            tail = -1
        try:
            folder = alice_home() / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "voice-timing.log", "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} source={re.sub(r'[^a-z]', '', source)[:12] or 'app'} "
                        f"tail_ms={tail} stt_ms={stt_ms} audio_bytes={size} chars={len(text or '')}\n")
        except OSError:
            pass  # a log that can't be written never costs the user their words

    def transcribe(self, data: bytes, filename: str) -> str:
        """Transcribe UI microphone recording to text (Whisper)."""
        from alice.voice.stt import make_stt, nothing_said

        # In a browser the keys come after the start: a new one counts at once.
        # Another language counts at once too: English was written down as Turkish until ALICE was started again.
        keys = hash((*(sorted(os.environ.items()) if hosts.place() == hosts.WEB else ()), ui_language(),
                     str(self.cfg.data.get("voice", {}).get("language", "auto"))))
        if self._stt is None or self._stt_keys not in (None, keys):
            self._stt, self._stt_keys = make_stt(self.cfg), keys

        text = self._stt.transcribe_file(data, filename)
        return "" if nothing_said(text) else text  # "Altyazı M.K." is what Whisper writes when nobody spoke

    def set_cwd(self, path: Path, chat: Chat | None = None) -> None:
        """Change working directory, update directory in system prompt, and remember for next launch.
        chat: chat whose folder changed (prevents background chat's github tool from modifying foreground folder)."""
        from alice.prompts import build_system_prompt

        chat = chat or self.chat
        chat.ctx.cwd = path
        msgs = chat.agent.messages
        if msgs and msgs[0].get("role") == "system":
            msgs[0]["content"] = build_system_prompt(path, config=self.cfg)
            chat.apply_channel()
        try:
            alice_home().mkdir(parents=True, exist_ok=True)
            (alice_home() / "last_cwd").write_text(str(path), encoding="utf-8")
        except OSError:
            pass  # remembering the folder is a convenience
        from alice.app.folders import remember_dir

        remember_dir(path)
        self.publish_status(chat.sid)

    def github_repos(self, query: str = "") -> list[dict[str, Any]]:
        from alice.tools.github import GitHubAPI, clone_root, github_token

        root = clone_root(self.cfg)
        rows = GitHubAPI(github_token(self.cfg)).user_repos(query)
        for r in rows:
            local = root / r["full_name"]
            r["local"] = str(local) if (local / ".git").exists() else ""
        return rows

    def open_github(self, repo: str, branch: str = "", chat: Chat | None = None) -> str:
        """Clone repository (update if exists) and set as working directory."""
        from alice.tools.github import clone_or_update

        path, note = clone_or_update(self.cfg, repo, branch)
        self.set_cwd(path, chat)
        return note

    def rewind(self, mi: int, chat: Chat | None = None) -> dict[str, Any]:
        chat = chat or self.chat
        msgs = chat.agent.messages
        pasted = list(msgs[mi].get("_pastes") or []) if 0 < mi < len(msgs) else []
        text, restored = chat.agent.rewind(mi)
        try:  # statistics, subagents, and rewind checkpoints as well (saving without extra wiped them)
            chat.save()
        except OSError:
            pass  # saved again on the next turn
        return {"text": text, "restored": restored, "pasted": pasted}


def _profile_name() -> str:
    """The user's name from ALICE's memory (profile.md: "- Name: ...")."""
    try:
        text = (alice_home() / "memory" / "profile.md").read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"^\s*[-*]\s*(?:Name|İsim|Ad)\s*:\s*(.+)$", text, re.M | re.I)  # a list line, not the front matter
    return m.group(1).strip().split()[0][:40] if m else ""


def _user_name() -> str:
    import getpass

    try:
        name = getpass.getuser()
    except Exception:  # noqa: BLE001
        return ""
    return name[:1].upper() + name[1:]


def log_error() -> None:
    try:
        with open(alice_home() / "app.log", "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{traceback.format_exc()}\n")
    except OSError:
        pass  # logging an error must not raise another one


# ----------------------------------------------------------------------- HTTP
def make_handler(state: AppState):
    codes = once.Codes()  # for the windows that this server's pages open in

    class Handler(BaseHTTPRequestHandler):
        server_version = "ALICE"
        timeout = REQUEST_TIMEOUT
        phone = False  # the phone server's handler (alice/app/phone.py) sets this

        def log_message(self, *args: Any) -> None:  # silent
            pass

        # ------------------------------------------------------------ helpers
        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in state.allowed_hosts

        def _origin_ok(self) -> bool:
            """If the browser sends an Origin, it must come from an allowed address (companion to Host check; prevents
            site page from using API even if token leaks). Origin-less clients (watch automations) unaffected. The
            phone app's bundled UI (app_origins) may call the versioned API only."""
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            if self._app_origin():
                return True
            return (urlparse(origin).hostname or "") in state.allowed_hosts

        def _this_computer(self) -> bool:
            """Was this asked on this computer itself? The relay and the account tunnel reach the phone server from
            this computer's own address, so nothing that came to that server counts."""
            return not self.phone and str(self.client_address[0]) in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        api_v1 = False  # this request came as /api/v1/...

        def _v1(self) -> None:
            """/api/v1/<x> is answered as /api/<x> (#1214); the answer then says its version (X-Alice-Api-Version)."""
            if self.path.startswith(API_V1):
                self.path = "/api/" + self.path[len(API_V1):]
                self.api_v1 = True

        def _app_origin(self) -> str:
            """The phone app's origin when this is its versioned API request, else ""."""
            origin = self.headers.get("Origin") or ""
            if not self.api_v1:
                return ""
            # the allowed list's own string, never the request's: nothing from the request goes into a header
            return next((o for o in sorted(app_origins()) if o == origin), "")

        def _cors(self) -> dict[str, str]:
            """Headers that let the app's bundled UI read the answer (no cookies across origins: the key is a header)."""
            out: dict[str, str] = {}
            if self.api_v1:
                out["X-Alice-Api-Version"] = str(API_VERSION)
            origin = self._app_origin()
            if origin:
                out["Access-Control-Allow-Origin"] = origin
                out["Access-Control-Expose-Headers"] = CORS_EXPOSE_HEADERS
                out["Vary"] = "Origin"
            return out

        def _token_ok(self, query: dict[str, list[str]]) -> bool:
            tok = self.headers.get("X-Alice-Token") or (query.get("t") or [""])[0]
            return _same(tok, state.token)

        def _page_token(self) -> str:
            """What a page this request opened sends from then on (the phone server: what opened it, phone.py)."""
            return state.token

        def _send(self, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None,
                  cache: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")  # URL contains key, prevent leaking to external links
            headers = dict(extra or {})
            for k, v in self._cors().items():
                headers[k] = f"{headers[k]}, {v}" if k == "Vary" and k in headers else v
            for k, v in headers.items():
                self.send_header(k, v)
            try:
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:  # the client closed the tab or changed network: not an error to log
                self.close_connection = True

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _body(self) -> dict[str, Any]:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise BadRequest(400, _("invalid Content-Length")) from None
            if n <= 0:
                return {}
            if n > MAX_BODY:  # silently proceeding with empty body caused attached images to be lost
                raise BadRequest(413, _("request too large"))
            try:
                data = json.loads(self.rfile.read(n))
            except ValueError:  # JSONDecodeError and non-UTF-8 body (UnicodeDecodeError)
                raise BadRequest(400, _("invalid JSON")) from None
            return data if isinstance(data, dict) else {}

        def _deny(self) -> None:
            self._drain()
            self._send(403, b"forbidden", "text/plain")

        def _drain_waiting(self, limit: int = 1 << 20, wait: float = 0.2) -> None:
            """Read and drop what the client already sent of a body whose length can't be trusted (an invalid or too
            large Content-Length, #1518): _drain needs a valid length. Up to `limit` bytes, waiting at most `wait`
            between chunks, so an answer to a bad body isn't lost to a TCP reset on Windows."""
            sock = self.connection
            try:
                old = sock.gettimeout()
                sock.settimeout(wait)
            except OSError:
                return
            try:
                got = 0
                while got < limit:
                    chunk = self.rfile.read1(65536)  # type: ignore[attr-defined]
                    if not chunk:
                        break
                    got += len(chunk)
            except (OSError, ValueError):
                pass  # nothing more within the wait, or the client went away
            finally:
                try:
                    sock.settimeout(old)
                except OSError:
                    pass  # the client closed the connection

        def _drain(self) -> None:
            """Read and drop an unread request body before answering early. Closing the socket with body bytes
            still unread makes the OS send a TCP reset instead of a normal close, and on Windows the reset discards
            the response the client was about to read (WinError 10053/10054: flaky
            test_foreign_origin_is_denied_even_with_token). Bodies over MAX_BODY are not read."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return
            if not 0 < n <= MAX_BODY:
                return
            try:
                while n > 0:
                    chunk = self.rfile.read(min(n, 65536))
                    if not chunk:
                        break
                    n -= len(chunk)
            except OSError:
                pass  # the client went away: nothing to answer

        def _file_get(self, q: dict[str, list[str]], signed: bool = False) -> None:
            """The bytes of a file ALICE sent with send_file (the phone saves or shows it: it can't open the computer's
            folder). Only that list, as for Preview and Open. signed: reached with a /api/file_link signature instead
            of the key; it must match this path and not be expired. ?inline=1 shows it (sandboxed) instead of a
            download (Content-Disposition: attachment)."""
            from alice.tools.meta import SENT_FILES

            raw = str((q.get("path") or [""])[0])
            if signed and not file_link_ok(raw, str((q.get("e") or [""])[0]), str((q.get("k") or [""])[0]),
                                           state.token):
                return self._deny()
            f = sent_path(raw, SENT_FILES)
            if f is None or not f.is_file():
                return self._json({"ok": False, "error": _("file not found")}, 404)
            if f.stat().st_size > FILE_GET_MAX:
                return self._json({"ok": False, "error": _("the file is too big")}, 413)
            mime, extra = file_get_headers(f, (q.get("inline") or [""])[0] == "1")
            return self._send(200, f.read_bytes(), mime, extra)

        def _preview(self, path: str) -> None:
            """/preview/<preview key>/<project>/<path>: serve the site in the project folder in sandbox."""
            from urllib.parse import unquote

            from alice.site import content_type, safe_path
            from alice.tools.base import ToolError

            parts = path.split("/", 4)  # "", "preview", key, project, path
            if len(parts) < 4 or not _same(parts[2], state.preview_token):
                return self._deny()
            try:
                team = state.get_team(parts[3])
            except ToolError:
                return self._send(404, b"not found", "text/plain")
            f = safe_path(team.cwd, unquote(parts[4] if len(parts) > 4 else ""))
            if f is None:
                return self._send(404, b"not found", "text/plain")
            try:
                body = f.read_bytes()
            except OSError:
                return self._send(404, b"not found", "text/plain")
            self._send(200, body, content_type(f),
                       {"Content-Security-Policy": PREVIEW_CSP, "Access-Control-Allow-Origin": "*"})
            return None

        def _send_page(self, name: str, csp: str) -> None:
            """An app page, gzipped when the client takes it: the pages carry the whole translation catalog
            (index.html is ~280 KB before it), and the phone loads /m over Wi-Fi each time the app opens. The page
            echoes nothing from the request, so compressing it next to the token leaks nothing."""
            body = _page(name, self._page_token()).encode("utf-8")
            extra = {"Content-Security-Policy": csp, "Vary": "Accept-Encoding"}
            # On this computer the bytes cost nothing to move, while compressing a page takes ~6 ms: only the
            # phone and other LAN clients get it gzipped.
            local = str(self.client_address[0]) in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
            if not local and len(body) >= _GZIP_MIN and _accepts_gzip(self.headers.get("Accept-Encoding")):
                body = gzip.compress(body, 6, mtime=0)
                extra["Content-Encoding"] = "gzip"
            return self._send(200, body, "text/html; charset=utf-8", extra)

        def _static(self, name: str, q: dict[str, list[str]]) -> None:
            """/static/<name> (statics.py static_answer)."""
            code, body, headers = static_answer(name, (q.get("v") or [""])[0], self.headers)
            if code == 304:
                self.send_response(304)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                return None
            return self._send(code, body, headers.pop("Content-Type"), headers, cache=headers.pop("Cache-Control", "no-store"))

        def _fail(self) -> None:
            """Unexpected error: details logged to app.log, client receives a short message instead of traceback."""
            log_error()
            from alice.config import ConfigBroken

            why = sys.exc_info()[1]
            try:
                if isinstance(why, ConfigBroken):  # said as it is: only the user can mend the file
                    return self._json({"ok": False, "error": str(why)}, 409)
                self._json({"ok": False, "error": _("server error (details in app.log)")}, 500)
            except OSError:
                pass  # the client is gone; nothing to answer

        # --------------------------------------------------------------- GET
        def do_OPTIONS(self) -> None:  # noqa: N802
            """The CORS preflight of the app's bundled UI (#1214), for the versioned API only; anything else is denied."""
            self._v1()
            origin = self._app_origin()
            if not origin or not self._host_ok():
                return self._deny()
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", CORS_ALLOW_HEADERS)
            self.send_header("Access-Control-Max-Age", "600")
            # A page on a public origin asking a private address (Chrome's Private Network Access): allowed here, the
            # key still guards every request.
            if (self.headers.get("Access-Control-Request-Private-Network") or "").lower() == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Vary", "Origin")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None

        def do_GET(self) -> None:  # noqa: N802
            self._v1()
            try:
                self._get()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass  # the client closed the connection
            except BadRequest as e:
                self._json({"ok": False, "error": str(e)}, e.code)
            except sess.ChatClosed as e:
                self._json({"ok": False, "error": str(e)}, 503)
            except Exception:  # noqa: BLE001 - connection should not drop without a response
                self._fail()

        def _own_window(self) -> bool:
            """Does the request come from this computer, and not over the phone's server?"""
            return not self.phone and str(self.client_address[0]) in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def _open_once(self, path: str, query: str) -> None:
            """A browser window that ALICE started, with a one-time code in its address (alice/app/once.py)."""
            q = parse_qsl(query, keep_blank_values=True)
            if not self._own_window() or not codes.take(dict(q).get("c", "")):
                return self._deny()
            there = urlencode([("t", state.token)] + [(k, v) for k, v in q if k not in ("c", "t")])
            return self._send(303, b"", "text/plain", {"Location": f"{path}?{there}"})

        def _account_linked(self, q: dict[str, list[str]]) -> None:
            """The browser comes back from the account server's sign-in page (alice/account/link.py). It has no app
            token: the link's id and its one-time code, which only that page could hand over, take its place."""
            if self.phone or self.client_address[0] not in ("127.0.0.1", "::1"):
                return self._deny()
            ok = state.account.linked((q.get("link") or [""])[0][:64], (q.get("code") or [""])[0][:32])
            title = _("You're signed in") if ok else _("This sign-in ran out")
            text = _("You can go back to ALICE and close this tab.") if ok else _("Start again from ALICE.")
            body = ("<!doctype html><html><head><meta charset='utf-8'><title>ALICE Lumière</title>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                    "<link rel='stylesheet' href='/static/atelier.css'><link rel='stylesheet' href='/static/linked.css'>"
                    "<script src='/static/mode.js'></script></head><body><main>"
                    "<img src='/static/alice.png' alt='' width='64' height='64'>"
                    f"<h1 class='at-display'>{html.escape(title)}</h1><p class='at-muted'>{html.escape(text)}</p>"
                    "</main></body></html>")
            self._send(200, body.encode("utf-8"), "text/html; charset=utf-8", {
                "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; "
                                           "font-src 'self'; frame-ancestors 'none'; base-uri 'none'",
                "Referrer-Policy": "no-referrer"})

        def _get(self) -> None:
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if not self._host_ok():
                return self._deny()
            if not u.path.startswith(("/preview/", "/static/")) and not self._origin_ok():
                return self._deny()  # preview requests resources from sandboxed iframe (Origin: null)
            if u.path in once.PAGES and "c" in q:
                return self._open_once(u.path, u.query)
            if u.path == "/":
                if not self._token_ok(q):
                    return self._deny()
                return self._send_page("index.html", CSP)
            if u.path == "/account/linked":
                return self._account_linked(q)
            if u.path == "/quick":
                if not self._token_ok(q):
                    return self._deny()
                return self._send_page("quick.html", CSP.replace("img-src 'self' data:",
                                                                 "img-src 'self' data:; media-src 'self' blob:"))
            if u.path == "/live":  # ALICE Live (#1538): the computer-control bar's own window
                if not self._token_ok(q):
                    return self._deny()
                return self._send_page("live.html", CSP.replace("img-src 'self' data:",
                                                                "img-src 'self' data:; media-src 'self' blob:"))
            if u.path == "/m":  # mobile web app
                if not self._token_ok(q):
                    return self._deny()
                return self._send_page("m.html", CSP.replace("img-src 'self' data:", "img-src 'self' data: blob:"))
            if u.path == "/m.webmanifest":  # "Add to Home Screen": launch URL carries the token
                if not self._token_ok(q):
                    return self._deny()
                body = json.dumps({"name": "ALICE", "short_name": "ALICE", "start_url": f"/m?t={self._page_token()}",
                                   "display": "standalone", "background_color": "#000000", "theme_color": "#000000",
                                   "icons": [{"src": "/static/alice.png", "sizes": "512x512", "type": "image/png"}]})
                return self._send(200, body.encode("utf-8"), "application/manifest+json")
            if u.path.startswith("/preview/"):
                return self._preview(u.path)
            if u.path.startswith("/static/"):
                return self._static(u.path[len("/static/"):], q)
            if u.path == "/api/file_get" and "k" in q and not self._token_ok(q):
                # a signed short-lived link (/api/file_link) instead of the key: the phone's browser or viewer
                return self._file_get(q, signed=True)
            if not self._token_ok(q):
                return self._deny()
            sid = (q.get("sid") or [""])[0]  # the chat that the page shows; none: the front chat (AppState.at)
            if u.path == "/api/events":
                return self._events()
            if u.path == "/api/hello":  # the versioned API's handshake (#1214)
                return self._json(hello())
            if u.path == "/api/web/idle":
                return self._json(state.idle_view())
            if u.path == "/api/quick/pending":
                pending, state.quick_pending = state.quick_pending, None
                return self._json(pending or {})
            if u.path == "/api/live/commands":  # ALICE Live: the user's own commands and what to say for them
                from alice.commands import load_custom

                cwd = state.live.ctx.cwd if state.live is not None else Path.home()
                return self._json({"ok": True, "commands": [
                    {"name": c.name, "description": c.description, "phrases": c.phrases}
                    for c in sorted(load_custom(cwd).values(), key=lambda c: c.name)]})
            if u.path == "/api/live/privacy":  # ALICE Live: what it sends and keeps, and the OS permissions (#1559)
                from alice.app import live

                return self._json({"ok": True, **live.privacy(state)})
            if u.path == "/api/live/state":
                from alice.app import live

                if (q.get("bar") or [""])[0] == "1":  # the bar itself says it is open, not the phone (#1554)
                    live.mark_seen()
                return self._json({"ok": True, **live.live_state(state)})
            if u.path == "/api/state":  # sid: the chat the page shows (the phone's); none: the computer's front chat
                return self._json(state.status((q.get("sid") or [""])[0]))
            if u.path == "/api/remote/status":
                from alice.app import remote

                return self._json(remote.status())
            if u.path == "/api/remote/screen":
                from alice.app import remote

                try:
                    return self._send(200, remote.screen_jpeg(int((q.get("m") or ["1"])[0])), "image/jpeg")
                except Exception:  # noqa: BLE001 - failed to capture screen (e.g. lock screen)
                    return self._send(503, b"", "image/jpeg")
            if u.path == "/api/remote/apps":
                from alice.app import remote

                return self._json({"apps": remote.apps()})
            if u.path == "/api/call":  # ongoing call (empty if none)
                return self._json(state.calls.view())
            if u.path == "/api/call/audio":
                try:
                    n = int((q.get("n") or ["0"])[0])
                except ValueError:
                    n = 0
                wav = state.calls.audio((q.get("id") or [""])[0], n)
                if wav is None:
                    return self._send(404, b"not found", "text/plain")
                return self._send(200, wav, "audio/wav")
            if u.path == "/api/cliproxy":  # Claude Code proxy accounts (CLIProxyAPI)
                from alice.app import cliproxy

                return self._json(cliproxy.status())
            if u.path == "/api/remote/windows":
                from alice.app import remote

                return self._json({"windows": remote.windows()})
            if u.path == "/api/picture":
                url = state.picture(sid, (q.get("at") or [""])[0], (q.get("n") or [""])[0])
                if not url:
                    return self._json({"ok": False, "error": _("file not found")}, 404)
                return self._json({"ok": True, "url": url})
            if u.path == "/api/history":  # sid: active chat of that device (phone), otherwise foreground
                items = state.history_for((q.get("sid") or [""])[0])
                if (q.get("brief") or [""])[0] == "1":
                    # The phone draws a tool call as its name and summary and never shows the result; results run
                    # up to tool_output_chars (12,000) each, most of a long chat's history in bytes. The task list is
                    # the exception: its result is what is drawn.
                    items = [{k: v for k, v in it.items() if k != "text"}
                             if it.get("type") == "tool" and it.get("name") != "todo_write" else it
                             for it in items]
                return self._json(items)
            if u.path == "/api/session/export":  # a chat as Markdown (#573); no id: the foreground chat
                sid = (q.get("id") or [""])[0]
                if sid and not state._SID_RX.fullmatch(sid):
                    return self._json({"ok": False, "error": _("no such chat")}, 404)
                items = state.history_for(sid)
                if not items:
                    return self._json({"ok": False, "error": _("this chat is empty")}, 404)
                meta = sess.load_meta().get(sid or state.chat.sid) or {}
                first = next((it.get("text", "") for it in items if it.get("type") == "user"), "")
                title = meta.get("title") or meta.get("auto_title") or first[:70].replace("\n", " ").strip()
                return self._json({"ok": True, "title": title, "markdown": chat_markdown(title, items)})
            if u.path == "/api/sessions":
                rows = []
                for i, c, t in sess.list_sessions(60):
                    try:
                        updated = (sess.sessions_dir() / f"{i}.json").stat().st_mtime
                    except OSError:
                        updated = 0
                    rows.append({"id": i, "cwd": c, "title": t, "updated": updated})
                meta = sess.load_meta()
                from alice import work

                main = work.main_sid()
                listed = {r["id"] for r in rows}
                for sid, m in meta.items():  # a channel or a pinned chat stays in the rail however old it is
                    if isinstance(m, dict) and (m.get("channel") or m.get("pinned")) and sid not in listed \
                            and (sess.sessions_dir() / f"{sid}.json").exists():
                        found = sess.list_one(sid) if m.get("pinned") else None
                        rows.append({"id": sid, "cwd": found[1] if found else "", "title": found[2] if found else "",
                                     "updated": (sess.sessions_dir() / f"{sid}.json").stat().st_mtime})
                for r in rows:
                    m = meta.get(r["id"]) or {}
                    if isinstance(m.get("channel"), dict):
                        r["channel"] = m["channel"]
                    if m.get("auto_title"):  # title generated from the first prompt; otherwise start of prompt
                        r["title"] = m["auto_title"]
                    if m.get("title"):
                        r["auto_title"], r["title"] = r["title"], m["title"]
                    r["pinned"] = bool(m.get("pinned"))
                    r["moved_to"], r["moved_from"] = moves.place(m.get("moved_to")), moves.place(m.get("moved_from"))
                    if r["id"] == main:  # Everything: shown as Everything, not again under Sessions
                        r["main"] = True
                    if isinstance(m.get("task"), dict):  # ALICE's task chat: listed in Focus, not in Sessions
                        r["task"] = True
                return self._json(rows)
            if u.path == "/api/session/move":  # the cloud's chats, to continue one here (alice/app/chat_move.py)
                from alice.app import chat_move

                return self._json(chat_move.view(state))
            if u.path == "/api/work":
                # Focus: ALICE's work chats (state, steps, last answer) and her suggestions
                from alice import work

                archived = (q.get("archived") or [""])[0] == "1"
                meta, running = sess.load_meta(), set(state.running())
                # Tasks marked done in the last 3 days stay reachable, so a wrong click can be undone (#966).
                recent = [t for t in work.list_tasks(meta, running, sess.sessions_dir(), True)
                          if t["state"] == "done" and time.time() - float(t["archived"] or 0) < 3 * 86400][:8]
                tasks = work.list_tasks(meta, running, sess.sessions_dir(), archived)
                for t in tasks:  # a "limit" whose resume is no longer planned is stopped, not waiting (#1272)
                    if t["outcome"] == "limit" and not state.waits_for_limit(t["id"]):
                        t["outcome"] = "stopped"
                tasks = [state.task_status(t) for t in tasks]
                return self._json({"tasks": tasks, "suggested": work.list_suggestions(), "done": recent})
            if u.path.startswith("/api/kasa/"):
                # The Memory page: ALICE's beyin vault (alice/kasa.py)
                from alice import kasa

                qq = parse_qs(u.query)
                arg = (qq.get("path") or qq.get("q") or [""])[0]
                if not kasa.enabled(state.cfg) or not kasa.ensure():
                    return self._json({"ok": False, "error": _("Memory is off")}, 409)
                try:
                    if u.path == "/api/kasa/tree":
                        from alice.sync import memory as mem

                        asked = mem.ask(alice_home() / "sync")
                        return self._json({"ok": True, "vault": str(kasa.vault_dir()), "notes": kasa.tree(),
                                           "asked": {"id": asked["id"], "n": len(asked["notes"])} if asked else None})
                    if u.path == "/api/kasa/note":
                        return self._json({"ok": True, **kasa.read_note(arg)})
                    if u.path == "/api/kasa/search":
                        return self._json({"ok": True, "hits": kasa.search(arg)})
                    if u.path == "/api/kasa/graph":
                        return self._json({"ok": True, **kasa.graph()})
                    if u.path == "/api/kasa/data":
                        return self._json({"ok": True, **kasa.read_data(arg)})
                    if u.path == "/api/kasa/care":
                        from alice import kasa_care

                        return self._json({"ok": True, "runs": kasa_care.runs()})
                except FileNotFoundError:
                    return self._json({"ok": False, "error": _("No such note")}, 404)
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                return self._json({"ok": False, "error": "not found"}, 404)
            if u.path == "/api/created":
                # Prism: the files ALICE made and sent; Open/Preview/Download work on them as on the chat cards
                from alice import work
                from alice.tools.meta import SENT_FILES

                rows = work.list_created()
                SENT_FILES.update(r["path"] for r in rows)
                return self._json(rows)
            if u.path == "/api/changes":
                with state.at(sid) as chat:
                    return self._json(session_changes(chat.agent.checkpoints, chat.ctx.cwd))
            if u.path == "/api/projects":
                return self._json(state.projects())
            if u.path == "/api/project/templates":
                from alice.team import list_templates

                return self._json(list_templates())
            if u.path == "/api/project/check_guess":
                from alice.team import guess_check

                raw = (q.get("cwd") or [""])[0]
                with state.at(sid) as chat:
                    path = chat.ctx.resolve(raw) if raw else chat.ctx.cwd
                return self._json({"check": guess_check(path) if path.is_dir() else ""})
            if u.path == "/api/project/diff":
                from alice.tools.base import ToolError

                try:
                    team = state.get_team((q.get("id") or [""])[0])
                    return self._json({"diff": team.diff((q.get("member") or [""])[0])})
                except ToolError as e:
                    return self._json({"ok": False, "error": str(e)}, 404)
            if u.path == "/api/project":
                from alice.tools.base import ToolError

                try:
                    return self._json(state.project_detail((q.get("id") or [""])[0], (q.get("member") or [""])[0]))
                except ToolError as e:
                    return self._json({"ok": False, "error": str(e)}, 404)
            if u.path == "/api/usage":
                # Session breakdown (Usage Breakdown dialog) + today's request count per model (Settings > Usage).
                # and this week's, model by model and day by day (#1158)
                usage = state.router.usage
                with state.at(sid) as chat:
                    mine = chat.agent.usage_breakdown()
                return self._json({**mine, "today": usage.today(), "week": usage.period(7),
                                   "days": usage.days(7)})
            if u.path == "/api/prs":
                with state.at(sid) as chat:
                    return self._json(state.pr_panel(force=(q.get("force") or [""])[0] == "1", chat=chat))
            if u.path == "/api/procs":
                return self._json(state.procs_view((q.get("sid") or [""])[0]))
            if u.path == "/api/subagents":
                with state.at(sid) as chat:
                    return self._json(state.subagents_view(chat))
            if u.path == "/api/watches":
                return self._json(state.watches.view((q.get("sid") or [""])[0]))
            if u.path == "/api/workflows":
                return self._json(state.workflows_view((q.get("sid") or [""])[0]))
            if u.path in ("/api/browser/frame", "/api/browser/tabs"):
                from alice.app.builtin_browser import BrowserError, find_chromium

                bb = state.builtin_browser()
                if not bb.running():
                    none = hosts.place() == hosts.WEB and not find_chromium()  # the page says why (place.js)
                    return self._json({"ok": False, "idle": True, "none": none, "error": _("the built-in browser is off")})
                try:
                    if u.path == "/api/browser/tabs":
                        return self._json({"ok": True, "tabs": [{k: t[k] for k in ("id", "title", "url")}
                                                                for t in bb.tabs()], "current": bb.current()["id"]})
                    try:
                        size = [int((q.get(k) or [dflt])[0]) for k, dflt in (("q", "60"), ("w", "0"), ("h", "0"))]
                    except ValueError:  # ?q=abc: the request is wrong, not the server
                        return self._json({"ok": False, "error": _("q, w and h must be whole numbers")}, 400)
                    return self._json(bb.frame(*size))
                except (BrowserError, OSError) as e:
                    return self._json({"ok": False, "error": str(e)[:200]})
            if u.path == "/api/file_preview":
                # "Preview" on send_file card: only files displayed to user by ALICE (not arbitrary paths).
                from alice.tools.meta import SENT_FILES

                return self._json(file_preview(str((q.get("path") or [""])[0]), SENT_FILES))
            if u.path == "/api/file_get":
                return self._file_get(q)
            if u.path == "/api/file_link":
                # A short-lived address of a sent file for the phone's browser or viewer (#1206): they can't send
                # the key header. Only files on the list, as for file_get.
                from alice.tools.meta import SENT_FILES

                f = sent_path(str((q.get("path") or [""])[0]), SENT_FILES)
                if f is None or not f.is_file():
                    return self._json({"ok": False, "error": _("file not found")}, 404)
                return self._json(file_link(str((q.get("path") or [""])[0]), state.token))
            if u.path == "/api/files":
                from alice.mentions import complete_paths

                with state.at(sid) as chat:
                    return self._json(complete_paths(chat.ctx.cwd, (q.get("q") or [""])[0]))
            if u.path == "/api/commands":
                from alice.commands import catalog

                with state.at(sid) as chat:
                    return self._json(catalog(chat.ctx.cwd))
            if u.path == "/api/dirs":  # directory picker: subdirectories, quick locations, recent paths
                from alice.app import folders
                from alice.tools.github import clone_root

                out = folders.listing((q.get("path") or [""])[0], (q.get("hidden") or [""])[0] == "1")
                if out.get("ok"):
                    out["places"] = folders.places(clone_root(state.cfg))
                    out["recent"] = folders.recent_dirs()
                return self._json(out)
            if u.path == "/api/github/repos":
                from alice.tools.base import ToolError

                try:
                    return self._json({"ok": True, "repos": state.github_repos((q.get("q") or [""])[0])})
                except ToolError as e:
                    return self._json({"ok": False, "error": str(e)})
            if u.path.startswith("/api/own/") and hosts.place() == hosts.WEB:
                from alice.app import own_files

                return own_files.get(self, state, u.path[9:], q)
            if u.path == "/api/connect":
                return self._json(state.connections())
            if u.path == "/api/assistant":
                return self._json(state.assistant())
            if u.path == "/api/settings/values":
                return self._json({"settings": state.assistant_values()})
            if u.path == "/api/voice":
                return self._json(state.voice_view())
            if u.path == "/api/models/order":
                return self._json(state.router.orders())
            if u.path == "/api/setup":
                view = state.setup.view()
                if self.phone:  # the pairing address holds the key itself, and is only shown on the PC
                    view["phone"] = {**view["phone"], "url": "", "qr": ""}
                return self._json(view)
            if u.path == "/api/features":
                return self._json(state.features.view())
            if u.path.startswith("/api/cloud/"):  # the account's cloud chats on the desktop (#1050 step 11)
                if self.phone:  # the phone talks to the cloud itself, with its own keys
                    return self._json({"ok": False, "error": _("Open this on the PC.")}, 403)
                return self._cloud_get(u.path.removeprefix("/api/cloud/"), {k: v[0] for k, v in q.items() if v})
            if u.path == "/api/account":  # Settings → Connections → Cloud and phone; never through the phone server
                if self.phone:
                    return self._json({"ok": False, "error": _("Open this on the PC.")}, 403)
                return self._json(state.account.view())
            if u.path == "/api/notes":
                return self._json(state.journal.notes_view((q.get("q") or [""])[0]))
            if u.path == "/api/logs":
                return self._json(state.journal.logs_view())
            if u.path == "/api/logs/eval":
                return self._json(state.journal.eval_view())
            if u.path == "/api/automations":
                return self._json(state.automations.view())
            if u.path == "/api/tasks":
                return self._json(state.tasks.view())
            if u.path == "/api/tasks/approvals":
                return self._json(state.tasks.approvals())
            if u.path == "/api/tasks/log":
                r = state.tasks.log((q.get("id") or [""])[0])
                return self._json(r, 200 if r.get("ok") else 404)
            if u.path == "/api/system":
                return self._json(state.system.view())
            if u.path == "/api/system/mictest":
                return self._json(state.system.mic_test.view())
            if u.path == "/api/voice/enroll":
                return self._json(state.enroll.view())
            if u.path == "/api/keys":
                return self._json(state.keys())
            if u.path == "/api/update":
                return self._json(state.check_update() if (q.get("refresh") or [""])[0] == "1"
                                  else (state.update.as_dict() if state.update is not None else {"available": False}))
            if u.path == "/api/tools":
                off = state.agent.tools_off()
                return self._json([{"name": t.name, "risk": t.risk, "description": short_description(t.description),
                                    "off": tool_is_off(t.name, off)} for t in state.agent.tools.values()])
            if u.path == "/api/mcp":
                return self._json(state.mcp_view())
            if u.path == "/api/recap":  # sid: the phone's chat; none: the one in front
                return self._json(state.recap((q.get("sid") or [""])[0]))
            if u.path == "/api/buddy":
                return self._json(state.buddy_view())
            if u.path == "/api/kairos":
                return self._json(state.kairos_view())
            if u.path == "/api/models/all":
                # pinned / brain: the chat's own model (sid: the phone's chat); pins / retired: what Settings sets, the
                # default model for new chats and the other jobs' models (#1213)
                sid = (q.get("sid") or [""])[0]
                live = state.find_chat(sid) if sid else state.chat
                if live is not None:
                    r = live.router
                elif state._SID_RX.fullmatch(sid):
                    r = state._saved_choices(sid)[0]
                else:
                    r = state.chat.router
                base = state.router
                return self._json({"providers": r.catalog_view(), "brain": r.chain("brain"),
                                   "pinned": r.role_overrides.get("brain", [None])[0],
                                   "pins": {role: refs[0] for role, refs in base.role_overrides.items() if refs},
                                   "retired": base.retired_pins(),
                                   # a stale catalog is being read: the page asks once more to show the fresh list
                                   "refreshing": r.catalogs_refreshing()})
            if u.path == "/api/models":
                from alice.providers.router import is_ready, reason_text

                return self._json({role: [{"ref": r, "status": reason_text(st), "ok": is_ready(st)} for r, st in rows]
                                   for role, rows in state.chat.router.status().items()})
            return self._send(404, b"not found", "text/plain")

        def _events(self) -> None:
            asked = parse_qs(urlparse(self.path).query)
            if asked.get("push") and hosts.place() == hosts.WEB:  # the account server (alice/account/push.py)
                with state.web_notify.listen() as q:
                    return self._stream(q, "")
            q = state.bus.subscribe()
            try:
                every = (asked.get("every") or [""])[0]
                self._stream(q, (asked.get("sid") or [""])[0], beat=bool(asked.get("beat")),
                             every=min(45, max(15, int(every))) if every.isascii() and every.isdigit() and len(every) < 4 else 15)
            finally:
                state.bus.unsubscribe(q)

        def _stream(self, q: queue.Queue, sid: str, beat: bool = False, every: int = 15) -> None:
            """every: seconds between two signs of life; a phone in a pocket asks for fewer, each one wakes its radio.
            beat: the sign of life comes as an event. A page never hears of a comment, so to it a stream that a dead
            connection keeps "open" looked the same as one with nothing to say."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            for k, v in self._cors().items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(f"data: {json.dumps({'type': 'status', **state.status(sid)})}\n\n".encode())
                self.wfile.flush()
                while not getattr(q, "behind", False):
                    try:
                        ev = q.get(timeout=every)
                        self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b'data: {"type": "beat"}\n\n' if beat else b": ping\n\n")
                    self.wfile.flush()
                self.close_connection = True  # fallen behind: the end of the stream is what makes the page read again
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass  # the client closed the event stream

        def _cloud_get(self, op: str, query: dict[str, str]) -> None:
            """GET /api/cloud/<op>: a cloud chat call sent on with this PC's account (alice/app/cloud_chats.py); the
            event stream is passed on line by line while both ends keep it open."""
            from alice.app import cloud_chats

            account = cloud_chats.account_of(state)
            if op != "events":
                status, answer = cloud_chats.call(account, "GET", op, query)
                self._json(answer, status)
                return
            status, body, lines = cloud_chats.events(account, query)
            if lines is None:
                self._json(body, status)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            stream = lines()
            try:
                for line in stream:
                    self.wfile.write(line)
                    if line in (b"\n", b"\r\n"):  # an event ends: the page gets it now
                        self.wfile.flush()
            except OSError:
                pass  # the page closed the stream
            finally:
                stream.close()

        def _change_chat(self, p: str, d: dict[str, Any], chat: Chat, sid: str) -> None:
            """What changes an idle chat as a whole: its folder, its length, its files. sid: as the page asked."""
            if p in ("/api/cwd", "/api/github/open"):
                note = {}
                if p == "/api/cwd":
                    path = chat.ctx.resolve(str(d.get("path", "")))
                    if not path.is_dir():
                        return self._json({"ok": False, "error": _("folder not found: {path}", path=path)}, 400)
                    state.set_cwd(path, chat)
                else:
                    try:
                        note = {"note": state.open_github(str(d.get("repo", "")), str(d.get("branch", "")), chat)}
                    except ToolError as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                if chat is not state.chat and len(chat.agent.messages) > 1:
                    chat.save()  # the next message may come after it was closed
                return self._json({"ok": True, **note, **state.status(sid)})
            if p == "/api/compact":
                ok = chat.agent.compact()
                if ok:
                    chat.save()  # prevent archived messages in session file from appearing twice
                return self._json({"ok": ok, **state.status(sid)})
            if p == "/api/rewind":
                try:
                    out = state.rewind(int_field(d, "mi", -1), chat)
                except ValueError as e:  # invalid message index: client error
                    return self._json({"ok": False, "error": str(e)}, 400)
                return self._json({"ok": True, **out, "history": state.history_for(sid), **state.status(sid)})
            path = str(d.get("path", ""))
            try:
                ok = revert_change(chat.agent.checkpoints, path)
            except OSError as e:  # open in another program, or write-protected
                return self._json({"ok": False, "error": _("could not restore: {path} ({error})", path=path, error=e)}, 500)
            return self._json({"ok": ok, "changes": session_changes(chat.agent.checkpoints, chat.ctx.cwd)}, 200 if ok else 404)

        # -------------------------------------------------------------- POST
        def do_POST(self) -> None:  # noqa: N802
            self._v1()
            u = urlparse(self.path)
            if not self._host_ok() or not self._origin_ok() or not self._token_ok({}):
                return self._deny()
            try:
                d = self._body()
            except BadRequest as e:
                self._drain_waiting()  # the body is unread or half read: an answer before it would be reset (#1518)
                return self._json({"ok": False, "error": str(e)}, e.code)
            p = u.path
            sid = str(d.get("sid") or "")  # the chat that the page shows; none: the front chat (AppState.at)
            try:
                if p.endswith("/action") and (no := places.refusal(p.split("/")[-2], str(d.get("action", "")))):
                    return self._json(no, 403)
                if p == "/api/once":  # an address for a browser's command line, without the key
                    if not self._own_window():
                        return self._json({"ok": False, "error": "local only"}, 403)
                    return self._json({"ok": True, "code": codes.new()})
                if p == "/api/here":
                    r = state.here(d)
                    return self._json(r, 200 if r["ok"] else 400)
                if p == "/api/feed/tick":
                    return self._json({"ok": True, "making": state.feed_tick(sid)})
                if p == "/api/feed/answer":
                    from alice import work

                    found = work.card(str(d.get("id") or ""))
                    if found is not None and found.get("kind") == "resume":
                        # the plan decides what the card shows (_resume_done); a plan already gone changes nothing
                        ok = state.resume_answer(str(found.get("sid") or ""), str(d.get("action") or ""))
                        return self._json({"ok": ok, **({} if ok else {"error": _("nothing is waiting any more")})})
                    row = work.answer_card(str(d.get("id") or ""), str(d.get("choice") or ""))
                    if row is None:
                        return self._json({"ok": False, "error": _("no such card")}, 404)
                    state.bus.publish({"type": "card", "card": row, "sid": row.get("sid", "")})
                    return self._json({"ok": True})
                if p == "/api/work/action":
                    from alice import work

                    act, wid = str(d.get("action") or ""), str(d.get("id") or "")
                    if act in ("archive", "unarchive"):
                        def mark(m: dict) -> dict:
                            if act == "archive":
                                m["archived"] = time.time()
                            else:
                                m.pop("archived", None)
                            return m

                        if sess.change_task(wid, mark) is None:
                            return self._json({"ok": False, "error": _("no such task")}, 404)
                    elif act in ("accept", "dismiss"):
                        row = work.take_suggestion(wid) if act == "accept" else work.dismiss_suggestion(wid)
                        if row is None:
                            return self._json({"ok": False, "error": _("no such suggestion")}, 404)
                        if act == "accept":
                            new, err = "", "not started"
                            try:
                                with state.at(sid, keep=True) as chat:  # the task reports to the chat it was started from
                                    api = SessionsAPI(state, chat)
                                    api.words = ACCEPTED_NOTE.format(title=row["title"])
                                    new, err = api.start(row["prompt"], row["title"], False, proposed=True)
                            finally:
                                if err:  # refused or failed: the card stays as it was
                                    work.put_back(row)
                            if err:
                                return self._json({"ok": False, "error": err}, 409)
                            state.bus.publish({"type": "work"})
                            return self._json({"ok": True, "id": new})
                    elif act == "start":
                        # Focus, "Add a task": the sentence starts a task from the main chat
                        text = str(d.get("text") or "").strip()
                        if not text:
                            return self._json({"ok": False, "error": _("empty message")}, 400)
                        title = str(d.get("title") or "").strip() or text.splitlines()[0][:80]
                        main = work.main_sid()  # without one named: not whatever chat is in front just now
                        with state.at(sid or (main if main and state._SID_RX.fullmatch(main) else ""), keep=True) as chat:
                            new, err = SessionsAPI(state, chat).start(text, title, False, by_user=True)
                        if err:
                            return self._json({"ok": False, "error": err}, 409)
                        state.bus.publish({"type": "work"})
                        return self._json({"ok": True, "id": new})
                    elif act == "archive_file":
                        if not work.archive_created(str(d.get("path") or "")):
                            return self._json({"ok": False, "error": _("file not found")}, 404)
                    else:
                        return self._json({"ok": False, "error": _("unknown action: {action}", action=act)}, 400)
                    state.bus.publish({"type": "work"})
                    return self._json({"ok": True})
                if p == "/api/focus":  # a page went to the front or the back: a reply you watch notifies nothing
                    state.presence.report(str(d.get("page") or ""), str(d.get("client") or ""), bool(d.get("focused")))
                    return self._json({"ok": True})
                if p == "/api/send":
                    from alice.app.attachments import clean_files

                    text = str(d.get("text", "")).strip()
                    images = d.get("images") or []
                    if not isinstance(images, list) or not all(isinstance(i, str) for i in images):
                        return self._json({"ok": False, "error": _("bad picture")}, 400)
                    images = images[:6]
                    files, bad = clean_files(d.get("files"))
                    if bad:
                        return self._json({"ok": False, "error": bad}, 400)
                    if not text and not images and not files:
                        return self._json({"ok": False, "error": _("empty message")}, 400)
                    if not text and images:
                        text = _("Look at this image.")
                    # The phone app marks its requests (m.js); the relay passes the header through.
                    client = "phone" if (self.headers.get("X-Alice-Client") or "").strip().lower() == "phone" else ""
                    mid = d.get("client_message_id")
                    if mid is not None and (not isinstance(mid, str) or len(mid) > 64):
                        return self._json({"ok": False, "error": _("bad message id")}, 400)
                    pasted = [p[:200_000] for p in d.get("pasted") or [] if isinstance(p, str) and p.strip() and p in text][:20] \
                        if isinstance(d.get("pasted"), list) else []
                    if mid:  # the phone: a retried send is not run twice (#1273)
                        status, body = state.send_once(mid, text, images, sid, files=files, client=client,
                                                       **({"pasted": pasted} if pasted else {}))
                        return self._json(body, status)
                    kw: dict[str, Any] = {"files": files} if files else {}
                    if client:
                        kw["client"] = client
                    if pasted:
                        kw["pasted"] = pasted
                    if d.get("first"):
                        kw["first"] = str(d["first"])[:64]
                    if isinstance(d.get("timing"), dict):  # the Live bar: from the last word to here (#1584)
                        kw["timing"] = d["timing"]
                    if isinstance(d.get("word_ms"), (int, float)):  # spoken: how long ago the user's last word was
                        live_now = state.find_chat(sid)
                        if live_now is not None:
                            live_now.agent.interjection.said(float(d["word_ms"]))
                    ok, err = state.send(text, images, sid, **kw)
                    return self._json({"ok": ok, "error": err}, 200 if ok else 409)
                if p == "/api/upload":  # a file for a message, in pieces (attach.js, #1722)
                    from alice.app import attachments

                    try:
                        return self._json({"ok": True, **attachments.upload(d)})
                    except attachments.UploadError as e:
                        return self._json({"ok": False, "error": str(e), **e.more}, e.code)
                if p == "/api/remote/action":
                    from alice.app import remote

                    try:
                        return self._json({"ok": True, "text": remote.action(d)})
                    except Exception as e:  # noqa: BLE001 - short reason for user
                        return self._json({"ok": False, "error": str(e)[:200]}, 400)
                if p == "/api/client_error":  # phone client page errors: ~/.alice/phone-errors.log
                    from datetime import datetime

                    try:
                        f = alice_home() / "phone-errors.log"
                        if f.exists() and f.stat().st_size > 500_000:
                            f.replace(f.with_suffix(".log.1"))
                        with f.open("a", encoding="utf-8") as fh:
                            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {str(d.get('text', ''))[:1500]}\n")
                    except OSError:
                        pass  # logging must not break the request
                    return self._json({"ok": True})
                if p == "/api/watch":
                    if state.watch_store is None:
                        return self._json({"ok": False, "error": _("watch data is off on this server")}, 404)
                    from alice.health.watch import ingest

                    return self._json({"ok": True, "added": ingest(state.watch_store, d)})
                if p == "/api/transcribe":
                    import base64

                    from alice.voice.stt import NoKey, STTError

                    try:
                        data = base64.b64decode(str(d.get("audio", "")))
                        # the name's end tells the services what it is: Chrome and Firefox record webm or ogg, Safari mp4
                        ext = next((e for e in ("ogg", "mp4", "wav") if e in str(d.get("mime", ""))), "webm")
                        if d.get("source") == "live":
                            from alice.app import live

                            live.spoken(state)
                        began = time.monotonic()
                        text = state.transcribe(data, f"speech.{ext}")
                        took = round((time.monotonic() - began) * 1000)
                        if d.get("source") == "live":
                            live.heard(state, text)
                        if d.get("source") != "live" or not text.strip():  # the bar's request logs these itself (#1584)
                            state.log_voice_timing(str(d.get("source") or "app"), d.get("tail_ms"), took, len(data), text)
                        return self._json({"ok": True, "text": text, "stt_ms": took})
                    except NoKey:
                        return self._json({"ok": False, "code": "no_key", "error": _("To write down what you say, ALICE needs a Groq, Gemini or ElevenLabs key. Add one in Settings, under Model keys and accounts.")})
                    except (STTError, ValueError) as e:
                        return self._json({"ok": False, "error": str(e)}, 502)
                if p.startswith("/api/own/") and hosts.place() == hosts.WEB:
                    from alice.app import own_files

                    return own_files.post(self, state, p[9:], d)
                if p == "/api/web/keys" and hosts.place() == hosts.WEB:  # so does this
                    return self._json({"ok": state.pc_keys.take(d)})
                if p == "/api/web/notes" and hosts.place() == hosts.WEB:
                    return self._json(state.web_notes.take(d))
                if p == "/api/connect/web" and hosts.place() == hosts.WEB:  # from the account server, never from a page
                    from alice.connect import web as connect_web

                    return self._json(connect_web.begin(state.cfg, d) if d.get("do") == "begin"
                                      else connect_web.finish(d, state.bus.publish, state.add_key))
                if p == "/api/connect/auth":
                    r = state.connect_auth(str(d.get("name", "")))
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/connect/logout":
                    return self._json(state.connect_logout(str(d.get("name", ""))))
                if p == "/api/connect/new":
                    if self.phone:  # it opens an editor on the PC
                        return self._json({"ok": False, "error": _("Open this on the PC.")}, 403)
                    r = connect_new(str(d.get("name", "")))
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/assistant/set":
                    sec, key, val = str(d.get("section", "")), str(d.get("key", "")), d.get("value")
                    if state.assistant_set(sec, key, val):
                        return self._json({"ok": True})
                    return self._json({"ok": False, "error": state.assistant_refusal(sec, key, val)}, 400)
                if p == "/api/voice/preview":
                    r = state.voice_preview(str(d.get("voice", "")))
                    return self._json(r, 200 if r.get("ok") else 400)
                if p.startswith("/api/cloud/"):  # the account's cloud chats on the desktop (#1050 step 11)
                    if self.phone:
                        return self._json({"ok": False, "error": _("Open this on the PC.")}, 403)
                    from alice.app import cloud_chats

                    status, answer = cloud_chats.call(cloud_chats.account_of(state), "POST",
                                                      p.removeprefix("/api/cloud/"), data=d)
                    return self._json(answer, status)
                if p == "/api/account/action":
                    if self.phone:
                        return self._json({"ok": False, "error": _("Open this on the PC.")}, 403)
                    state.account.port = self.server.server_address[1]
                    r = state.account.action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/features/action":
                    r = state.features.action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/setup/action":
                    r = state.setup.action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/notes/action":
                    r = state.journal.notes_action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/logs/action":
                    r = state.journal.logs_action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/automations/action":
                    r = state.automations.action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/tasks/action":
                    r = state.tasks.action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/system/action":
                    r = state.system.action(str(d.get("action", "")), d)
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/voice/enroll":
                    r = state.enroll_action(str(d.get("action", "")))
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/voice/set":
                    r = state.set_voice(str(d.get("voice", "")))
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/buddy":
                    return self._json(state.buddy_action(str(d.get("action", "")), str(d.get("value", ""))))
                if p == "/api/kairos":
                    return self._json(state.kairos_action(str(d.get("action", ""))))
                if p == "/api/feedback":
                    from alice.evals import record_feedback

                    new = record_feedback(str(d.get("say", ""))[:4000], str(d.get("reply", ""))[:4000],
                                          str(d.get("note", ""))[:1000], source="uygulama")
                    return self._json({"ok": True, "added": new})
                if p == "/api/report":
                    from alice.app import report_answer

                    return self._json(report_answer.take(state.account.client(), d))
                if p.startswith("/api/call/"):
                    return self._json(state.call_action(p.rsplit("/", 1)[1], d))
                if p.startswith("/api/cliproxy/"):
                    from alice.app import cliproxy

                    what = p.rsplit("/", 1)[1]
                    if what == "login":
                        return self._json(cliproxy.login_url(str(d.get("provider", ""))))
                    if what == "install":
                        from alice.app import cliproxy_setup

                        return self._json(cliproxy_setup.install_async())
                    if what == "remove":
                        return self._json(cliproxy.remove(str(d.get("name", ""))))
                if p == "/api/cliproxy/login/status":
                    from alice.app import cliproxy

                    done = cliproxy.login_state(str(d.get("state", "")))
                    if done.get("status") == "ok":  # the account is back: its models are asked again at once
                        cliproxy.refresh_models()
                        state.router.reopen("cliproxy")
                    return self._json(done)
                if p == "/api/cliproxy/login/cancel":
                    from alice.app import cliproxy

                    return self._json(cliproxy.cancel_login(str(d.get("state", ""))))
                if p == "/api/keys/set":
                    r = state.set_key(str(d.get("key", "")), str(d.get("value", "")))
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/keys/add":  # key pool: add another key to provider
                    r = state.add_key(str(d.get("base", "")), str(d.get("value", "")))
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/keys/strategy":
                    return self._json(state.set_key_strategy(str(d.get("strategy", ""))))
                if p == "/api/providers/add":
                    return self._json(state.add_provider(d))
                if p == "/api/providers/remove":
                    return self._json(state.remove_provider(str(d.get("name", ""))))
                if p == "/api/assistant/action":
                    return self._json(state.assistant_action(str(d.get("action", "")), d))
                if p == "/api/update/mode":
                    mode = str(d.get("mode", ""))
                    ok = state.set_update_mode(mode)
                    out = {"ok": ok, "mode": state._update_mode()}
                    if not ok:
                        out["error"] = _("one of: {choices}", choices="auto, notify, off")
                    return self._json(out, 200 if ok else 400)
                if p == "/api/update/check":
                    return self._json(state.check_update())
                if p == "/api/update/apply":
                    r = state.apply_update(force=bool(d.get("force")))
                    return self._json(r, 200 if r.get("ok") else 409)
                if p == "/api/stop":
                    # ok: the request was taken (stopping a chat that already ended is no error); stopped: whether
                    # anything was running or waiting, so a Stop that did nothing is no longer silent (#1272)
                    sid = str(d.get("sid") or "")
                    if sid == sess.LIVE_SID and state._live_voice is not None:
                        state._live_voice.jobs.clear()  # the button ends what waits as well, as a spoken "stop" does
                    return self._json({"ok": True, "stopped": state.stop(sid)})
                if p in ("/api/procs/background", "/api/procs/kill", "/api/procs/output"):
                    return self._json(state.procs_action(p.rsplit("/", 1)[1], d))
                if p == "/api/permission":
                    pid, ans = str(d.get("id")), str(d.get("answer"))
                    return self._json({"ok": any(ui.answer(pid, ans) for ui in state.all_uis())})
                if p == "/api/choice":
                    pid, ans = str(d.get("id")), str(d.get("answer") or "")
                    return self._json({"ok": any(ui.answer_choice(pid, ans) for ui in state.all_uis())})
                if p == "/api/reveal":
                    # Open file shown by send_file or reveal in folder. Only that list: prevent opening arbitrary
                    # paths from the UI.
                    from alice.tools.meta import SENT_FILES

                    asked = str(d.get("path", ""))
                    path = next((f for f in SENT_FILES if f == asked), "")  # the list's own entry, not the request's
                    if not path or not Path(path).exists():
                        return self._json({"ok": False, "error": _("file not found")}, 404)
                    try:
                        if d.get("folder"):
                            if sys.platform == "win32":
                                subprocess.Popen(["explorer", "/select,", path])
                            else:
                                subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open",
                                                  str(Path(path).parent)])
                        elif not has_app(path):
                            # no program for it on this computer: the app shows it itself (Preview)
                            return self._json({"ok": False, "no_app": True, "error": _("no program on this computer opens this file")})
                        elif sys.platform == "win32":
                            os.startfile(path)  # type: ignore[attr-defined]
                        else:
                            subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", path])
                    except OSError as e:
                        return self._json({"ok": False, "error": str(e)}, 500)
                    return self._json({"ok": True})
                if p == "/api/open":
                    url = str(d.get("url", ""))
                    if url.startswith(("http://", "https://")):
                        import webbrowser

                        webbrowser.open(url)
                        return self._json({"ok": True})
                    return self._json({"ok": False}, 400)
                if p == "/api/project/template/delete":
                    from alice.team import delete_template
                    from alice.tools.base import ToolError

                    try:
                        delete_template(str(d.get("name", "")))
                    except ToolError as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                    return self._json({"ok": True})
                if p in ("/api/project/create", "/api/project/action"):
                    from alice.tools.base import ToolError

                    try:
                        if p == "/api/project/create":
                            pid = state.create_project(d)
                            return self._json({"ok": True, "id": pid})
                        pid = str(d.get("id", ""))
                        agent = d.get("agent") if isinstance(d.get("agent"), dict) else None
                        name = str(d.get("name", ""))
                        note = state.project_action(pid, str(d.get("action", "")),
                                                    name if d.get("action") == "answer" else name.lower(),
                                                    str(d.get("text", "")), agent, d.get("files"))
                    except ToolError as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                    team = state._teams().get(pid)
                    return self._json({"ok": True, "note": note, "team": team.snapshot() if team else None})
                if p == "/api/live/mode":  # ALICE Live: its own chat's execution mode (#1538, #1546)
                    from alice.app import live

                    try:
                        return self._json({"ok": True, **live.set_live_mode(state, str(d.get("mode") or ""))})
                    except live.LiveModeError as e:
                        return self._json({"ok": False, "error": e.reason, **live.live_state(state)}, 400)
                if p.startswith("/api/live/voice/"):  # the bar's microphone, straight to the live voice model
                    if not self._this_computer():
                        return self._json({"ok": False, "error": "local only"}, 403)
                    if p == "/api/live/voice/end":  # after a long sentence the early connection may be gone
                        from alice.app import live

                        live.spoken(state)
                    return self._json(state.live_voice_action(p.rsplit("/", 1)[1], d))
                if p == "/api/live/insert":  # the bar's answer, typed into the field the user is in
                    from alice.app import live
                    from alice.tools.base import ToolError

                    if not self._this_computer():
                        return self._json({"ok": False, "error": "local only"}, 403)
                    try:
                        live.insert(state, str(d.get("text") or ""))
                        return self._json({"ok": True})
                    except ToolError as e:
                        return self._json({"ok": False, "error": str(e)}, 409)
                if p == "/api/live/guide":  # Next and Stop of the step-by-step guide in the bar
                    from alice.app import live

                    return self._json({"ok": live.guide_control(state.live, str(d.get("action") or ""))})
                if p == "/api/live/prewarm":  # the bar started listening: get Live ready while the user talks (#1555)
                    from alice.app import live

                    live.prewarm(state)
                    return self._json({"ok": True})
                if p == "/api/live/listening":  # the user speaks to a Live that works: no input meanwhile (#1582)
                    from alice.app import live

                    live.listening(state, bool(d.get("on")), bool(d.get("words")))
                    return self._json({"ok": True})
                if p == "/api/live/partial":  # what was said so far, while the user still talks (#1555)
                    import base64

                    from alice.app import live
                    from alice.voice.stt import STTError

                    if not live.stream_on(state.cfg):
                        return self._json({"ok": False, "error": "streaming is off"}, 409)
                    try:
                        data = base64.b64decode(str(d.get("audio", "")))
                        ext = "ogg" if "ogg" in str(d.get("mime", "")) else "webm"
                        return self._json({"ok": True, "text": live.partial(state, data, f"speech.{ext}")})
                    except (STTError, ValueError) as e:
                        return self._json({"ok": False, "error": str(e)}, 502)
                if p == "/api/live/pause":  # the user went quiet: is what they said a whole command? (#1595)
                    import base64

                    from alice.app import live
                    from alice.voice.stt import STTError

                    if not live.early_ms(state.cfg):
                        return self._json({"ok": False, "error": "the recording is transcribed once, when it ends"}, 409)
                    try:
                        data = base64.b64decode(str(d.get("audio", "")))
                        ext = "ogg" if "ogg" in str(d.get("mime", "")) else "webm"
                        return self._json({"ok": True, **live.pause(state, data, f"speech.{ext}")})
                    except (STTError, ValueError) as e:
                        return self._json({"ok": False, "error": str(e)}, 502)
                if p == "/api/live/attach":  # ALICE Live: the window in front (#1558), its selection or an area (#1588)
                    from alice.app import live_attach

                    if not self._this_computer():
                        return self._json({"ok": False, "error": "local only"}, 403)  # this computer's own screen
                    try:
                        if d.get("part") == "area":
                            got = live_attach.area(state.cfg)
                            return self._json({"ok": True, **got} if got else {"ok": True, "cancelled": True})
                        return self._json({"ok": True, **live_attach.capture(state.cfg, whole=d.get("whole") is True)})
                    except live_attach.AttachError as e:
                        return self._json({"ok": False, "error": str(e)}, 409)
                if p == "/api/live/privacy":  # the user read the panel: the bar doesn't open it by itself again
                    from alice.app import live

                    live.privacy_seen(state.cfg)
                    return self._json({"ok": True})
                if p == "/api/live/theme":  # light, dark or the system's, as chosen in ALICE's window: the bar follows it
                    from alice.app import live

                    return self._json({"ok": live.set_theme(state, str(d.get("theme") or ""))})
                if p == "/api/live/confirm":  # ALICE Live: ask before each step, on or off (#1560)
                    from alice.app import live

                    return self._json({"ok": True, **live.set_confirm_each(state, bool(d.get("on")))})
                if p == "/api/live/engine":  # ALICE Live: the one live model, on or off (#1590)
                    from alice.app import live

                    return self._json(live.set_engine(state, bool(d.get("on"))))
                if p == "/api/live/open":  # the sidebar's Live button: the bar's window on this computer
                    from alice.app import live

                    if not self._this_computer():
                        return self._json({"ok": False, "error": "local only"}, 403)  # never a window from elsewhere
                    port = self.server.server_address[1]
                    live.launch(f"http://127.0.0.1:{port}/live?t={state.token}")
                    from alice.hud.companion import ALICE

                    ALICE.warm(state.cfg)  # her pointer is on the screen as long as the bar is
                    return self._json({"ok": True})
                if p == "/api/mode":
                    mode = d.get("mode")
                    if mode not in MODES:
                        return self._json({"ok": False}, 400)
                    state.set_mode(mode, sid)
                    state.publish_status(sid)
                    return self._json({"ok": True, **state.status(sid)})
                # Switching chats does not stop running work: that chat continues in background (see Chat).
                if p == "/api/clear":  # /clear: the chat it was typed in is emptied in place (sid: the phone's chat)
                    r = state.clear_session(str(d.get("sid") or ""))
                    if not r["ok"]:
                        return self._json(r, 409)
                    return self._json({**r, **state.status(sid)})
                if p == "/api/new":
                    if d.get("detached"):  # phone: new chat should not change the PC screen
                        new = sess.new_session_id()  # it starts with the default model and mode (#1207, #1213)
                        return self._json({"ok": True, **state.status(new), "sid": new})
                    with state._chats_lock:  # another tab may open a chat right after
                        err = state.new_session(sid)
                        shown = sid if err else state.sid
                    return self._json({"ok": not err, "error": err, **state.status(shown)}, 409 if err else 200)
                if p in ("/api/kasa/care/undo", "/api/kasa/care/run"):
                    from alice import kasa, kasa_care

                    if not kasa.enabled(state.cfg):
                        return self._json({"ok": False, "error": _("Memory is off")}, 409)
                    if p.endswith("/undo"):
                        r = kasa_care.undo(str(d.get("id") or ""))
                    else:  # "Tidy now": in the background, the page is told when it ends
                        def care() -> None:
                            try:
                                kasa_care.run(state.cfg, force=True)
                            finally:
                                state.bus.publish({"type": "kasa"})

                        threading.Thread(target=care, name="kasa-care-now", daemon=True).start()
                        r = {"ok": True, "started": True}
                    if r.get("ok") and p.endswith("/undo"):  # a run tells the page itself when it ends
                        state.bus.publish({"type": "kasa"})
                    return self._json(r, 200 if r.get("ok") else 400)
                if p == "/api/kasa/asked":  # very many notes are about to be deleted at once: may they?
                    from alice.sync import memory as mem
                    from alice.sync import pc as pcsync

                    if type(d.get("keep")) is not bool or not mem.answer(alice_home() / "sync", str(d.get("id") or ""), d["keep"]):
                        return self._json({"ok": False, "error": _("Something changed meanwhile. Look again.")}, 409)
                    pcsync.hurry()
                    return self._json({"ok": True})
                if p in ("/api/kasa/rename", "/api/kasa/delete"):
                    from alice import kasa

                    if not kasa.enabled(state.cfg):
                        return self._json({"ok": False, "error": _("Memory is off")}, 409)
                    try:
                        if p.endswith("/rename"):
                            r = kasa.rename_note(str(d.get("path") or ""), str(d.get("to") or ""))
                        else:
                            r = kasa.delete_note(str(d.get("path") or ""))
                    except FileNotFoundError:
                        return self._json({"ok": False, "error": _("No such note")}, 404)
                    except (ValueError, OSError) as e:
                        return self._json({"ok": False, "error": str(e)[:400]}, 400)
                    state.bus.publish({"type": "kasa"})
                    return self._json({"ok": True, **r})
                if p == "/api/kasa/save":
                    from alice import kasa

                    if not kasa.enabled(state.cfg):
                        return self._json({"ok": False, "error": _("Memory is off")}, 409)
                    sha = d.get("sha256")
                    try:
                        r = kasa.save_note(str(d.get("path") or ""), str(d.get("content") or ""),
                                           None if sha is None else str(sha))
                    except (ValueError, RuntimeError) as e:
                        return self._json({"ok": False, "error": str(e)[:400]}, 400)
                    if r.get("status") == "conflict":
                        return self._json({"ok": False, "conflict": True,
                                           "error": _("The note changed since you opened it")}, 409)
                    state.bus.publish({"type": "kasa"})
                    return self._json({"ok": True, **r})
                if p == "/api/main":
                    # Everything: make this chat the main one (the app's own choice when the old one is gone)
                    from alice import work

                    main = str(d.get("id") or "").strip()
                    if not main:
                        return self._json({"ok": False, "error": _("a chat ID is required")}, 400)
                    work.set_main(main)
                    return self._json({"ok": True, **state.status(sid)})
                if p == "/api/resume":
                    sid = str(d.get("id") or "").strip()
                    if not sid:  # empty ID opened the latest chat (sess.load("")): not the requested chat
                        return self._json({"ok": False, "error": _("a chat ID is required")}, 400)
                    if d.get("detached"):  # phone: open chat without switching the PC's foreground chat
                        hist = state.history_for(sid)
                        found = bool(hist) or state.find_chat(sid) is not None
                        return self._json({"ok": found, "sid": sid, "history": hist,
                                           "error": None if found else _("chat not found"), **state.status(sid)})
                    ok = state.resume(sid)
                    return self._json({"ok": ok, "error": None if ok else _("could not open the chat (too much work in the "
                                       "background, or the chat was not found)"),
                                       "history": state.history_for(sid if ok else ""),
                                       **state.status(sid if ok else "")})
                if p == "/api/dirs/mkdir":
                    from alice.app import folders

                    out = folders.make_dir(str(d.get("parent", "")), str(d.get("name", "")))
                    return self._json(out, 200 if out["ok"] else 400)
                if p in ("/api/cwd", "/api/compact", "/api/rewind", "/api/changes/revert", "/api/github/open"):
                    with state.at(sid, keep=True) as chat:
                        if chat.busy:
                            return self._json({"ok": False, "error": _("stop the current job first")}, 409)
                        if closed := state.read_only(chat.sid):
                            return self._json({"ok": False, "error": closed}, 409)
                        return self._change_chat(p, d, chat, sid)
                if p == "/api/watches/stop":
                    return self._json(state.watches.end(str(d.get("sid") or ""), d.get("id")))
                if p.startswith("/api/workflows/"):
                    return self._json(*state.workflows_action(p, d))
                if p == "/api/tools/switch":
                    return self._json(*state.tools_switch(d))
                if p in ("/api/mcp/add", "/api/mcp/remove", "/api/mcp/signin"):
                    try:
                        do = {"add": state.mcp_add, "remove": state.mcp_remove, "signin": state.mcp_signin}[p.rpartition("/")[2]]
                        return self._json(*do(d))
                    except ValueError as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                if p.startswith(("/api/subagents/", "/api/agents/", "/api/skills/")):
                    with state.at(sid, keep=True) as chat:
                        return self._json(*state.subagents_action(p, d, chat))
                if p.startswith("/api/prs/"):
                    # PR panel: watch / unwatch, behavior flags, rerun failed CI.
                    from alice import prwatch
                    from alice.tools.base import ToolError
                    from alice.tools.github import names_repo

                    repo, number = str(d.get("repo", "")), int_field(d, "number")
                    if not names_repo(repo) or not number or number < 0:  # both become part of GitHub's address
                        return self._json({"ok": False, "error": _("repo and number are required")}, 400)
                    try:
                        if p == "/api/prs/watch":
                            local = ""
                            try:
                                from alice.tools.github import origin_repo, repo_root

                                with state.at(sid) as chat:
                                    if origin_repo(chat.ctx.cwd) == repo:
                                        local = str(repo_root(chat.ctx.cwd))
                            except ToolError:
                                pass  # not a git repository: no local path
                            note = prwatch.watch(repo, number, local, session=sid or state.sid)
                        elif p == "/api/prs/unwatch":
                            note = prwatch.unwatch(repo, number)
                        elif p == "/api/prs/flag":
                            if str(d.get("flag")) == "auto_merge" and d.get("value") and not d.get("confirmed"):
                                return self._json({"ok": False, "error": _("auto-merge needs confirmation")}, 400)
                            if not prwatch.set_flag(repo, number, str(d.get("flag", "")), bool(d.get("value"))):
                                return self._json({"ok": False, "error": _("not watched, or unknown setting")}, 404)
                            note = _("saved")
                        elif p == "/api/prs/rerun":
                            from alice.tools.github import GitHubAPI, github_token, rerun_failed

                            api = GitHubAPI(github_token(state.cfg))
                            sha = api.get(f"/repos/{repo}/pulls/{number}")["head"]["sha"]
                            done = rerun_failed(api, repo, sha)
                            note = _("restarted: {jobs}", jobs=", ".join(done)) if done else _("no failed jobs")
                        else:
                            return self._json({"ok": False, "error": _("unknown action")}, 404)
                    except ToolError as e:
                        return self._json({"ok": False, "error": str(e)[:200]})
                    prwatch._live_cache.pop(f"{repo}#{number}", None)
                    return self._json({"ok": True, "note": note})
                if p == "/api/browser/input":
                    # Built-in browser in panel: user takes over control by clicking and typing on the image.
                    from alice.app.builtin_browser import BrowserError

                    bb = state.builtin_browser()
                    kind = str(d.get("type", ""))
                    try:
                        if kind == "start":
                            bb.start()
                        elif kind == "click":
                            bb.click(float(d["x"]), float(d["y"]), str(d.get("button") or "left"), int(d.get("count") or 1))
                        elif kind == "scroll":
                            bb.scroll(float(d.get("x", 0)), float(d.get("y", 0)), float(d.get("dy", 0)))
                        elif kind == "text":
                            bb.type_text(str(d.get("text", ""))[:5000])
                        elif kind == "key":
                            bb.key(str(d.get("key", "")), int(d.get("modifiers") or 0))
                        elif kind == "navigate":
                            bb.navigate(str(d.get("url", "")))
                        elif kind in ("back", "forward", "reload"):
                            bb.history(kind)
                        elif kind == "tab":
                            bb.select(str(d.get("id", "")))
                        elif kind == "new_tab":
                            bb.new_tab(str(d.get("url") or "about:blank"))
                        elif kind == "close_tab":
                            bb.close_tab(str(d.get("id", "")))
                        else:
                            return self._json({"ok": False, "error": _("unknown action")}, 400)
                    except (BrowserError, OSError, KeyError, ValueError, TypeError) as e:  # TypeError: "x": null
                        return self._json({"ok": False, "error": str(e)[:200]})
                    return self._json({"ok": True})
                if p in ("/api/git/branches", "/api/git/switch"):
                    from alice.tools.base import ToolError
                    from alice.tools.github import github_token, list_branches, switch_branch

                    try:
                        with state.at(sid) as chat:
                            cwd, busy, of = chat.ctx.cwd, chat.busy, chat.sid
                        if p == "/api/git/branches":
                            return self._json({"ok": True, "branches": list_branches(
                                cwd, fetch=True, token=github_token(state.cfg))[:60]})
                        if busy or state.chat.busy or state.running():
                            # Background chats might read/write the same repo: don't switch branch under them.
                            return self._json({"ok": False, "error": _("the branch can't be switched while ALICE is working; "
                                                 "let jobs finish, background ones included, or stop them")}, 409)
                        if closed := state.read_only(of):
                            return self._json({"ok": False, "error": closed}, 409)
                        note = switch_branch(cwd, str(d.get("branch", "")), bool(d.get("create")),
                                             github_token(state.cfg))
                    except ToolError as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                    state.publish_status(sid)
                    return self._json({"ok": True, "note": note, **state.status(sid)})
                if p == "/api/session/move":  # to the account's cloud or back (alice/app/chat_move.py)
                    from alice.app import chat_move

                    status, answer = chat_move.run(state, d)
                    return self._json(answer, status)
                if p == "/api/session/delete":
                    gone = str(d.get("id", ""))
                    live = state.find_chat(gone)
                    # Running chat (background or foreground: deletable from phone) would re-save itself on finish.
                    if live is not None and live.busy:
                        return self._json({"ok": False, "error": _("this chat is running in the background; let it finish first")}, 409)
                    return self._json(state.delete_session(gone))
                if p == "/api/channel":
                    # scenes: a chat with a name, a purpose and a colour. No id: a new chat becomes the channel
                    # (and the foreground chat); "remove": the channel turns back into a plain chat.
                    shown, sid = sid, str(d.get("id") or "")
                    if not sid:
                        with state._chats_lock:
                            err = state.new_session(shown)
                            sid = state.sid
                        if err:
                            return self._json({"ok": False, "error": err}, 409)
                    elif sid != state.chat.sid and not any(f.stem == sid for f in sess.sessions_dir().glob("*.json")):
                        return self._json({"ok": False, "error": _("no such chat")}, 404)
                    if d.get("remove"):
                        row = sess.set_meta(sid, channel=None)
                    else:
                        name = str(d.get("name", "")).strip().lstrip("#").strip()[:80]
                        if not name:
                            return self._json({"ok": False, "error": _("a scene needs a name")}, 400)
                        tint = str(d.get("tint") or "")
                        row = sess.set_meta(sid, title=name, channel={"purpose": str(d.get("purpose") or "").strip()[:2000],
                                                                     "tint": tint if tint.isalpha() and len(tint) < 16 else ""})
                    for c in [state.chat, *state.background.values()]:
                        if c.sid == sid:
                            c.apply_channel()
                            c.save()  # a new channel is listed before its first message
                    return self._json({"ok": True, "id": sid, **row, **state.status(shown if d.get("id") else sid)})
                if p in ("/api/session/rename", "/api/session/pin"):
                    sid = str(d.get("id", ""))
                    root = os.path.normpath(sess.sessions_dir())
                    fpath = os.path.normpath(os.path.join(root, f"{sid}.json"))
                    if not sid or not fpath.startswith(root + os.sep) or os.path.dirname(fpath) != root \
                            or not os.path.exists(fpath):
                        return self._json({"ok": False, "error": _("no such chat")}, 404)
                    if p == "/api/session/rename":
                        row = sess.set_meta(sid, title=str(d.get("title", "")).strip()[:120])
                    else:
                        row = sess.set_meta(sid, pinned=bool(d.get("pinned")))
                    return self._json({"ok": True, **row})
                if p == "/api/ultracode":
                    state.set_ultracode(bool(d.get("on")), sid)
                    state.publish_status(sid)
                    return self._json({"ok": True, **state.status(sid)})
                if p == "/api/thinking":
                    from alice.providers import thinking

                    level = str(d.get("level", ""))
                    if level == "ultracode":  # an interface that was loaded before it became a switch
                        state.set_ultracode(True, sid)
                        state.publish_status(sid)
                        return self._json({"ok": True, **state.status(sid)})
                    mode, effort = d.get("mode"), d.get("effort")  # the two menus send one axis at a time
                    if level and not thinking.valid(level) or mode is not None and mode not in (
                            "default", *thinking.MODES) or effort is not None and effort not in (
                            "default", *thinking.EFFORTS):
                        return self._json({"ok": False, "error": _("level: {levels}", levels=" | ".join(
                            thinking.LEVELS))}, 400)
                    # The chat the page shows (not the default for new chats: that is [thinking] brain).
                    for c in state.setting_chats(sid):
                        if level:
                            value = level
                            if level in thinking.EFFORTS:
                                # A single-axis menu (phone app) picked an effort: see thinking.chosen.
                                from alice.providers import reasoning_caps

                                ref = c.router.model_for("brain")
                                if ref:
                                    value = thinking.chosen(reasoning_caps.caps(c.router, ref), level)
                        else:
                            m0, e0 = thinking.split(c.router.thinking_level("brain"))
                            value = thinking.join(str(mode) if mode is not None else m0,
                                                  str(effort) if effort is not None else e0)
                        c.router.thinking_overrides["brain"] = value
                        state.keep_pick(c)
                    state.publish_status(sid)
                    return self._json({"ok": True, **state.status(sid)})
                if p == "/api/thinking/detect":
                    # "Detect again" (#1227): forget what was detected, seen or rejected, and look at the model again.
                    state.detect_thinking_again(sid)
                    state.publish_status(sid)
                    return self._json({"ok": True, **state.status(sid)})
                if p == "/api/thinking/style":
                    err = state.set_thinking_style(str(d.get("style") or ""), sid)
                    if err:
                        return self._json({"ok": False, "error": err}, 400)
                    state.publish_status(sid)
                    return self._json({"ok": True, **state.status(sid)})
                if p == "/api/model/settings":
                    # "Set by hand" (#1227): thinking style, context window, tools, vision of the chat's model
                    changes = d.get("settings")
                    if not isinstance(changes, dict):
                        return self._json({"ok": False, "error": _("no settings")}, 400)
                    err = state.set_model_settings(changes, sid)
                    if err:
                        return self._json({"ok": False, "error": err}, 400)
                    state.publish_status(sid)
                    return self._json({"ok": True, **state.status(sid)})
                if p == "/api/models/order":
                    # Settings → Models: the order a job tries its models in; no refs = back to ALICE's own
                    refs = d.get("refs")
                    if refs is not None and (not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs)):
                        return self._json({"ok": False, "error": _("unknown model or provider")}, 400)
                    try:
                        state.router.set_order(str(d.get("role") or ""), refs)
                    except (ValueError, OSError) as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                    return self._json({"ok": True, "orders": state.router.orders()})
                if p == "/api/models/hide":
                    from alice.config import set_config_value

                    name, hide = str(d.get("name", "")).strip(), bool(d.get("hidden", True))
                    if not name or name.partition(":")[0] not in state.router.providers_cfg:
                        return self._json({"ok": False, "error": _("unknown model or provider")}, 400)
                    set_config_value("agent", "hidden_models", state.router.set_hidden(name, hide))
                    return self._json({"ok": True, **state.status(sid)})
                if p == "/api/model":
                    role, ref = str(d.get("role", "")), str(d.get("ref", ""))
                    if ref != "reset":
                        try:
                            parse_ref(ref)
                        except ValueError as e:
                            return self._json({"ok": False, "error": str(e)}, 400)
                    # Settings → ALICE → Models → Default model: new chats only (#1213)
                    if role == "brain" and d.get("default"):
                        state.set_default_model(ref)
                        state.publish_status()
                        return self._json({"ok": True})
                    if role == "brain":
                        # The chat's own model (the chat the page shows): other chats and the default keep theirs.
                        pending = False
                        for c in state.setting_chats(sid):
                            if ref != "reset" and c.busy and c.ctx.state.get("report_to"):
                                # a running task: the pick waits for its turn to end (#1398)
                                state.request_model(c, [ref])
                                pending = c.pending_model is not None
                                continue
                            if ref == "reset":
                                c.router.role_overrides.pop(role, None)
                                c.pending_model = None  # a pick that waited for the turn's end put the model back
                            else:
                                c.router.role_overrides[role] = [ref]
                            state.keep_pick(c)
                        state.publish_status(sid)
                        return self._json({"ok": True, "pending": pending})
                    # The other jobs (quick tasks, voice, images) have one model for the whole app, kept in config.
                    for r in [c.router for c in [state.chat, *state.background.values()]] + [state.router]:
                        if ref == "reset":
                            r.role_overrides.pop(role, None)
                        else:
                            r.role_overrides[role] = [ref]
                    if key := pin_key(role):
                        from alice.config import set_config_value

                        pin = "" if ref == "reset" else ref
                        state.cfg.data.setdefault("agent", {})[key] = pin
                        try:
                            set_config_value("agent", key, pin)  # persist across restarts
                        except OSError:
                            pass  # pinned for this run only
                    state.publish_status()
                    return self._json({"ok": True})
            except BadRequest as e:
                return self._json({"ok": False, "error": str(e)}, e.code)
            except sess.ChatClosed as e:
                return self._json({"ok": False, "error": str(e)}, 503)
            except Exception as e:  # noqa: BLE001
                log_error()
                return self._json({"ok": False, "error": str(e)}, 500)
            return self._send(404, b"not found", "text/plain")

    return Handler


class QuietHTTPServer(LocalThreadingHTTPServer):
    """Browser/phone closing the connection itself (tab closed, page refreshed, network changed) is not an error.
    The default server dumped a 20-line traceback to core log on each one (65 times a day): real errors
    were lost in between."""

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class UnixHTTPServer(QuietHTTPServer):
    """The app on a Unix socket instead of a port, for the web (alice/account/web.py): only who may open the socket's
    folder reaches it, and nothing listens on the network."""

    address_family = getattr(socket, "AF_UNIX", socket.AF_INET)  # Python on Windows has none; nothing runs this there

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", 0

    def get_request(self) -> tuple[Any, Any]:
        return super().get_request()[0], ("unix", 0)  # a Unix client has no address, and the handler asks for one


class AppServer:
    def __init__(self, state: AppState, port: int = 0, host: str = "127.0.0.1", owns_state: bool = True,
                 path: str = ""):
        """path: a Unix socket to listen on instead of host and port."""
        self.state = state
        self.owns_state = owns_state  # in core, quick bar/phone share state: shutdown is owner's responsibility
        self.httpd = UnixHTTPServer(path, make_handler(state)) if path else \
            QuietHTTPServer((host, port), make_handler(state))
        self.httpd.daemon_threads = True
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="alice-http")

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/?t={self.state.token}"

    def start(self) -> "AppServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        if self.owns_state:
            self.state.shutdown()
        self.httpd.shutdown()
        self.httpd.server_close()

