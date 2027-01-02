"""The app's side of the wakes (alice/core/wakes.py, #1970): what happens in its chats goes in, and what a wake does goes to
a chat, a task or a notification."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from alice import happened, hooks, state_file
from alice.config import alice_home
from alice.core.wakes import Wake, Wakes
from alice.happened import Happening
from alice.i18n import _
from alice.providers.thinking import from_background
from alice.tools import monitor
from alice.tools.base import ToolContext
from alice.watch_rules import END, PROBLEM

COMMAND_TIME = 600.0  # s a command may take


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


def of_hook(event: str, payload: dict[str, Any], tool: str, sid: str, by: str) -> Happening:
    """A hook event as an event: the tool is its name, the rest of it the text."""
    ok = None
    if "is_error" in payload:
        ok = not payload["is_error"]
    elif event == "SubagentStop":
        ok = payload.get("status") == "done"
    said = {k: v for k, v in payload.items() if k not in ("is_error", "result", "reply", "prompt")}
    text = [json.dumps(said, ensure_ascii=False, default=str)[:1000]] if said else []
    text += [str(payload[k])[-2000:] for k in ("prompt", "reply", "result") if payload.get(k)]
    return Happening("hook", tool or str(payload.get("name") or event), "\n".join(text), sid, event, ok, by=by)


class WakeHost:
    def __init__(self, state: Any):
        self.state = state
        self.wakes = Wakes(self.act, self.notify, mode, self.ask)
        self.wakes.back = self.back
        self._off: list[Any] = []

    def start(self) -> None:
        """Only in the real app, like the saved watches."""
        if not self._off:
            self._off = [happened.listen(self.wakes.offer), monitor.observe(lambda r: self.wakes.offer(of_report(r))),
                         hooks.listen(self.wants, self.hook), state_file.listen(self.tell_damaged)]
            self.wakes.start()
            self.tell_damaged()  # of one that was found before this

    def tell_damaged(self) -> None:
        """The core tells of a damaged file too, but the app can run without it."""
        for text in state_file.untold(alice_home()):
            self.notify(_("Damaged file"), text, "", "warn")

    def stop(self) -> None:
        for off in self._off:
            off()
        self._off = []
        self.wakes.stop()

    # ---- hook events
    def wants(self, event: str) -> bool:
        """Asked at every tool: does a wake wait for it?"""
        return any(w.enabled and ((w.on == "hook" and w.target == event) or (w.after.get("on") == "hook" and w.after.get("target") == event))
                   for w in self.wakes.rows)

    def hook(self, ctx: Any, event: str, payload: dict[str, Any], tool: str) -> None:
        if tool == "wake":
            return  # the one that was just set up, or looked at
        if event == "UserPromptSubmit" and from_background(str(payload.get("prompt") or "")):
            return  # a report or another wake: the user sent nothing
        state = getattr(ctx, "state", None) or {}
        self.wakes.offer(of_hook(event, payload, tool, str(state.get("session_id") or ""), str(state.get("woken_by") or "")))

    # ---- what a wake does
    def act(self, w: Wake, events: list[Happening], text: str) -> str:
        if w.then == "notify":
            self.notify(w.description or w.task, "\n".join([w.task, *(h.name for h in events)]), w.sid, "info")
            return ""
        if w.then == "command":
            self._command(w, events)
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

    def _command(self, w: Wake, events: list[Happening]) -> None:
        """Runs it the way a hook runs: the event comes on stdin, never in the command line. Once: one that failed is told, not
        tried again."""
        from alice import session as sess

        chat = self.state.find_chat(w.sid) if w.sid else None
        folder = chat.ctx.cwd if chat is not None else sess.load_cwd(w.sid) if w.sid else self.state.ctx.cwd
        if not folder or not Path(folder).is_dir():  # `git clean` must not run in whatever folder ALICE was started in
            self.notify(_("A command failed"), f"{w.description or w.task}: " + _("the folder of its chat is gone, so it did not run"), w.sid, "warn")
            return
        if self._denied(w.task, chat.ctx if chat is not None else ToolContext(cwd=Path(folder), config=self.state.cfg)):
            self.notify(_("A command failed"), f"{w.description or w.task}: " + _("a permission rule forbids it now, so it did not run"), w.sid, "warn")
            return
        self.wakes.running(w, 1)
        payload = {"wake": w.id, "events": [{k: v for k, v in h.row().items() if k not in ("key", "by")} for h in events]}

        def run() -> None:
            results = hooks.Hooks([hooks.Hook("Wake", w.task, timeout=COMMAND_TIME)], Path(folder)).run("Wake", payload)
            self.wakes.running(w, -1)
            for r in results:
                if r.code:
                    self.notify(_("A command failed"), f"{w.description or w.task}: {r.stderr or r.stdout or r.code}", w.sid, "warn")

        threading.Thread(target=run, daemon=True, name=f"alice-wake-command-{w.id}").start()

    @staticmethod
    def _denied(command: str, ctx: ToolContext) -> bool:
        """A rule the user added after they approved it holds too."""
        from alice.permissions import Permissions
        from alice.tools.wake import TOOLS

        rules, args = Permissions(), {"action": "add", "then": "command", "task": command}
        # Nobody is there to be asked, so a rule that can't be read forbids it too.
        return bool(rules.matching_rule(TOOLS[0], args, ctx, "deny")) or rules.doubt(TOOLS[0], args, ctx)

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
