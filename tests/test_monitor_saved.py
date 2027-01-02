"""The app's watches outlive ALICE (#1968): they go on from where they were, say so when they can't, and a saved command never
runs with more rights than the chat had when the user allowed it."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import sandbox, watch_store
from alice import guard as outside
from alice.app.watches import Watches
from alice.permissions import Permissions
from alice.tools import monitor as mon
from alice.tools.base import ToolContext
from alice.tools.monitor import Monitor
from tests.conftest import make_config
from tests.test_app import app  # noqa: F401 - the app fixture

SID = "20270102-120000-abcd"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """The loop looks again at once, and nothing of one test is left for the next."""
    real = threading.Event.wait
    monkeypatch.setattr(threading.Event, "wait", lambda self, t=None: real(self, 0.005 if t == 1.0 else t))
    monkeypatch.setattr(mon, "KEEP_EVERY", 0.0)
    yield
    mon.pause_all(5)


class Chat:
    """The app as a watch sees it: where messages go."""

    def __init__(self, workdir, **agent):
        self.cfg = make_config({"brain": ["a:m"]})
        self.cfg.data.setdefault("agent", {}).update(agent)
        self.got: list[tuple[str, str]] = []
        self.new = threading.Event()
        self.ctx = ToolContext(cwd=workdir, config=self.cfg)
        self.ctx.state.update(session_id=SID, deliver_to=self.deliver)

    def deliver(self, sid, text):
        self.got.append((sid, text))
        self.new.set()
        return ""

    def start(self, **kw):
        Monitor().run(self.ctx, "start", **kw)
        return mon.running(SID)[-1]

    def restart(self, gone=lambda sid: False):
        mon.pause_all(5)
        mon._chats.clear()
        for row in watch_store.load():  # the next ALICE is another process
            watch_store.put({**row, "owner": [os.getpid() + 1, 1.0]})
        mon.resume_saved(self.cfg, self.deliver, gone)
        return mon.running(SID)

    def said(self, n=1):
        end = time.time() + 10
        while len(self.got) < n and time.time() < end:
            self.new.wait(0.2)
            self.new.clear()
        assert len(self.got) == n, self.got
        return self.got[-1][1]


def until(cond):
    end = time.time() + 10
    while not cond() and time.time() < end:
        time.sleep(0.01)
    assert cond()


def add(log, text):
    with open(log, "a", encoding="utf-8", newline="\n") as f:
        f.write(text)


# ------------------------------------------------------------------------------------------------ going on
def test_a_log_is_read_on_from_where_it_was(workdir):
    chat, log = Chat(workdir), workdir / "train.log"
    add(log, "epoch 1 done\n")
    w = chat.start(kind="file", target="train.log", progress=r"epoch \d+ done", until="^EXIT", note="sum it up",
                   rules=[{"pattern": r"speed (\d+)", "below": 70, "times": 4}])
    add(log, "speed 38\nspeed 38\nspee")
    until(lambda: w.guard.rest == "spee")
    mon.pause_all(5)
    add(log, "d 38\nepoch 2 done\nspeed 38\n")  # while ALICE is away
    again, = chat.restart()
    assert again is not w and again.id == w.id and again.deadline == w.deadline
    first = chat.said()
    assert "epoch 2 done" in first and "4 times in a row: it is 38" in first and "epoch 1" not in first and "sum it up" in first
    add(log, "EXIT 0\n")
    assert "finished" in chat.said(2)
    until(lambda: watch_store.load() == [])
    assert {sid for sid, _text in chat.got} == {SID}


def test_a_plain_watch_goes_on_too_and_new_ones_get_new_numbers(workdir):
    chat, log = Chat(workdir), workdir / "a.log"
    w = chat.start(kind="file", target="a.log", pattern="ready")
    assert chat.restart()[0].id == w.id
    assert chat.start(kind="file", target="b.log", pattern="x").id > w.id
    add(log, "ready\n")
    assert f"[Watch #{w.id}] file a.log: /ready/ seen.\nready" == chat.said()


def test_a_log_that_was_replaced_is_read_from_its_start(workdir):
    chat, log = Chat(workdir), workdir / "a.log"
    add(log, "old run, line one\n")
    chat.start(kind="file", target="a.log", pattern="done")
    mon.pause_all(5)
    log.write_text("new run: done at once, and then a lot more than the old log had\n", encoding="utf-8")
    chat.restart()
    assert "new run: done at once" in chat.said()


def test_a_watch_whose_time_ran_out_meanwhile_still_reads_what_came(workdir):
    chat, log = Chat(workdir), workdir / "a.log"
    chat.start(kind="file", target="a.log", until="^EXIT")
    mon.pause_all(5)
    row, = watch_store.load()
    watch_store.put({**row, "deadline": time.time() - 60})
    add(log, "EXIT\n")
    chat.restart()
    assert "finished: the job has ended" in chat.said()


def test_silence_goes_on_counting_while_alice_is_away_and_is_told_once(workdir):
    chat = Chat(workdir)
    chat.start(kind="file", target="a.log", quiet_minutes=5)
    mon.pause_all(5)
    row, = watch_store.load()
    row["guard"]["last_new"] = time.time() - 3600
    watch_store.put(row)
    w, = chat.restart()
    assert "no new output for 60 min" in chat.said()
    until(lambda: watch_store.load()[0]["guard"]["silent"])
    w, = chat.restart()
    assert w.guard.silent and len(chat.got) == 1


def test_what_is_seen_while_alice_closes_is_told_at_the_next_start(workdir, monkeypatch):
    """The answer of a slow command can come when nobody takes messages any more."""
    asked, go = threading.Event(), threading.Event()

    def run(argv, **kw):
        asked.set()
        assert go.wait(10)
        return mon.subprocess.CompletedProcess(argv, 0, b"checks passed\n", b"")

    monkeypatch.setattr(mon, "_run", run)
    for kw in ({"pattern": "passed"}, {"pattern": "passed", "once": True, "problem": "fail"}):
        chat = Chat(workdir)
        w = chat.start(kind="command", target="gh pr checks 42", **kw)
        assert asked.wait(10)
        mon.pause_all(0)
        go.set()
        w.thread.join(10)
        assert chat.got == [] and [r["id"] for r in watch_store.load()] == [w.id]
        chat.restart()
        assert "checks passed" in chat.said()
        until(lambda: watch_store.load() == [])
        asked.clear()
        go.clear()


def test_a_watch_alice_did_not_survive_is_not_started_again_and_again(workdir, monkeypatch):
    chat = Chat(workdir)
    chat.start(kind="file", target="a.log", pattern="x")
    until(lambda: watch_store.load()[0]["trying"] is False)
    w, = chat.restart()
    until(lambda: watch_store.load()[0]["trying"] is False)  # its first look went well
    mon.pause_all(5)
    row, = watch_store.load()
    watch_store.put({**row, "trying": True})
    assert chat.restart() == [] and watch_store.load() == []
    assert "Check its patterns" in chat.said()
    saved = []
    monkeypatch.setattr(mon.watch_store, "put", lambda r: saved.append(r["trying"]))
    monkeypatch.setattr(mon.watch_store, "load", lambda: [{**row, "trying": False}])
    mon.resume_saved(chat.cfg, chat.deliver)
    until(lambda: len(saved) > 2)
    assert saved[0] is True and not any(saved[1:])


# ------------------------------------------------------------------------------------------------ what can't go on
def test_a_process_is_not_watched_any_more_and_the_chat_is_told(workdir, monkeypatch):
    chat, log = Chat(workdir), workdir / "p.log"
    add(log, "step 1\nstep 2\n")
    began = {7: 50.0}
    monkeypatch.setattr(watch_store, "began", lambda pid: began.get(pid, 0.0))
    chat.ctx.state["bg_procs"] = {7: SimpleNamespace(notify=True, log=log, err=None, popen=SimpleNamespace(poll=lambda: None))}
    w = chat.start(kind="process", target="7", quiet_minutes=5, note="then start the test")
    assert chat.restart() == [] and watch_store.load() == []
    text = chat.said()
    assert text.startswith(f"[Watch #{w.id}] process 7: PROBLEM: ALICE was started again and this watch could not go on: ")
    assert "still running, but its end can't be seen" in text and str(log) in text and "kind=file can watch that" in text
    assert "step 1\nstep 2" in text and text.endswith("Note: then start the test")
    chat.start(kind="process", target="7")
    began[7] = 900.0  # the pid belongs to another program now
    chat.restart()
    assert "not running any more, and how it ended is not known" in chat.said(2)


def test_a_log_or_folder_that_is_gone_is_told(workdir):
    chat, log = Chat(workdir), workdir / "a.log"
    add(log, "x\n")
    chat.start(kind="file", target="a.log", pattern="y")
    mon.pause_all(5)
    log.unlink()
    assert chat.restart() == []
    assert "the file is gone" in chat.said()


def test_rows_nobody_needs_are_dropped_and_a_broken_one_stops_no_other(workdir):
    chat = Chat(workdir)
    chat.start(kind="file", target="a.log", pattern="y")
    assert chat.restart(gone=lambda sid: True) == [] and watch_store.load() == [] and chat.got == []
    chat.start(kind="file", target="a.log", pattern="y")
    mon.pause_all(5)
    watch_store.put({"id": 900, "sid": SID, "kind": "file"})
    w, = chat.restart()
    assert [r["id"] for r in watch_store.load()] == [w.id]
    assert "[Watch #900] PROBLEM" in chat.said() and "can't be read" in chat.got[0][1]
    mon.resume_saved(chat.cfg, chat.deliver)  # asked twice: the one that runs already isn't started again
    assert mon.running(SID) == [w]


def test_another_alice_that_still_runs_keeps_its_watches(workdir, monkeypatch):
    row = {"id": 1, "owner": [4321, 77.0], "paused": False}
    monkeypatch.setattr(watch_store, "began", lambda pid: 77.5)
    assert watch_store.held_elsewhere(row)
    assert not watch_store.held_elsewhere({**row, "paused": True}) and not watch_store.held_elsewhere({"id": 1})
    monkeypatch.setattr(watch_store, "began", lambda pid: 0.0)
    assert not watch_store.held_elsewhere(row)


def test_a_broken_store_does_not_keep_the_app_from_starting(workdir):
    chat = Chat(workdir)
    watch_store.put({"id": 1, "sid": SID, "owner": ["x", "y"]})
    watches = Watches(SimpleNamespace(cfg=chat.cfg, deliver=chat.deliver, _gone=lambda sid: False))
    watches.start()
    watches.stop()
    assert mon.running(SID) == [] and mon._observers == []


def test_a_store_that_cannot_be_read_is_not_written_over(workdir, monkeypatch):
    watch_store.put({"id": 1})
    watch_store.path().write_text("{broken", encoding="utf-8")
    assert watch_store.load() == []

    def locked(_path):
        raise OSError("locked")

    watch_store.put({"id": 1})
    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", locked)
        with pytest.raises(OSError):
            watch_store.put({"id": 2})
        with pytest.raises(OSError):
            watch_store.load()
    assert watch_store.load() == [{"id": 1}]


# ------------------------------------------------------------------------------------------------ rights of a saved command
@pytest.fixture
def commands(monkeypatch):
    """No command really runs; what would have been run is listed."""
    ran = []

    def run(argv, **kw):
        ran.append(argv)
        return mon.subprocess.CompletedProcess(argv, 0, b"pending\n", b"")

    monkeypatch.setattr(mon, "_run", run)
    monkeypatch.setattr(sandbox, "prepared", lambda argv, cwd, ctx, env: (argv, env))
    return ran


def test_a_command_goes_on_with_the_rights_it_had(workdir, commands):
    chat = Chat(workdir)
    chat.start(kind="command", target="gh pr checks 42", pattern="passed", once=False, every=5)
    until(lambda: commands)
    before = len(commands)
    w, = chat.restart()
    until(lambda: len(commands) > before)
    assert w.before == {"pending\n"} and chat.got == []


def refused(chat, commands):
    mon.pause_all(5)
    commands.clear()
    assert chat.restart() == [] and commands == []
    return chat.said()


def test_a_command_is_not_started_again_outside_the_sandbox_it_ran_in(workdir, commands, monkeypatch):
    monkeypatch.setattr(sandbox, "backend", lambda: ("fake", ""))
    monkeypatch.setattr(sandbox, "boxable", lambda folder: "")
    chat = Chat(workdir)
    outside.mark(chat.ctx, "web_fetch")
    chat.start(kind="command", target="gh pr checks 42", pattern="passed")
    w, = chat.restart()  # the same rights: it runs in the sandbox again
    assert w.rights == {"sandbox": True, "network": True, "outside": "web_fetch"}
    chat.cfg.agent["sandbox"] = "off"
    assert "it would run with more rights now than when it was allowed. Start a new watch" in refused(chat, commands)


def test_a_command_does_not_get_the_network_it_did_not_have(workdir, commands):
    chat = Chat(workdir, sandbox_network=False)
    chat.start(kind="command", target="gh pr checks 42", pattern="passed")
    chat.cfg.agent["sandbox_network"] = True
    assert "more rights now" in refused(chat, commands)


def test_a_dangerous_or_forbidden_command_is_not_started_again(workdir, commands):
    chat = Chat(workdir)
    chat.start(kind="command", target="rm -rf build; echo ok", pattern="passed")
    assert "it can change or delete things" in refused(chat, commands)
    chat.start(kind="command", target="gh pr checks 42", pattern="passed")
    chat.cfg.data["permissions"] = {"deny": ["run_command(gh *)"]}
    mon.pause_all(5)
    commands.clear()
    assert chat.restart() == [] and commands == [] and "a permission rule forbids it now" in chat.said(2)
    chat.cfg.data["permissions"] = {}
    chat.start(kind="command", target="gh pr checks 42", pattern="passed")
    chat.cfg.data["permissions"] = {"ask": ["run_command(gh *)"]}
    mon.pause_all(5)
    assert chat.restart() == [] and "wants a question before it runs" in chat.said(3)


def test_a_row_without_its_rights_runs_nothing(workdir, commands):
    chat = Chat(workdir)
    chat.start(kind="command", target="gh pr checks 42", pattern="passed")
    mon.pause_all(5)
    row, = watch_store.load()
    row.pop("rights")
    watch_store.put(row)
    assert "more rights" in refused(chat, commands)


def test_writing_a_watch_into_the_store_asks_first(workdir):
    from alice.tools.files import WriteFile

    args = {"path": str(watch_store.path()), "content": "[]"}
    assert Permissions("auto").decide(WriteFile(), args, Chat(workdir).ctx) == "ask"


# ------------------------------------------------------------------------------------------------ the chat and the app
def test_a_watch_reports_to_its_own_chat_whatever_the_window_shows(workdir):
    chat, log = Chat(workdir), workdir / "a.log"
    chat.start(kind="file", target="a.log", pattern="ready")
    chat.ctx.state["session_id"] = "20270102-130000-other"
    assert Monitor().run(chat.ctx, "list").text == "no watches running"
    add(log, "ready\n")
    chat.said()
    assert chat.got[0][0] == SID


def test_stop_and_a_deleted_chat_take_the_watch_off_the_disk(workdir):
    chat = Chat(workdir)
    w = chat.start(kind="file", target="a.log", pattern="x")
    chat.start(kind="file", target="b.log", pattern="x")
    Monitor().run(chat.ctx, "stop", id=w.id)
    assert [r["target"] for r in watch_store.load()] == ["b.log"]
    mon.stop_chat(SID)
    assert watch_store.load() == [] and mon.running(SID) == []


def test_a_save_that_is_under_way_does_not_bring_a_stopped_watch_back(workdir, monkeypatch):
    chat = Chat(workdir)
    w = chat.start(kind="file", target="a.log", pattern="x")
    saving, go = threading.Event(), threading.Event()
    real = watch_store.me

    def me():
        if threading.current_thread() is w.thread:
            saving.set()
            go.wait(10)
        return real()

    monkeypatch.setattr(watch_store, "me", me)
    assert saving.wait(10)
    monkeypatch.setattr(mon, "_forget", lambda wid, real=mon._forget: real(wid) if threading.current_thread() is not w.thread else None)
    Monitor().run(chat.ctx, "stop", id=w.id)
    go.set()
    w.thread.join(10)
    assert watch_store.load() == []


def test_the_store_is_plain_json_and_only_for_the_app(workdir):
    chat = Chat(workdir)
    chat.start(kind="file", target="a.log", pattern="x")
    assert json.loads(watch_store.path().read_text(encoding="utf-8"))[0]["pattern"] == "x"
    alone = ToolContext(cwd=workdir, config=chat.cfg)
    Monitor().run(alone, "start", kind="file", target="c.log", pattern="x")
    assert len(watch_store.load()) == 1
    Monitor().run(alone, "stop", id=next(iter(alone.state["monitors"])))


def test_a_problem_becomes_a_notification_and_progress_does_not(workdir):
    sent = []
    chat = Chat(workdir)
    state = SimpleNamespace(cfg=chat.cfg, deliver=chat.deliver, _gone=lambda sid: False,
                            reply_notify=SimpleNamespace(problem=lambda **kw: sent.append(kw)))
    watches = Watches(state)
    watches.start()
    watches.start()  # twice is still one listener
    try:
        chat.start(kind="file", target="train.log", problem="Error", progress="epoch", until="EXIT")
        add(workdir / "train.log", "epoch 1\n")
        chat.said()
        assert sent == []
        add(workdir / "train.log", "Error: disk full\n")
        chat.said(2)
        assert sent == [{"sid": SID, "title": "Problem: train.log", "text": "Error: disk full"}]
    finally:
        watches.stop()
    assert watch_store.load()[0]["paused"] is True and mon._observers == []


def test_deleting_a_chat_and_closing_the_app(app, workdir):  # noqa: F811
    from alice import session as sess

    state = app[0]
    sid = "20270102-140000-abcd"
    sess.save(sid, [{"role": "system", "content": ""}, {"role": "user", "content": "x"}], workdir, {})
    ctx = ToolContext(cwd=workdir, config=state.cfg)
    ctx.state.update(session_id=sid, deliver_to=state.deliver)
    Monitor().run(ctx, "start", kind="file", target="a.log", pattern="x")
    assert state.delete_session(sid)["ok"] and watch_store.load() == []
    ctx.state["session_id"] = state.sid
    Monitor().run(ctx, "start", kind="file", target="a.log", pattern="x")
    state.shutdown()
    assert [r["paused"] for r in watch_store.load()] == [True] and mon.running(state.sid) == []
