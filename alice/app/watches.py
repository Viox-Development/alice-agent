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
    """What happened, in the user's language. The line of the log itself stays as it is."""
    words = {"quiet": _("No new output for a while"), "number": _("A number stays past its limit"),
             "exit": _("It ended with an error or too early"), "limit": _("The time of the watch is over, the job isn't done"),
             "lost": _("The watch ended when ALICE was restarted"), "command": _("The command of the watch doesn't work"),
             "failed": _("The watch itself failed")}.get(e.code, "")
    return ": ".join(t for t in (words, e.line) if t)


class Watches:
    def __init__(self, state: Any):
        self.state = state
        self._off: Any = None

    def start(self) -> None:
        """When the real app starts, not in tests: nothing may go on there that an earlier test left behind."""
        if self._off is None:
            self._off = monitor.observe(self.reported)
        monitor.resume_saved(self.state.cfg, self.state.deliver, self.state._gone)

    def stop(self) -> None:
        monitor.pause_all()
        if self._off is not None:
            self._off()
            self._off = None

    def reported(self, r: monitor.Report) -> None:
        if r.level != PROBLEM or not r.sid:
            return
        what = next((said(e) for e in r.events if e.level == PROBLEM), "")
        self.state.reply_notify.problem(sid=r.sid, title=_("Problem: {name}", name=name(r.kind, r.target)), text=what)
