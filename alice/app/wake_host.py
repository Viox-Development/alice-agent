"""The app's side of the wakes (alice/core/wakes.py, #1970): what happens in its chats goes in, and what a wake does goes to
a chat, a task or a notification."""

from __future__ import annotations

from typing import Any

from alice import happened
from alice.core.wakes import Wake, Wakes
from alice.happened import Happening
from alice.tools import monitor
from alice.watch_rules import END, PROBLEM


def mode() -> str:
    """The core's mode: this process's own, or the one it wrote down."""
    from alice.core import notify as nt

    if nt.ACTIVE is not None:
        return nt.ACTIVE.policy().mode
    from alice.core.service import read_state

    return str(read_state().get("mode") or "normal")


def of_report(r: monitor.Report) -> Happening:
    """A watch's report as an event: a problem did not go well, the end of the job did, progress is neither."""
    ok = False if r.level == PROBLEM else True if r.level == END else None
    return Happening("watch", r.note or r.target, r.text, r.sid, str(r.watch), ok)


class WakeHost:
    def __init__(self, state: Any):
        self.state = state
        self.wakes = Wakes(self.act, self.notify, mode, self.ask)
        self._off: list[Any] = []

    def start(self) -> None:
        """Only in the real app, like the saved watches."""
        if not self._off:
            self._off = [happened.listen(self.wakes.offer), monitor.observe(lambda r: self.wakes.offer(of_report(r)))]
            self.wakes.start()

    def stop(self) -> None:
        for off in self._off:
            off()
        self._off = []
        self.wakes.stop()

    # ---- what a wake does
    def act(self, w: Wake, events: list[Happening], text: str) -> str:
        if w.sid in self.state.deleted_sids or self.state._gone(w.sid):
            self.wakes.remove(w.id)  # nobody is left to wake
            return ""
        if w.then == "notify":
            self.notify(w.description or w.task, "\n".join([w.task, *(h.name for h in events)]), w.sid, "info")
            return ""
        if w.then == "chat":
            return str(self.state.deliver(w.sid, text) or "")
        from alice.app.server import SessionsAPI

        text = text.split("\n", 1)[1]  # the task's own first message, not a word from outside into a chat that runs
        with self.state.at(w.sid) as chat:  # a task of that chat: its folder, its model, at most its permissions
            sid, why = SessionsAPI(self.state, chat).start(text, (w.description or w.task)[:80], False)
        return "" if sid else why or "the task could not be started"

    def ask(self, question: str, text: str) -> bool:
        from alice.decider import Noul

        return float(self.state.decider.decide(text, {"yes": Noul(question)})["yes"].value) >= 0.5

    def notify(self, title: str, text: str, sid: str, severity: str = "warn") -> None:
        self.state.reply_notify.news(sid=sid, title=title, text=text, severity=severity)
