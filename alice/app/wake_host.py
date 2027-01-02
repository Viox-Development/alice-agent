"""The app's side of the wakes (alice/core/wakes.py, #1970): what happens in its chats goes in, and what a wake does goes to
a chat, a task or a notification."""

from __future__ import annotations

import threading
from typing import Any

from alice import happened
from alice.core.wakes import Wake, Wakes
from alice.happened import Happening
from alice.i18n import _
from alice.tools import monitor
from alice.watch_rules import END, PROBLEM


def mode() -> str:
    """The core's mode: this process's own, or the one it wrote down."""
    from alice.core import notify as nt

    if nt.ACTIVE is not None:
        return nt.ACTIVE.policy().mode
    from alice.core.service import read_state

    core = read_state()
    return str(core.get("mode") or "normal") if core.get("running") else "normal"  # what one that ended wrote is old


def of_report(r: monitor.Report) -> Happening:
    """A watch's report as an event: a problem did not go well, the end of the job did, progress is neither."""
    ok = False if r.level == PROBLEM else True if r.level == END else None
    return Happening("watch", r.note or r.target, r.text, r.sid, str(r.watch), ok)


class WakeHost:
    def __init__(self, state: Any):
        self.state = state
        self.wakes = Wakes(self.act, self.notify, mode, self.ask)
        self.wakes.back = self.back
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
        if w.then == "notify":
            self.notify(w.description or w.task, "\n".join([w.task, *(h.name for h in events)]), w.sid, "info")
            return ""
        sid = w.sid or self.main()
        if self._gone(sid):
            self.wakes.remove(w.id, tell=False)  # nobody is left to wake
            self.notify(_("ALICE could not be woken"), f"{w.description or w.task}: " + _("its chat was deleted"), "", "warn")
            return ""
        if w.then == "chat":
            return str(self.state.deliver(sid, text, still=lambda: self.wakes.wanted(w)) or "")
        from alice.app.server import SessionsAPI

        text = text.split("\n", 1)[1]  # the task's own first message: with the head it would read as a note in a running chat
        with self.state.at(sid) as chat:  # a task of that chat: its folder, its model, at most its permissions
            task, why = SessionsAPI(self.state, chat).start(text, (w.description or w.task)[:80], False)
        if task:
            self.wakes.started(w, task)
        return "" if task else why or "the task could not be started"

    def _gone(self, sid: str) -> bool:
        return sid in self.state.deleted_sids or self.state._gone(sid)

    def main(self) -> str:
        """The chat of a wake made in Settings: ALICE's own, or the one in front while there is none yet."""
        from alice import work

        sid = work.main_sid()
        return sid if sid and not self._gone(sid) else self.state.sid

    def back(self, w: Wake, events: list[Happening]) -> None:
        """Commands whose end the wake was to bring, and won't: they are reported like any other."""
        from alice.tools.shell import undelivered

        def run() -> None:
            for h in events:
                report = f"[Command pid={h.key} finished: exit code {h.code}]\n{h.name[:300]}\n--- end of output ---\n{h.text}"
                why = self.state.deliver(h.sid, report)
                chat = self.state.find_chat(h.sid)
                if chat is not None:
                    undelivered(chat.ctx, h.sid, report, why)

        threading.Thread(target=run, daemon=True, name="alice-wake-back").start()

    def ask(self, question: str, text: str) -> bool:
        from alice.decider import Noul

        return float(self.state.decider.decide(text, {"yes": Noul(question)})["yes"].value) >= 0.5

    def notify(self, title: str, text: str, sid: str, severity: str = "warn") -> None:
        self.state.reply_notify.news(sid=sid, title=title, text=text, severity=severity)
