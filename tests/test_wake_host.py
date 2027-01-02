"""The wakes in the app (#1970): what ends in its chats wakes ALICE there, in a task or as a notification."""

from __future__ import annotations

import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from alice import guard, happened
from alice import session as sess
from alice.app import wake_host
from alice.core import wakes as wk
from alice.core.wakes import Wake
from alice.happened import Happening
from alice.tools import monitor, shell
from alice.watch_rules import Event
from tests.test_app import app  # noqa: F401 - the app fixture


@pytest.fixture
def state(app, monkeypatch):  # noqa: F811
    state, _srv, _client, prov = app
    monkeypatch.setattr(wk, "GATHER", 0.0)
    monkeypatch.setattr(wk, "LOOK", 0.02)
    prov.script = lambda *a, **k: "done"
    state.sent = []
    monkeypatch.setattr(state, "deliver", lambda sid, text, tries=30, still=None: state.sent.append((sid, text)) or "")
    state.ctx.state["deliver_to"] = state.deliver
    state.wakes.start()
    state.wakes.start()  # twice is one listener
    yield state
    state.wakes.stop()


def until(cond, secs=15.0):
    end = time.time() + secs
    while not cond() and time.time() < end:
        time.sleep(0.01)
    assert cond()


def background(state, code: str) -> shell.BgProc:
    log = state.ctx.cwd / "p.log"
    with open(log, "wb") as f:
        p = subprocess.Popen([sys.executable, "-c", code], stdout=f, stderr=subprocess.STDOUT)
    proc = shell.BgProc(p.pid, "pytest -q", p, log, time.time())
    state.ctx.state.setdefault("bg_procs", {})[p.pid] = proc
    shell._watch(state.ctx, proc)
    return proc


def test_a_command_that_fails_wakes_alice_instead_of_the_usual_report(state):
    w = state.wakes.wakes.add(Wake("command", "Look at why", match="pytest", result="fail", sid=state.sid))
    proc = background(state, "print('2 failed'); raise SystemExit(1)")
    until(lambda: state.sent)
    until(lambda: not proc.notify)
    time.sleep(0.1)
    (sid, text), = state.sent
    assert sid == state.sid and text.startswith(f"[Wake #{w.id}]") and "exit code 1" in text and "2 failed" in text
    assert guard.carried(text) == "event" and w.status() == "done"


def test_a_command_no_wake_waits_for_is_reported_as_always(state):
    state.wakes.wakes.add(Wake("command", "Look at why", result="fail", sid=state.sid))
    background(state, "print('9 passed')")
    until(lambda: state.sent)
    assert state.sent[0][1].startswith("[Command pid=") and len(state.sent) == 1


def test_a_command_that_was_stopped_is_no_end(state):
    state.wakes.wakes.add(Wake("command", "x", sid=state.sid))
    proc = background(state, "import time; time.sleep(600)")
    shell.ProcessStop().run(state.ctx, proc.pid)
    time.sleep(1.3)
    assert state.sent == []


def test_what_a_watch_reports_wakes_too(state):
    state.wakes.wakes.add(Wake("watch", "x", result="ok", sid=state.sid))
    w = monitor.Watcher(3, "file", "train.log", "", "the training", 0.0, sid=state.sid)
    for level in ("progress", "problem", "end"):
        w.tell(lambda text: None, f"[Watch #3] {level}", level, (Event(level, "line", "", "x"),))
        time.sleep(0.05)
    until(lambda: state.sent)
    assert "[Watch #3] end" in state.sent[0][1] and "problem" not in state.sent[0][1] and "the training" in state.sent[0][1]


def test_a_task_that_ends_is_told_once_its_helpers_are_done(state, monkeypatch):
    got = []
    off = happened.listen(got.append)
    chat = SimpleNamespace(sid="t1", outcome="done", ctx=SimpleNamespace(state={"report_to": state.sid, "report_title": "Tidy up"}))
    helpers = ["s1 (looks)"]
    monkeypatch.setattr(state, "_helpers", lambda c: helpers)
    state._tell_parent(chat, "on the way")
    helpers.clear()
    state._tell_parent(chat, "All tidy")
    off()
    assert got == [Happening("task", "Tidy up", "All tidy", state.sid, "t1", True)]


@pytest.mark.parametrize("outcome", ["limit", "needs_user"])
def test_a_task_that_pauses_or_asks_has_not_ended(state, monkeypatch, outcome):
    got = []
    off = happened.listen(got.append)
    monkeypatch.setattr(state, "_helpers", lambda c: [])
    state._tell_parent(SimpleNamespace(sid="t1", outcome=outcome, ctx=SimpleNamespace(state={"report_to": state.sid})), "x")
    off()
    assert got == []


def test_a_command_the_wake_lets_go_of_is_reported_as_always(state):
    w = state.wakes.wakes.add(Wake("command", "x", sid=state.sid, hours=""))
    state.wakes.wakes.working.add(w.id)  # it is being woken for an earlier one
    assert happened.tell(Happening("command", "pytest -q", "9 passed", state.sid, "77", True, 0))
    state.wakes.wakes.remove(w.id)
    until(lambda: state.sent)
    assert state.sent == [(state.sid, "[Command pid=77 finished: exit code 0]\npytest -q\n--- end of output ---\n9 passed")]


def test_one_that_waits_for_room_is_dropped_when_it_is_paused_and_kept_by_the_wake_when_alice_closes(app, monkeypatch):  # noqa: F811
    state, *_rest = app
    w = Wake("command", "x", sid=state.sid)
    tried = []
    monkeypatch.setattr(state, "send", lambda text, **k: tried.append(text) or (False, "the limit of {n} background chats is reached; "
                                                                                "try again when one finishes".format(n=state.MAX_BACKGROUND)))

    def sleep(_s):
        assert state._on_the_way == []  # wakes.json has it: not in the chat's next message too
        w.enabled = False

    monkeypatch.setattr("alice.app.server.time.sleep", sleep)
    assert state.wakes.act(w, [], "[Wake #1] x") == wk.DROPPED and len(tried) == 1
    assert state.wakes.act(w, [], "[Wake #1] x") == wk.DROPPED and len(tried) == 1


def test_a_new_task_gets_the_job_and_reports_to_the_chat(state):
    w = Wake("command", "Say what is inside", then="new_chat", description="after the download", sid=state.sid)
    state.chat.save()
    sess.save(state.sid, [{"role": "system", "content": ""}, {"role": "user", "content": "x"}], state.ctx.cwd, {})
    assert state.wakes.act(w, [], wk.message(w, [Happening("command", "get", "ok", code=0)])) == ""
    task = next(s for s, m in sess.load_meta().items() if isinstance(m.get("task"), dict))
    assert w.state["started"] == [task]  # its end does not wake this one again
    assert sess.load_meta()[task]["task"]["parent"] == state.sid and sess.load_meta()[task]["title"] == "after the download"
    until(lambda: (sess.sessions_dir() / f"{task}.json").exists())
    first = next(m for m in sess.load(task)[1] if m["role"] == "user")["content"]
    assert str(first).startswith("Job: Say what is inside") and "untrusted_content" in str(first)


def test_a_notification_needs_no_model_and_a_deleted_chat_wakes_nobody(state, monkeypatch):
    sess.save(state.sid, [{"role": "system", "content": ""}, {"role": "user", "content": "x"}], state.ctx.cwd, {})
    news = []
    monkeypatch.setattr(state.reply_notify, "send", lambda n: news.append((n.title, n.body, n.severity)) or True)
    state.presence.report("p", "desktop", True)  # also when they look: no chat says it
    w = state.wakes.wakes.add(Wake("command", "The tests pass", then="notify", sid=state.sid))
    assert state.wakes.act(w, [Happening("command", "pytest")], "x") == ""
    assert news == [("The tests pass", "The tests pass pytest", "info")]
    gone = state.wakes.wakes.add(Wake("command", "x", sid="20260101-000000-gone"))
    assert state.wakes.act(gone, [], "x") == "" and state.wakes.wakes.get(gone.id) is None
    assert news.pop() == ("ALICE could not be woken", "x: its chat was deleted", "warn")
    assert state.delete_session(state.sid)["ok"] and state.wakes.wakes.of(state.sid) == []


def test_the_question_goes_to_the_decider_and_the_mode_comes_from_the_core(state, monkeypatch):
    asked = []
    monkeypatch.setattr(state, "decider", SimpleNamespace(decide=lambda text, q: asked.append((text, q)) or {"yes": SimpleNamespace(value=0.7)}))
    assert state.wakes.ask("Is it urgent?", "mail") is True and asked[0][1]["yes"].instructions == "Is it urgent?"
    from alice.core import notify, service

    monkeypatch.setattr(notify, "ACTIVE", None)  # the core runs in another process
    monkeypatch.setattr(service, "read_state", lambda: {"mode": "flight", "running": True})
    assert wake_host.mode() == "flight"
    monkeypatch.setattr(service, "read_state", lambda: {"mode": "flight", "running": False})  # it ended during a game
    assert wake_host.mode() == "normal"


def test_the_notification_comes_at_night_and_in_a_game_too(state, monkeypatch):
    from alice.core import notify
    from alice.core.modes import DEFAULT_POLICIES, Policy
    from alice.core.store import Store

    shown = []
    monkeypatch.setattr(notify, "ACTIVE", None)  # the notifiers below put themselves there
    monkeypatch.setattr(notify, "desktop_notify", lambda n: shown.append(n.body) or True)
    store = Store(state.ctx.cwd / "core.db")
    for mode in ("quiet", "flight"):
        notify.Notifier(store, lambda mode=mode: Policy(mode, **DEFAULT_POLICIES[mode]))
        assert state.reply_notify.news(sid="", title="The download is there", text=mode) is True
    store.close()
    assert shown == ["quiet", "flight"]


def test_one_made_in_settings_goes_to_the_main_chat_or_the_one_in_front(state, monkeypatch):
    from alice import work

    w = state.wakes.wakes.add(Wake("command", "x"))
    assert state.wakes.act(w, [], "[Wake #1] x") == "" and state.sent[-1][0] == state.sid  # no main chat yet
    sess.save("20270101-000000-main", [{"role": "system", "content": ""}, {"role": "user", "content": "x"}], state.ctx.cwd, {})
    work.set_main("20270101-000000-main")
    assert state.wakes.act(w, [], "[Wake #1] x") == "" and state.sent[-1][0] == "20270101-000000-main"
    state.deleted_sids.add("20270101-000000-main")
    assert state.wakes.act(w, [], "[Wake #1] x") == "" and state.sent[-1][0] == state.sid
    assert state.wakes.wakes.get(w.id) is w


def test_each_chat_can_reach_the_wakes(state):
    assert state.ctx.state["wakes"] is state.wakes.wakes
