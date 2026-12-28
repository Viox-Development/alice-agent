"""A scheduled job made in a cloud chat comes due in the account's own core: its result has to reach that chat. The
core is made as the server makes it (alice/cloud.py), its clock is given to tick(), the model is a script."""

# ruff: noqa: F811 - the fixtures of test_cloud_app are used by their names
from __future__ import annotations

import time

import pytest

from alice import cloud, hosts
from alice.core import notify
from alice.config import Config
from alice.core.schedule import ScheduledTask, TaskStore
from alice.providers.openai_compat import ChatResult
from alice.tools.base import ToolContext, ToolError
from alice.tools.core import Schedule

from tests.test_cloud_app import Phone, app, no_wait_for_a_sleeping_core, turn  # noqa: F401 - the fixtures


@pytest.fixture(autouse=True)
def no_toast(monkeypatch):
    """The core made here runs on whatever runs the tests; the server has no desktop to show a notification on."""
    monkeypatch.setattr(notify, "desktop_notify", lambda n: False)


def _account(app, name):
    phone = Phone(app.server)
    phone.signup(name)
    return phone, app.start(phone)


def _run_due(chats, result="Water the plants."):
    """One tick of the account's core, an hour from now; waits until the job and its report are through."""
    core = cloud._make_core(chats.cfg)
    core.run_agent = lambda prompt: result
    core.job_report = chats.report
    core.tick(time.time() + 3600)
    end = time.monotonic() + 20
    while core.running_tasks or chats.db.execute("SELECT count(*) FROM reports").fetchone()[0]:
        assert time.monotonic() < end, "the job didn't finish"
        time.sleep(0.05)


def _task(chat, **kw):
    return TaskStore().add(ScheduledTask(cron="* * * * *", prompt="remind me", description="plants", once=True,
                                         chat=chat, **kw))


def test_a_due_reminder_lands_in_its_chat_and_on_the_open_stream(app, monkeypatch):
    phone, chats = _account(app, "remind")
    sid = phone.call("new", {})["sid"]
    with phone.events() as stream:  # all of the account's chats, as the app's notification service follows them
        stream.next()
        turn(phone, sid, "hello", stream)
        other = phone.call("new", {})["sid"]
        _task(sid)
        _run_due(chats)
        seen = stream.until("turn_done")
    assert [e["type"] for e in seen][-4:] == ["stream_start", "delta", "stream_end", "turn_done"]
    assert all(e["sid"] == sid for e in seen[-4:]) and "Water the plants." in seen[-2]["text"]
    assert TaskStore().tasks == []  # a once task is gone, so the chat is where its result is
    history = phone.call("history?sid=" + sid)
    assert history[-1]["type"] == "assistant" and "plants" in history[-1]["text"]
    assert phone.call("history?sid=" + other) == []


def test_it_is_there_when_the_app_was_closed_and_the_core_restarted(app, monkeypatch):
    phone, chats = _account(app, "closed")
    sid = phone.call("new", {})["sid"]
    with phone.events() as stream:
        stream.next()
        turn(phone, sid, "hello", stream)
    _task(sid, notify=False)
    _run_due(chats)
    app.start(phone)  # a new core for the same account
    assert "Water the plants." in phone.call("history?sid=" + sid)[-1]["text"]
    # the job's words stay out of what the model is sent
    with phone.events() as stream:
        stream.next()
        turn(phone, sid, "and now?", stream)
    assert "Water the plants." not in str(app.prompts[-1])


def test_a_deleted_chat_gets_nothing_and_another_accounts_chat_is_not_reached(app, monkeypatch):
    other = Phone(app.server)
    other.signup("neighbour")
    app.start(other)
    theirs = other.call("new", {})["sid"]
    phone, chats = _account(app, "gone")
    sid = phone.call("new", {})["sid"]
    phone.call("session/delete", {"id": sid})
    for chat in (sid, theirs, "../evil"):
        chats.report(chat, "secret")
    assert chats.db.execute("SELECT count(*) FROM reports").fetchone()[0] == 0


def test_the_schedule_tool_notes_the_chat_it_was_used_in(tmp_path):
    ctx = ToolContext(cwd=tmp_path, config=Config({}))
    ctx.state["session_id"] = "20261227-100000-ab12"
    Schedule().run(ctx, "add", cron="0 9 * * *", prompt="weather")
    assert [t.chat for t in TaskStore().tasks] == ["20261227-100000-ab12"]


def test_a_cloud_chat_cannot_make_a_reminder_by_default(app, monkeypatch):
    """What the server refuses stays refused: adding a job needs an approval, and a cloud chat has no card for one."""
    phone, chats = _account(app, "refused")
    sid = phone.call("new", {})["sid"]
    calls = []

    def script(model, messages, on_delta, cancel):
        if calls:
            return ChatResult({"role": "assistant", "content": "ok"}, "test", model)
        calls.append(1)
        return ChatResult({"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "schedule", "arguments": '{"action": "add", "cron": "0 9 * * *", "prompt": "x"}'}}]}, "test", model)

    app.script["remind me"] = script
    with phone.events() as stream:
        stream.next()
        turn(phone, sid, "remind me", stream)
    assert calls and TaskStore().tasks == []
    # and the server's cloud process refuses the tool itself, whatever was approved (alice/workspace.py)
    monkeypatch.setenv("ALICE_HOST", hosts.CLOUD)
    monkeypatch.setenv("ALICE_ACCOUNT", phone.account)
    with pytest.raises(ToolError, match="not available in a cloud workspace"):
        Schedule().run(chats._chat(sid).ctx, "add", cron="0 9 * * *", prompt="x")
