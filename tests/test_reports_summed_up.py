"""#1710: reports the user saw nothing of are summed up although the last piece of work was stopped, reports that waited for
the end of a turn are answered once, and a task reopened after a Stop that hung still knows who started it."""

from __future__ import annotations

import time

from alice import session as sess
from tests.test_quiet_reports import FIRST, LAST, _state, _sub, _wait


def _hidden_report(state, chat, turns):
    """One of two helpers reported while the other works: the user saw nothing of it."""
    _sub(chat.ctx, "a1", "tara", "done")
    other = _sub(chat.ctx, "a2", "yaz", "running")
    assert state.send(FIRST, background=True) == (True, None)
    assert _wait(lambda: len(turns) == 1 and not chat.busy) and chat.ctx.state["quiet_reports"] == 1
    return other


def test_when_the_last_helper_is_stopped_alice_sums_up_what_came_before(monkeypatch, workdir):
    turns: list[tuple[str, str]] = []
    state, events = _state(monkeypatch, workdir, turns)
    chat = state.chat
    try:
        _hidden_report(state, chat, turns).status = "stopped"
        chat.ctx.state["procs_idle"]()
        assert _wait(lambda: len(turns) == 2 and not chat.busy), turns
        prompt, kind = turns[1]
        assert kind == sess.TASK_RESULT and "was stopped" in prompt and "1 earlier report" in prompt
        assert [e for e in events if e.get("type") == "delta" and e.get("sid") == chat.sid]
        chat.ctx.state["procs_idle"]()  # once
        time.sleep(0.3)
        assert len(turns) == 2
    finally:
        state.shutdown()


def test_when_the_last_task_is_stopped_too(monkeypatch, workdir):
    turns: list[tuple[str, str]] = []
    state, _events = _state(monkeypatch, workdir, turns)
    chat = state.chat
    try:
        _hidden_report(state, chat, turns).status = "done"
        task = state.chat_for("20261220-051804-9584")
        task.ctx.state["report_to"], task.ctx.state["report_title"] = chat.sid, "Araştırma"
        task.queued = True  # its turn runs
        state._sum_up(chat)
        time.sleep(0.2)
        assert len(turns) == 1  # its report is still to come
        task.queued = False
        task.agent.cancel.set()
        state._parent_waits_no_more(task)
        assert _wait(lambda: len(turns) == 2 and not chat.busy) and "was stopped" in turns[1][0]
    finally:
        state.shutdown()


def test_a_report_on_its_way_is_not_taken_for_a_stop(monkeypatch, workdir):
    turns: list[tuple[str, str]] = []
    state, _events = _state(monkeypatch, workdir, turns)
    chat = state.chat
    try:
        _hidden_report(state, chat, turns).status = "done"
        state._reports_coming[chat.sid] = 1
        state._sum_up(chat)
        time.sleep(0.2)
        assert len(turns) == 1
        # and one that waits for the end of this chat's turn neither
        state._reports_coming[chat.sid] = 0
        chat.later.append(LAST)
        state._sum_up(chat)
        time.sleep(0.2)
        assert len(turns) == 1
    finally:
        state.shutdown()


def test_reports_that_waited_for_the_end_of_a_turn_get_one_answer(monkeypatch, workdir):
    turns: list[tuple[str, str]] = []
    state, _events = _state(monkeypatch, workdir, turns)
    chat = state.chat
    try:
        chat.later += [FIRST, "[Watch #3] the site changed", LAST]
        state._deliver_later(chat)
        assert _wait(lambda: len(turns) == 2 and not chat.busy and not chat.delivering), turns
        assert turns[0] == (f"{FIRST}\n\n{LAST}", sess.TASK_RESULT) and turns[1][1] == sess.SYSTEM_NOTE
    finally:
        state.shutdown()


def test_a_task_in_front_that_is_reopened_after_a_stuck_stop_still_reports(monkeypatch, workdir):
    state, _events = _state(monkeypatch, workdir, [])
    try:
        chat = state.chat
        chat.agent.messages.append({"role": "user", "content": "araştır"})
        chat.save()
        sess.set_meta(chat.sid, title="Araştırma", task={"parent": "20261220-000000-aaaa", "permission_mode": "ask"})
        state._abandon(chat)
        assert state.chat is not chat and state.chat.sid == chat.sid
        assert state.chat.ctx.state["report_to"] == "20261220-000000-aaaa"
        assert state.chat.ctx.state["report_title"] == "Araştırma"
    finally:
        state.shutdown()
