"""The app's side of the monitor tool's watches (#1968): they go on after a restart, and a problem that one reports reaches
the user as a notification when no ALICE page is in front. Progress only goes to the chat."""

from __future__ import annotations

import logging
from pathlib import PurePath
from typing import Any

from alice.i18n import _
from alice.tools import monitor
from alice.watch_rules import PROBLEM, Event

log = logging.getLogger(__name__)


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


class Watches:
    def __init__(self, state: Any):
        self.state = state
        self._off: Any = None

    def start(self) -> None:
        """When the real app starts, not in tests: nothing may go on there that an earlier test left behind."""
        self._off = monitor.observe(self.reported)
        monitor.resume_saved(self.state.cfg, self.state.deliver, self.state._gone)

    def stop(self) -> None:
        monitor.pause_all()
        if self._off is not None:
            self._off()
            self._off = None

    def view(self, sid: str) -> dict[str, Any]:
        """What the card in the chat shows."""
        return {"watches": [{"id": w.id, "kind": w.kind, "name": name(w.kind, w.target), "target": w.target[:300], "state": _state(w),
                             "said": said(w.trouble) if w.trouble else "", "last": (w.trouble.line if w.trouble and w.trouble.line else w.last_line)[:200], "last_at": w.last_at,
                             "ends": w.deadline} for w in monitor.running(sid or self.state.sid)]}

    def end(self, sid: str, wid: Any) -> dict[str, Any]:
        """The card's stop button. The job itself goes on."""
        w = next((w for w in monitor.running(sid or self.state.sid) if str(w.id) == str(wid)), None)
        if w is None:
            return {"ok": False, "error": _("This watch is over already.")}
        monitor.stop_watch(w)
        return {"ok": True}

    def reported(self, r: monitor.Report) -> None:
        if r.level != PROBLEM or not r.sid:
            return
        what = next((": ".join(t for t in (said(e), e.line) if t) for e in r.events if e.level == PROBLEM), "")
        self.state.reply_notify.problem(sid=r.sid, title=_("Problem: {name}", name=name(r.kind, r.target)), text=what)
