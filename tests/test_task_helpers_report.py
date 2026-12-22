"""#1390, reopened: a task's helpers report to the task, not to the chat that started it. A task ("Skydive deep research")
fanned out to six subagents; after its own report the parent chat got one more "[Session finished]" per subagent that
came back (about ten in six minutes, most of them "nothing new"), and each one started a turn the user saw. The parent
hears once, when the task's turn is over and none of its helpers works any more; what comes in after that report is told
only if it changes it."""

from __future__ import annotations

import json
import threading
import time

import pytest

from alice import session as sess
from alice import subagents
from tests.conftest import FakeProvider, make_config


def _wait(cond, secs=15.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class World:
    """The app with a fake model: helpers (subagents) answer when their gate opens, the task answers what `task` says,
    the parent's turns are recorded in `told`."""

    def __init__(self, workdir, helpers=3):
        from alice.app.server import AppState

        self.gates = {str(i): threading.Event() for i in range(1, helpers + 1)}
        self.told: list[str] = []  # reports the parent chat's model read
        self.woken: list[str] = []  # what woke the task after its first turn
        self.task = lambda text: "NO_CHANGE"  # the task's answer to what woke it
        self.first = "first report, helpers still work"
        cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]}, suggestions=False)
        self.state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", self._model))
        self.events: list[dict] = []
        publish = self.state.bus.publish
        self.state.bus.publish = lambda ev: (self.events.append(ev), publish(ev))[1]  # type: ignore[method-assign]
        self.notified: list[dict] = []
        self.state.reply_notify.finished = lambda **kw: self.notified.append(kw) or True  # type: ignore[method-assign]

    def _model(self, model, messages, tools=None, **kw):
        user = next((m for m in reversed(messages) if m["role"] == "user" and "[ALICE" not in str(m["content"])[:8]), {})
        text = str(user.get("content") or "")
        if text.startswith("HELPER "):
            n = text.split()[1]
            assert self.gates[n].wait(20)
            return f"finding {n}"
        if text.startswith("[Session finished]"):
            self.told.append(text)
            return "ok"
        if text.startswith("fan out"):
            if messages[-1]["role"] == "tool":
                return self.first
            return {"content": "", "tool_calls": [
                {"id": f"c{n}", "type": "function", "function": {"name": "task", "arguments": json.dumps(
                    {"prompt": f"HELPER {n} look it up", "name": f"h{n}", "background": True})}} for n in self.gates]}
        self.woken.append(text)
        out = self.task(text)
        if isinstance(out, Exception):
            raise out
        return out

    def start(self) -> str:
        api = self.state.chat.ctx.state["sessions"]
        sid, err = api.start("fan out", "Deep research", fork=False)
        assert sid, err
        assert _wait(lambda: self.helpers_run(sid) and not self.chat(sid).busy)
        return sid

    def chat(self, sid):
        chat = self.state.find_chat(sid)
        assert chat is not None
        return chat

    def helpers_run(self, sid) -> bool:
        chat = self.state.find_chat(sid)
        return chat is not None and len(subagents.registry(chat.ctx)) == len(self.gates)

    def quiet(self, sid, secs=0.6) -> None:
        """Nothing works any more and nothing more comes."""
        def idle():
            c = self.state.find_chat(sid)
            return (c is None or not (c.busy or c.working)) and not self.state.chat.busy
        assert _wait(idle)
        time.sleep(secs)
        assert _wait(idle)


@pytest.fixture
def world(workdir):
    made: list[World] = []

    def make(**kw) -> World:
        made.append(World(workdir, **kw))
        return made[-1]

    yield make
    for w in made:
        for g in w.gates.values():
            g.set()
        w.state.shutdown()


def test_helpers_that_finish_after_the_first_answer_give_the_parent_one_report(world):
    w = world(helpers=4)
    # (By what it found, not by its id: the four start side by side, and the fourth isn't always "a4", #1728)
    w.task = lambda text: "final report: 1 2 3 4" if "finding 4" in text else "noted"
    sid = w.start()
    time.sleep(0.3)
    assert w.told == []  # its helpers still work: it isn't finished
    assert "waiting for" in w.state.chat.ctx.state["sessions"].state_of(sid)
    assert sid in w.state.running()
    for n in ("1", "2", "3"):
        w.gates[n].set()
        assert _wait(lambda n=n: any(f"finding {n}" in t for t in w.woken) and not w.chat(sid).busy)
    assert w.told == []
    w.gates["4"].set()
    assert _wait(lambda: w.told)
    w.quiet(sid)
    assert len(w.told) == 1 and w.told[0].startswith("[Session finished] 'Deep research' (")
    assert "final report: 1 2 3 4" in w.told[0]
    assert len(w.notified) == 1  # and one "Task finished" for the user
    assert w.state.find_chat(sid) is None  # nothing keeps it open


def test_results_that_arrive_together_are_handled_in_one_turn(world):
    w = world(helpers=4)
    hold = threading.Event()

    def task(text):
        if "finding 1" in text:
            assert hold.wait(20)
            return "read the first"
        return "final report"

    w.task = task
    sid = w.start()
    w.gates["1"].set()
    assert _wait(lambda: w.woken)
    for n in ("2", "3", "4"):
        w.gates[n].set()
    assert _wait(lambda: len(w.chat(sid).later) == 3)
    hold.set()
    assert _wait(lambda: w.told)
    w.quiet(sid)
    assert len(w.woken) == 2 and all(f"finding {n}" in w.woken[1] for n in "234")
    assert len(w.told) == 1 and "final report" in w.told[0]


def test_when_the_last_helper_changes_nothing_the_answer_kept_back_is_sent(world):
    w = world(helpers=1)
    w.first = "the whole report"
    sid = w.start()
    w.gates["1"].set()
    assert _wait(lambda: w.told)
    w.quiet(sid)
    assert len(w.told) == 1 and "the whole report" in w.told[0] and "NO_CHANGE" not in w.told[0]


def test_a_helper_reporting_again_after_the_report_is_told_only_if_it_changes_it(world):
    """A subagent's draft and its corrected version: one report, and a second only with something new in it."""
    w = world(helpers=1)
    w.first = "the whole report"
    sid = w.start()
    w.gates["1"].set()
    assert _wait(lambda: len(w.told) == 1)
    w.quiet(sid)
    w.events.clear()
    note = "[Subagent a1 · h1 finished]\nfinding 1, corrected"
    assert w.state.deliver(sid, note) == ""
    assert _wait(lambda: any("corrected" in t for t in w.woken))
    w.quiet(sid)
    assert len(w.told) == 1 and len(w.notified) == 1
    # neither the report nor "NO_CHANGE" shows in the task's own chat, live or opened again
    assert not [e for e in w.events if e.get("sid") == sid and e["type"] in ("report", "delta", "stream_end")]
    items = w.state.history_for(sid)
    assert not any("NO_CHANGE" in str(it.get("text")) or "corrected" in str(it.get("text")) for it in items)
    assert (sess.load_meta()[sid]["task"]["outcome"]) == "done"

    w.task = lambda text: "the whole report, with the correction"
    assert w.state.deliver(sid, note) == ""
    assert _wait(lambda: len(w.told) == 2)
    w.quiet(sid)
    assert len(w.told) == 2 and "with the correction" in w.told[1]
    shown = [e for e in w.events if e.get("sid") == sid and e["type"] in ("report", "stream_end")]
    assert [e["type"] for e in shown] == ["report", "stream_end"] and "with the correction" in shown[1]["text"]


def test_a_message_to_the_task_is_answered_and_reported(world):
    w = world(helpers=1)
    sid = w.start()
    w.gates["1"].set()
    assert _wait(lambda: len(w.told) == 1)
    w.quiet(sid)
    w.task = lambda text: "answer to you"
    assert w.state.send("what about part two?", sid=sid) == (True, None)
    assert _wait(lambda: len(w.told) == 2)
    assert "answer to you" in w.told[1]


def test_a_message_while_a_late_result_is_read_is_answered(world):
    """The user's words joined the turn a late result started: its answer shows, whatever the result changed."""
    w = world(helpers=2)
    entered, hold = threading.Event(), threading.Event()

    def task(text):
        if "are you there" in text:
            return "yes, reading"
        entered.set()
        assert hold.wait(20)
        return "noted"

    w.task = task
    w.state.cfg.data["agent"]["quick_replies"] = False
    sid = w.start()
    w.gates["1"].set()
    assert entered.wait(15)
    assert w.state.send("are you there", sid=sid) == (True, None)
    hold.set()
    assert _wait(lambda: not w.chat(sid).busy)
    texts = [e.get("text") for e in w.events if e.get("sid") == sid and e["type"] in ("reply", "stream_end")]
    assert "yes, reading" in texts
    items = [(it["type"], it.get("text")) for it in w.state.history_for(sid)]
    assert ("user", "are you there") in items and ("assistant", "yes, reading") in items
    assert w.told == []


def test_an_error_and_a_question_get_through_while_helpers_work(world):
    w = world(helpers=4)
    answers = iter([RuntimeError("it broke"), RuntimeError("it broke"), "Which of the two do you want?", "final report"])
    current: list = []

    def task(text):
        if text not in current:
            current[:] = [text, next(answers)]
        return current[1]

    w.task = task
    sid = w.start()
    for n, told in (("1", 1), ("2", 1), ("3", 2)):
        w.gates[n].set()
        assert _wait(lambda n=n: any(f"finding {n}" in t for t in w.woken) and not w.chat(sid).busy)
        assert _wait(lambda told=told: len(w.told) == told), w.told
        time.sleep(0.2)
        assert len(w.told) == told  # the same trouble again is not told again
    assert "stopped on an error" in w.told[0] and "waiting for user input" in w.told[1]
    w.gates["4"].set()
    assert _wait(lambda: len(w.told) == 3)
    w.quiet(sid)
    assert len(w.told) == 3 and "final report" in w.told[2]


def test_an_error_at_the_end_keeps_the_answer_kept_back(world):
    w = world(helpers=1)
    w.first = "the whole report"
    w.task = lambda text: RuntimeError("it broke")
    sid = w.start()
    w.gates["1"].set()
    assert _wait(lambda: w.told)
    w.quiet(sid)
    assert len(w.told) == 1 and "stopped on an error" in w.told[0] and "the whole report" in w.told[0]


def test_an_open_question_stays_open_when_a_late_result_changes_nothing(world):
    w = world(helpers=1)
    w.task = lambda text: "Which one do you want?"
    sid = w.start()
    w.gates["1"].set()
    assert _wait(lambda: w.told)
    w.quiet(sid)
    w.task = lambda text: "`NO_CHANGE`"
    assert w.state.deliver(sid, "[Command pid=12 finished: exit code 0, 4 s]\nmake") == ""
    assert _wait(lambda: any("pid=12" in t for t in w.woken))
    w.quiet(sid)
    assert len(w.told) == 1 and sess.load_meta()[sid]["task"]["outcome"] == "needs_user"


def test_a_late_error_is_followed_by_a_report(world):
    """An error told while a helper still works promises one report: it comes even if nothing changed."""
    w = world(helpers=2)
    w.task = lambda text: "the whole report"
    sid = w.start()
    chat = w.chat(sid)
    w.gates["1"].set()
    assert _wait(lambda: len(w.woken) == 1 and not chat.busy)
    chat.held, chat.told = None, "done"  # as if the second helper was started after the report
    w.task = lambda text: RuntimeError("it broke")
    assert w.state.deliver(sid, "[Watch #1] file a.log: /ERR/ seen.") == ""
    assert _wait(lambda: len(w.told) == 1)
    assert "one report follows" in w.told[0]
    w.task = lambda text: "NO_CHANGE"
    w.gates["2"].set()
    assert _wait(lambda: len(w.told) == 2)
    w.quiet(sid)
    assert len(w.told) == 2 and "NO_CHANGE" not in w.told[1]


def test_a_helper_that_is_stopped_does_not_leave_the_task_waiting(world):
    w = world(helpers=1)
    w.first = "what I have so far"
    sid = w.start()
    sub = subagents.registry(w.chat(sid).ctx)["a1"]
    assert subagents.stop(sub)
    w.gates["1"].set()
    assert _wait(lambda: w.told)
    w.quiet(sid)
    assert len(w.told) == 1 and "what I have so far" in w.told[0]
    assert w.state.find_chat(sid) is None


def test_stop_on_a_task_that_waits_stops_its_helpers(world):
    w = world(helpers=2)
    sid = w.start()
    assert w.state.chat.ctx.state["sessions"].stop(sid) == ""
    for g in w.gates.values():
        g.set()
    w.quiet(sid)
    assert w.told == [] and w.woken == []
    assert sess.load_meta()[sid]["task"]["outcome"] == "stopped"


def test_the_parent_counts_a_waiting_task_as_work_left(world):
    w = world(helpers=1)
    sid = w.start()
    other = "[Session finished] 'Other' (20261220-000000-aaaa):\ndone"
    assert w.state._work_left(w.state.chat, other) == ["'Deep research'"]
    assert w.state._work_left(w.state.chat, f"[Session finished] 'Deep research' ({sid}):\ndone") == []


def test_a_late_turn_that_may_say_nothing_is_not_waited_for(world):
    """Another task's report must not go quiet for a task that may have nothing to say: no last report would come, and
    the user would never read the summary."""
    w = world(helpers=1)
    sid = w.start()
    w.gates["1"].set()
    assert _wait(lambda: len(w.told) == 1)
    w.quiet(sid)
    entered, hold = threading.Event(), threading.Event()
    w.task = lambda text: (entered.set(), hold.wait(20), "NO_CHANGE")[2]
    assert w.state.deliver(sid, "[Subagent a1 · h1 finished]\nagain") == ""
    assert entered.wait(15)
    try:
        assert w.state._work_left(w.state.chat, "[Session finished] 'Other' (20261220-000000-aaaa):\ndone") == []
    finally:
        hold.set()


def test_a_restart_while_helpers_work_tells_the_parent_once(world, workdir):
    w = world(helpers=1)
    w.first = "what I have so far"
    sid = w.start()
    assert _wait(lambda: sess.load_meta()[sid]["task"].get("outcome") == "waiting")
    parent = w.state.chat.sid
    w.state.chat.agent.messages.append({"role": "user", "content": "research it"})
    w.state.chat.save()
    w.state.shutdown()
    w.gates["1"].set()
    time.sleep(0.5)
    assert w.told == [] and sess.load_meta()[sid]["task"]["outcome"] == "waiting"  # closing tells nobody

    again = world(helpers=1)
    again.state.tell_lost_helpers()
    assert _wait(lambda: again.told)
    again.state.tell_lost_helpers()
    time.sleep(0.5)
    assert len(again.told) == 1
    assert "what I have so far" in again.told[0] and "ALICE was closed" in again.told[0] and sid in again.told[0]
    assert sess.load_meta()[sid]["task"]["outcome"] == "unfinished"
    loaded = sess.load(parent)
    assert loaded and any(sess.hidden_kind(m) == sess.TASK_RESULT for m in loaded[1])


def test_a_task_without_helpers_reports_at_its_end(world):
    w = world(helpers=1)
    w.task = lambda text: "done, all of it"
    sid, _ = w.state.chat.ctx.state["sessions"].start("just do it", "Small", fork=False)
    assert _wait(lambda: w.told)
    w.quiet(sid)
    assert len(w.told) == 1 and "done, all of it" in w.told[0] and len(w.notified) == 1


def test_a_workflow_of_the_task_is_waited_for_too(world):
    from alice.tools import workflow

    w = world(helpers=1)
    chat = w.state.chat
    chat.ctx.state["report_to"] = "20261220-000000-aaaa"
    workflow.registry(chat.ctx)["wf1"] = workflow.Entry(snap={"id": "wf1", "name": "audit", "status": "running"})
    assert w.state._helpers(chat) == ["wf1 (audit)"]
    workflow.registry(chat.ctx)["wf1"].snap["status"] = "done"
    assert w.state._helpers(chat) == []
    chat.ctx.state.pop("report_to")
