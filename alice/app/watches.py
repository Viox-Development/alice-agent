"""The app's side of the monitor tool's watches (#1968): they go on after a restart, and a problem that one reports reaches
the user as a notification when no ALICE page is in front. Progress only goes to the chat."""

from __future__ import annotations

import logging
import threading
from pathlib import PurePath
from types import SimpleNamespace
from typing import Any

from alice import hooks, state_file
from alice.i18n import _
from alice.tools import monitor
from alice.watch_rules import PROBLEM, Event

log = logging.getLogger(__name__)
AGAIN = 30.0  # s until the next try when the file of the saved watches can't be opened


def name(kind: str, target: str) -> str:
    """What is watched, in a few words."""
    if kind == "file":
        return PurePath(target.replace("\\", "/")).name
    return _("process {pid}", pid=target) if kind == "process" else target


def said(e: Event) -> str:
    """What happened, in the user's language."""
    return {"quiet": _("No new output for a while"), "number": _("A number stays past its limit"),
             "exit": _("It ended with an error or too early"), "limit": _("The time of the watch is over, the job isn't done"),
             "lost": _("The watch ended when ALICE was restarted"), "command": _("The command of the watch doesn't work"),
             "failed": _("The watch itself failed")}.get(e.code, "")


def _state(w: monitor.Watcher) -> str:
    if w.guard is not None and w.guard.silent:
        return "silent"
    return "problem" if w.trouble else "ok"


def _row(w: monitor.Watcher) -> dict[str, Any]:
    line, at, g = w.last_line, w.last_at, w.guard
    if not at and g is not None and (g.last or g.silent):  # it goes on from before a restart
        line, at = g.last[-1] if g.last else "", g.last_new
    if w.trouble is not None and w.trouble.line:
        line = w.trouble.line
    return {"id": w.id, "name": name(w.kind, w.target), "target": w.target[:300], "state": _state(w), "last": line[:200],
            "said": said(w.trouble) if w.trouble else "", "last_at": at, "ends": w.deadline}


class Watches:
    def __init__(self, state: Any):
        self.state = state
        self._off: Any = None

    def start(self) -> None:
        """When the real app starts, not in tests: nothing may go on there that an earlier test left behind."""
        if self._off is None:
            self._off = [monitor.observe(fn) for fn in (self.reported, self.tell_hooks)]
        self._resume()

    def _resume(self) -> None:
        if self._off is None:
            return  # ALICE closed in the meantime
        try:
            monitor.resume_saved(self.state.cfg, self.state.deliver, self.state._gone)
        except state_file.Closed:
            log.warning("the saved watches can't be read now; trying again")
            again = threading.Timer(AGAIN, self._resume)
            again.daemon = True
            again.start()
        except Exception:  # noqa: BLE001 - a broken watches.json must not keep ALICE from starting
            log.exception("the saved watches could not go on")

    def stop(self) -> None:
        monitor.pause_all()
        if self._off is not None:
            for off in self._off:
                off()
            self._off = None

    def view(self, sid: str) -> dict[str, Any]:
        """What the card in the chat shows."""
        return {"watches": [_row(w) for w in monitor.running(sid or self.state.sid)]}

    def end(self, sid: str, wid: Any) -> dict[str, Any]:
        """The card's stop button. The job itself goes on."""
        w = next((w for w in monitor.running(sid or self.state.sid) if str(w.id) == str(wid)), None)
        if w is None:
            return {"ok": False, "error": _("This watch is over already.")}
        monitor.stop_watch(w)
        return {"ok": True}

    def tell_hooks(self, r: monitor.Report) -> None:
        """An observer of its own: a hook that can't start doesn't cost the user the notification."""
        chat = self.state.find_chat(r.sid) if r.sid else None
        # A chat that isn't open right now has the same hooks: they come from the user's config.
        agent = chat.agent if chat is not None else SimpleNamespace(hooks=hooks.Hooks.from_config(self.state.cfg))
        hooks.watched(r, SimpleNamespace(state={"agent": agent}))

    def reported(self, r: monitor.Report) -> None:
        if r.level != PROBLEM or not r.sid:
            return
        what = next((": ".join(t for t in (said(e), e.line) if t) for e in r.events if e.level == PROBLEM), "")
        self.state.reply_notify.problem(sid=r.sid, title=_("Problem: {name}", name=name(r.kind, r.target)), text=what)
