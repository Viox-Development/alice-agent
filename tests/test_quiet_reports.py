"""#1390: a task's or subagent's output goes to ALICE, not to the user's chat. While other background work ALICE started
is still running, a report that comes back is a quiet turn: ALICE reads it and may act on it, but nothing of that turn
reaches the chat (no report label, no reply, no tool steps). When the last one reports, ALICE answers the user once,
with one summary of all of them. In a report's turn, the text ALICE writes between tool steps stays hers too: only her
final answer reaches the chat."""

from __future__ import annotations

import time
from pathlib import Path

from alice import session as sess
from alice import subagents
from alice.app.server import display_history
from tests.conftest import make_config, tool_call
from tests.test_agent import make_agent

FIRST = "[Subagent a1 · tara finished]\n(the subagent returned an empty answer)"
LAST = "[Subagent a2 · yaz finished]\nREADME yazıldı"


def _wait(cond, secs=10.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def _state(monkeypatch, workdir, turns):
    from alice.agent import Agent
    from alice.app.server import AppState

    def fake_turn(self, prompt, images=None, max_steps=None):
        if Path(self.ctx.cwd).resolve() != workdir.resolve():
            # #1443: run_turn is patched on the class, so a chat that an earlier test on this worker left running
            # (a late delivery, a resume) runs this fake too. Its turn is not one of this test's and is not counted.
            return ""
        kind = str(self.ctx.state.pop("msg_kind", ""))
        turns.append((prompt, kind))
        self.messages.append({"role": "user", "content": prompt, **({"_kind": kind} if kind else {})})
        self.ui.stream_start()
        self.ui.stream_delta("a1 boş döndü, a2'yi bekliyorum")
        self.ui.stream_end("a1 boş döndü, a2'yi bekliyorum", "a:m")
        self.messages.append({"role": "assistant", "content": "a1 boş döndü, a2'yi bekliyorum"})
        return "a1 boş döndü, a2'yi bekliyorum"

    monkeypatch.setattr(Agent, "run_turn", fake_turn)
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}, suggestions=False), workdir, "auto",
                     provider_factory=lambda pc: None)
    events: list[dict] = []
    monkeypatch.setattr(state.bus, "publish", lambda ev: events.append(ev))
    return state, events


def _sub(ctx, sid, label, status):
    sub = subagents.Sub(id=sid, label=label, prompt="p", background=True, status=status)
    subagents.registry(ctx)[sid] = sub
    return sub


def test_a_report_while_other_work_runs_never_reaches_the_chat(monkeypatch, workdir):
    turns: list[tuple[str, str]] = []
    state, events = _state(monkeypatch, workdir, turns)
    chat = state.chat
    _sub(chat.ctx, "a1", "tara", "done")
    a2 = _sub(chat.ctx, "a2", "yaz", "running")
    try:
        assert state.send(FIRST, background=True) == (True, None)
        assert _wait(lambda: len(turns) == 1 and not chat.busy), (turns, chat.busy)
        prompt, kind = turns[0]
        assert kind == sess.TASK_RESULT
        # ALICE reads it all and learns what still runs and that this reply is not shown
        assert prompt.startswith(FIRST) and "a2 (yaz)" in prompt and "not shown to the user" in prompt
        # nothing of this turn reached the chat: no report label, no reply text
        assert not [e for e in events if e.get("sid") == chat.sid and e.get("type") in ("report", "delta",
                                                                                       "stream_end", "user")]
        # and it stays out of the chat when it is opened again
        assert all(m.get("_quiet") for m in chat.agent.messages[1:])
        assert [it for it in display_history(chat.agent.messages) if it["type"] != "info"] == []

        # the last one: a turn the user sees, with one summary of all the results
        a2.status = "done"
        events.clear()
        assert state.send(LAST, background=True) == (True, None)
        assert _wait(lambda: len(turns) == 2 and not chat.busy), (turns, chat.busy)
        prompt, kind = turns[1]
        assert kind == sess.TASK_RESULT and "one summary" in prompt and "1 earlier report" in prompt
        assert {"type": "report", "kind": sess.TASK_RESULT, "text": LAST, "sid": chat.sid} in events
        assert [e for e in events if e.get("type") == "delta" and e.get("sid") == chat.sid]
        items = display_history(chat.agent.messages)
        assert [it["type"] for it in items] == ["report", "assistant"] and items[0]["text"] == LAST
        assert "quiet_reports" not in chat.ctx.state  # the count starts over for the next batch
    finally:
        state.shutdown()


def test_a_report_with_nothing_else_running_is_answered_as_before(monkeypatch, workdir):
    turns: list[tuple[str, str]] = []
    state, events = _state(monkeypatch, workdir, turns)
    chat = state.chat
    _sub(chat.ctx, "a1", "tara", "done")
    try:
        assert state.send(FIRST, background=True) == (True, None)
        assert _wait(lambda: len(turns) == 1 and not chat.busy), (turns, chat.busy)
        assert turns[0] == (FIRST, sess.TASK_RESULT)  # no note: a lone report is answered directly
        assert [e for e in events if e.get("type") == "report"]
    finally:
        state.shutdown()


def test_a_running_task_and_workflow_count_as_work_left(monkeypatch, workdir):
    from alice.tools import workflow

    turns: list[tuple[str, str]] = []
    state, _events = _state(monkeypatch, workdir, turns)
    parent = state.chat
    try:
        task = state.chat_for("20261220-051804-9584")
        assert task is not None
        task.ctx.state["report_to"], task.ctx.state["report_title"] = parent.sid, "Computer Use P0"
        task.queued = True  # its turn runs
        report = "[Session finished] 'Diğer' (20261220-000000-aaaa):\nbitti"
        assert state._work_left(parent, report) == ["'Computer Use P0'"]
        # the task this report is about is not counted, even if its turn hasn't wound down yet
        own = "[Session finished] 'Computer Use P0' (20261220-051804-9584):\nbitti"
        assert state._work_left(parent, own) == []
        task.queued = False

        workflow.registry(parent.ctx)["wf1"] = workflow.Entry(snap={"id": "wf1", "name": "denetim", "status": "running"})
        assert state._work_left(parent, report) == ["wf1 (denetim)"]
        assert state._work_left(parent, "[Workflow wf1 · denetim finished]\nok") == []
        # a user's own message or a system note never goes quiet
        assert state._work_left(parent, "selam") == []
    finally:
        state.shutdown()


def test_text_between_steps_of_a_report_turn_stays_alices(workdir):
    script = [{"content": "Hahahaha evet ya, bakıyorum", "tool_calls": tool_call("list_dir", {"path": "."})["tool_calls"]},
              "a1 ve a2 bitti: README yazıldı."]
    agent, _, ui = make_agent(script, workdir)
    agent.ctx.state["msg_kind"] = sess.TASK_RESULT
    out = agent.run_turn(LAST)
    assert out == "a1 ve a2 bitti: README yazıldı."
    shown = [v for k, v in ui.events if k in ("delta", "text")]
    assert shown and all("Hahahaha" not in v for v in shown) and "a1 ve a2 bitti: README yazıldı." in shown
    assert ("tool", "list_dir") in ui.events  # the work itself still shows
    step = next(m for m in agent.messages if m.get("role") == "assistant" and m.get("tool_calls"))
    assert step["_step_text"] is True
    items = display_history(agent.messages)
    assert [it["type"] for it in items] == ["report", "tool", "assistant"]
    assert items[-1]["text"] == "a1 ve a2 bitti: README yazıldı."


def test_the_users_own_turn_still_shows_text_between_steps(workdir):
    script = [{"content": "Önce klasöre bakıyorum", "tool_calls": tool_call("list_dir", {"path": "."})["tool_calls"]},
              "Bitti."]
    agent, _, ui = make_agent(script, workdir)
    agent.run_turn("klasörde ne var")
    assert "Önce klasöre bakıyorum" in [v for k, v in ui.events if k in ("delta", "text")]
    assert not any(m.get("_step_text") for m in agent.messages)


def test_a_message_to_a_task_keeps_it_on_its_job(monkeypatch, workdir):
    from alice.app.server import FOCUS_NOTE

    turns: list[tuple[str, str]] = []
    state, _events = _state(monkeypatch, workdir, turns)
    parent = state.chat
    sent: list[tuple[str, str, str]] = []
    try:
        api = parent.ctx.state["sessions"]
        monkeypatch.setattr(api, "_ids", lambda: {"20261220-051804-9584"})
        monkeypatch.setattr(state, "send", lambda text, sid="", note="", **kw: (sent.append((sid, text, note))
                                                                               or (True, None)))
        assert api.message("20261220-051804-9584", "#1378'i de ekle") == ""
        assert sent == [("20261220-051804-9584", "#1378'i de ekle", FOCUS_NOTE)]
    finally:
        state.shutdown()


def test_the_focus_note_is_read_by_the_model_only(workdir):
    seen: list[str] = []

    def model(m, messages, tools, **kw):
        seen.append(next(x["content"] for x in reversed(messages) if x["role"] == "user"))
        return "tamam"

    agent, _, _ = make_agent(model, workdir)
    agent.ctx.state["msg_note"] = "[From the chat that started this task: keep to the task's goal]"
    agent.run_turn("#1378'i de ekle")
    msg = [m for m in agent.messages if m.get("role") == "user"][-1]
    assert seen[0].startswith("[From the chat that started this task") and "#1378'i de ekle" in seen[0]
    assert msg["_display"] == "#1378'i de ekle"
    assert display_history(agent.messages)[0] == {"type": "user", "text": "#1378'i de ekle", "mi": 1, "n_images": 0}


def test_a_steered_message_from_the_parent_carries_the_note_not_the_users_head(workdir):
    from alice.agent import STEER_HEAD

    agent, _, _ = make_agent(["x"], workdir)
    agent.busy, agent._steering = True, True
    assert agent.steer("#1378'i de ekle", note="[From the chat that started this task]")
    assert agent._drain_inbox()
    msg = agent.messages[-1]
    assert msg["content"] == "[From the chat that started this task]\n#1378'i de ekle" and STEER_HEAD not in msg["content"]
    assert msg["_display"] == "#1378'i de ekle"
    assert agent.steer("bir de bunu", note="")
    assert agent._drain_inbox() and agent.messages[-1]["content"].startswith(STEER_HEAD)
