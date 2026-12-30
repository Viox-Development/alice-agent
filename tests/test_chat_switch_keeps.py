"""Opening another chat, deleting one or stopping a stuck one leaves each chat's own work with it."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import session as sess
from alice.app.server import AppState
from alice.tools import shell
from tests.conftest import FakeProvider, make_config
from tests.test_app import _wait


@pytest.fixture
def state(workdir, monkeypatch):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}, suggestions=False)
    prov = FakeProvider("a", [])
    prov.script = lambda model, messages, tools, **kw: "tamam"
    monkeypatch.setattr(shell, "kill_tree", lambda pid: None)  # the fake commands have no process behind them
    monkeypatch.setattr(shell, "_reap", lambda popen: None)
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    yield state
    state.shutdown()


def _command(chat):
    """A background command of this chat that still runs."""
    proc = SimpleNamespace(pid=1, command="serve", notify=True, waiting=False, popen=SimpleNamespace(poll=lambda: None))
    chat.ctx.state.setdefault("bg_procs", {})[1] = proc
    return proc


def _saved(chat):
    chat.agent.messages.append({"role": "user", "content": "selam"})
    chat.save()
    return chat.sid


def test_a_chat_with_a_background_command_stays_behind_a_new_one(state):
    old, sid = state.chat, _saved(state.chat)
    _command(old)
    assert state.new_session() is None
    assert state.chat is not old and old.sid == sid and state.find_chat(sid) is old


def test_a_chat_with_a_background_command_stays_behind_an_opened_one(state):
    state.new_session()
    other = _saved(state.chat)
    state.chat.switch_to(sess.new_session_id())
    old, sid = state.chat, _saved(state.chat)
    _command(old)
    assert state.resume(other)
    assert state.sid == other and state.find_chat(sid) is old and old.sid == sid
    assert state.resume(sid) and state.chat is old


def test_a_chat_a_request_works_with_is_not_turned_into_another(state):
    sid = _saved(state.chat)
    with state.at(sid) as held:
        assert state.new_session() is None
        assert held.sid == sid and state.chat is not held
    assert state.find_chat(sid) is None  # closed when the request was done with it


def test_the_next_chat_gets_a_title_and_no_tasks_of_the_one_before(state):
    state.chat._titled = True
    state.chat.ctx.state["linked_sessions"] = ["task-of-the-old-chat"]
    state.chat.switch_to(sess.new_session_id())
    assert not state.chat._titled
    assert "linked_sessions" not in state.chat.ctx.state


def test_deleting_an_idle_chat_with_a_command_ends_it(state):
    old, sid = state.chat, _saved(state.chat)
    proc = _command(old)
    state.new_session()
    assert state.find_chat(sid) is old
    assert state.delete_session(sid) == {"ok": True}
    assert state.find_chat(sid) is None and old.abandoned
    assert _wait(lambda: not proc.notify and old.ctx.state.get("procs_closed"))


def test_deleting_the_front_chat_that_waits_for_helpers_ends_it(state):
    old, sid = state.chat, _saved(state.chat)
    old.held = "yarim cevap"
    assert state.delete_session(sid) == {"ok": True}
    assert state.find_chat(sid) is None and old.abandoned and old.held is None
    assert state.chat is not old


def test_reopening_a_stuck_chat_keeps_what_waited_for_it(state):
    old, sid = state.chat, _saved(state.chat)
    events = []
    publish = old.ui.publish
    old.ui.publish = lambda e: (events.append(e), publish(e))
    old.agent.expect_turn()
    assert old.agent.steer("bunu da yap", mid="m1")
    old.later.append("[Session finished] 'deneme' (abc123):\nbitti")
    state._abandon(old)
    assert {"type": "receipt", "mid": "m1", "state": "dropped"} in events  # as after any Stop
    assert state.chat is not old and state.sid == sid
    assert _wait(lambda: not state.chat.busy and any("deneme" in str(m.get("content")) for m in state.agent.messages))
