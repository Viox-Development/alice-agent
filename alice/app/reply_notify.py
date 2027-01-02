"""A notification when ALICE finishes a reply, or a background task finishes (#1018).

You often write to ALICE and switch to something else while she works. When the answer is ready and no ALICE page is
in front, you get a notification:

* Computer: the core's notification channels (the HUD card, or the system toast). It is never read aloud
  (Notification.spoken): the text is already in the chat.
* Phone (the Android app): when you last used ALICE on the phone, or the computer has had no keyboard or mouse input
  for [notify] phone_away_minutes (you are away from it).
* Modes: it goes through the core's mode policy, so game and flight mode mute it and the summary after the game lists
  it (#1016). In quiet hours a reply you wait for still shows (topic "chat" passes the quiet mode); a background
  task's notification waits like the other info ones.

A reply that came quickly notifies nothing ([notify] reply_min_seconds): you were most likely still there. Pages say
whether they are in front with POST /api/focus, so a reply you are watching notifies nothing either. A phone's page often
can't say that it went away: an app that is swiped out ends at once. So when only a phone was in front, the phone is told
all the same, and the app, which knows whether it is open, shows the notification or not.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from alice.i18n import _

FRESH = 75.0  # s: a page in front repeats its report every 30 s; an older one is a window that closed or crashed
PREVIEW = 240  # characters of the reply in the notification


@dataclass
class Settings:
    replies: bool = True
    tasks: bool = True
    reply_min_seconds: float = 10.0
    phone_away_minutes: float = 5.0

    @classmethod
    def from_config(cls, data: dict[str, Any]) -> "Settings":
        n = data.get("notify") or {}

        def num(key: str, default: float) -> float:
            try:
                return max(0.0, float(n.get(key, default)))
            except (TypeError, ValueError):
                return default  # a typo in config.toml must not turn the notification off

        return cls(replies=bool(n.get("replies", True)), tasks=bool(n.get("tasks", True)),
                   reply_min_seconds=num("reply_min_seconds", cls.reply_min_seconds),
                   phone_away_minutes=num("phone_away_minutes", cls.phone_away_minutes))


class Presence:
    """Which ALICE pages are in front. Each page (desktop window, browser tab, phone) has its own id, so a second tab
    going to the background doesn't hide the one you look at."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._front: dict[str, tuple[float, str]] = {}  # page id -> when it last said it is in front, and which client it is
        self.last_client = ""  # "desktop" | "phone": where ALICE was last in front
        self._lock = threading.Lock()

    def report(self, page: str, client: str, focused: bool) -> None:
        page = str(page or client)[:64]
        client = "phone" if client == "phone" else "desktop"
        with self._lock:
            if focused:
                self._front[page] = self.clock(), client
                self.last_client = client
            else:
                self._front.pop(page, None)

    def looking(self) -> bool:
        return bool(self.where())

    def where(self) -> set[str]:
        """The clients ("desktop", "phone") that have a page in front."""
        now = self.clock()
        with self._lock:
            for page, (at, _client) in list(self._front.items()):
                if now - at >= FRESH:
                    del self._front[page]
            return {client for _at, client in self._front.values()}


def preview(text: str) -> str:
    """The reply as one short plain line: markdown marks and code blocks out, whitespace folded."""
    t = re.sub(r"<details>.*?(</details>|$)", " ", text or "", flags=re.S)  # a folded block (#1034): not a preview
    t = re.sub(r"```.*?(```|$)", " ", t, flags=re.S)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)  # links and images: their text
    t = re.sub(r"[*_`#>|]+", "", t)
    t = " ".join(t.split())
    return t if len(t) <= PREVIEW else t[:PREVIEW - 1].rstrip() + "…"


def wanted(s: Settings, *, task: bool, seconds: float, looking: bool) -> bool:
    if looking:
        return False
    if task:
        return s.tasks
    return s.replies and seconds >= s.reply_min_seconds


def phone_wanted(s: Settings, last_client: str, idle: float | None) -> bool:
    if s.phone_away_minutes <= 0:
        return False
    return last_client == "phone" or (idle is not None and idle >= s.phone_away_minutes * 60)


def _idle() -> float | None:
    try:
        from alice.presence import idle_seconds

        return idle_seconds()
    except Exception:  # noqa: BLE001 - unknown idle time only means no "away" guess
        return None


def deliver(n: Any) -> bool:
    """Through the core's notifier when it runs in this process (mode policy, HUD card, muted log); otherwise the mode
    from the core's state file decides and the system toast shows it. False: a mode muted it."""
    from alice.core import notify as nt

    if nt.ACTIVE is not None:
        return nt.ACTIVE.send(n)
    if not allowed(n):
        return False
    nt.desktop_notify(n)
    return True


def allowed(n: Any) -> bool:
    """Does the mode let it through?"""
    from alice.core import notify as nt
    from alice.core.modes import Policy

    if nt.ACTIVE is not None:
        return nt.ACTIVE.policy().allows(n.severity, n.topic)
    try:
        from alice.core.service import read_state

        st = read_state()
        pol = Policy(**st["policy"]) if st.get("running") and isinstance(st.get("policy"), dict) else Policy("normal")
    except Exception:  # noqa: BLE001 - a broken state file: act as in normal mode
        pol = Policy("normal")
    return pol.allows(n.severity, n.topic)


class ReplyNotifier:
    def __init__(self, data: dict[str, Any], publish: Callable[[dict[str, Any]], None],
                 presence: Presence | None = None, idle: Callable[[], float | None] = _idle,
                 send: Callable[[Any], bool] = deliver, may: Callable[[Any], bool] = allowed):
        self.data, self.publish = data, publish
        self.presence = presence or Presence()
        self.idle, self.send, self.may = idle, send, may

    def finished(self, *, sid: str, text: str, seconds: float, task_title: str = "", outcome: str = "done") -> bool:
        """A turn ended. task_title: it was a background task's turn. True if a notification went out."""
        from alice.core.notify import Notification

        s = Settings.from_config(self.data)
        task = bool(task_title)
        where = self.presence.where()
        if not wanted(s, task=task, seconds=seconds, looking="desktop" in where):
            return False
        body = preview(text)
        if task:
            title = (_("Task finished: {title}", title=task_title) if outcome == "done"
                     else _("Task stopped: {title}", title=task_title))
        elif outcome == "done":
            if not body:
                return False  # a reaction with no words: nothing to read
            title = _("ALICE answered")
        else:
            title = _("ALICE stopped before answering")
        n = Notification(title[:120], body, "info", "task" if task else "chat", kind="task" if task else "reply",
                         spoken=False)
        return self._show(n, sid, where, task)

    def problem(self, *, sid: str, title: str, text: str) -> bool:
        """A watch found a problem in a job that runs in the background (alice/app/watches.py)."""
        from alice.core.notify import Notification

        where = self.presence.where()
        if not wanted(Settings.from_config(self.data), task=True, seconds=0, looking="desktop" in where):
            return False
        text = " ".join(text.split())[:PREVIEW]  # a line of a log: its marks are no markdown
        return self._show(Notification(title[:120], text, "warn", "task", kind="task", spoken=False), sid, where, True)

    def news(self, *, sid: str, title: str, text: str, severity: str = "info") -> bool:
        """What the user asked to be told (a wake, alice/core/wakes.py): also while they look at ALICE, since no chat says it, and
        whatever the mode, like a reminder. One that must not come during a game or at night says so itself."""
        from alice.core.notify import Notification

        text = " ".join(text.split())[:PREVIEW]
        return self._show(Notification(title[:120], text, severity, "task", kind="task", spoken=False, asked=True), sid, set(), True)

    def _show(self, n: Any, sid: str, where: set[str], task: bool) -> bool:
        if where:  # a phone has the page open, or closed it a moment ago: the app knows which
            if not self.may(n):
                return False
        elif not self.send(n):
            return False  # muted by the mode: the core logged it for the summary after the game
        self.publish({"type": "reply_done", "sid": sid, "title": n.title, "text": n.body, "task": task,
                      "phone": phone_wanted(Settings.from_config(self.data), self.presence.last_client, self.idle())})
        return True
