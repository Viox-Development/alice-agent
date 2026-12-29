"""What ALICE tells her person's browsers when none of her pages is in front (place "web").

There is no desktop here to show a notification on, and nothing in her container could reach a browser. So she only
writes {"type": "push", ...} to her own event stream; the account server, which reads that stream, encrypts it and sends
it on (alice/account/push.py). What it says is what the Android app shows (EventService.java): a question, a finished
answer, a call, a warning. Other news gives its title alone, because it shows on a locked screen."""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from alice.app.reply_notify import Presence, preview
from alice.i18n import _

REPEAT = 600.0  # s: the same words are not sent again within this
KEEP = 60.0  # s: what nobody was there to pass on waits this long. An ALICE that was started for a planned task can be done
# with it before the account server listens (push.py looks every two seconds)


def push(title: str, body: str = "", tag: str = "alice", go: str = "", now: bool = False) -> dict[str, Any]:
    return {"type": "push", "title": title, "body": body, "tag": tag, "go": go, "now": now}  # type first: push.py looks


def from_event(ev: dict[str, Any]) -> dict[str, Any] | None:
    """What a page's event says to somebody who isn't looking, or None."""
    kind, sid = ev.get("type"), str(ev.get("sid") or "")
    chat = f"chat:{sid}" if sid else ""
    if kind == "permission":
        send = ev.get("risk") == "send"
        what = (_("I'm going to send this:") if send else _("I want to run this command:") if ev.get("name") == "run_command"
                else _("I want to do this:"))
        return push(_("ALICE is about to send something") if send else _("ALICE is asking for permission"),
                    f"{what} {ev.get('summary') or ''}", f"perm-{ev.get('id')}", chat, True)
    if kind == "ask_choice":
        return push(_("ALICE has a question"), str(ev.get("question") or ""), f"perm-{ev.get('id')}", chat, True)
    if kind == "reply_done":
        return push(str(ev.get("title") or "ALICE"), str(ev.get("text") or ""), f"reply-{sid}", chat)
    if kind == "call":
        return push(_("ALICE is calling"), str(ev.get("reason") or ev.get("text") or ""), "call", "call", True)
    if kind == "call_end" and ev.get("reason") == "missed":
        return push(_("Missed call: ") + str(ev.get("text") or "ALICE"), "", "call")
    if kind == "project_note" and ev.get("kind") == "ask":
        return push(_("A project has a question"), str(ev.get("title") or ""), f"proj-{ev.get('id')}", "focus")
    return None


def from_notification(n: Any) -> dict[str, Any] | None:
    """The core's own news (alice/core/notify.py), after its mode and quiet hours let it through."""
    if not n.spoken or "flight" in (n.kind, n.topic):
        return None  # a finished answer comes as reply_done
    whole = n.severity in ("warn", "critical") or n.kind == "task"
    what = push(n.title, preview(n.body) if whole else "", "", "focus" if n.kind == "task" else "")
    return {**what, "asked": True} if n.asked else what


class WebNotify:
    def __init__(self, bus: Any, presence: Presence, clock: Callable[[], float] = time.monotonic):
        self.bus, self.presence, self.clock = bus, presence, clock
        self._said: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()
        self._listeners = 0  # of the account server's
        self._kept: deque[tuple[float, dict[str, Any]]] = deque(maxlen=20)

    def start(self) -> WebNotify:
        from alice.core import notify

        notify.WEB = lambda n: self.tell(from_notification(n))
        events = self.bus.subscribe()
        threading.Thread(target=self._run, args=(events,), daemon=True, name="alice-web-notify").start()
        return self

    def _run(self, events: queue.Queue) -> None:
        while True:
            try:
                if events.behind and events.empty():  # the bus let go of it: listen again
                    events = self.bus.subscribe()
                self.tell(from_event(events.get()))
            except Exception:  # noqa: BLE001 - an event that can't be told is still on the page
                continue

    def tell(self, what: dict[str, Any] | None) -> bool:
        if what is None or (self.presence.looking() and not what.get("asked")):  # no page shows a reminder
            return False
        what["body"] = preview(what["body"]) if what["now"] else what["body"]
        same, now = (what["title"], what["body"]), self.clock()
        with self._lock:
            if not what["now"] and now - self._said.get(same, -REPEAT) < REPEAT:
                return False
            self._said = {k: at for k, at in self._said.items() if now - at < REPEAT}
            self._said[same] = now
            what["tag"] = what["tag"] or f"news-{int(time.time())}"
            if not self._listeners:
                self._kept.append((now, what))
            self.bus.publish(what)
        return True

    @contextmanager
    def listen(self) -> Iterator[queue.Queue]:
        """The events for the account server, which passes notifications on: first what was said while it wasn't there."""
        with self._lock:
            events, now = self.bus.subscribe(), self.clock()
            for at, what in self._kept:
                if now - at < KEEP:
                    events.put_nowait(what)
            self._kept.clear()
            self._listeners += 1
        try:
            yield events
        finally:
            with self._lock:
                self._listeners -= 1
            self.bus.unsubscribe(events)
