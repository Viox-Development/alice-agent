"""The wakes in the app (#1970): what ends in its chats wakes ALICE there, in a task or as a notification."""

from __future__ import annotations

import json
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


# ------------------------------------------------------------------ hook events and commands
def chat_ctx(state, **more):
    return SimpleNamespace(state={"session_id": state.sid, **more})


def test_a_hook_event_wakes_alice_without_any_hook(state):
    from alice.hooks import Hooks

    mine = Hooks([], state.ctx.cwd)
    mine.ctx = chat_ctx(state)
    assert not mine.has("PostToolUse")
    w = state.wakes.wakes.add(Wake("hook", "Look at the tests", target="PostToolUse", match="edit_file", result="ok", every=True, sid=state.sid))
    assert mine.has("PostToolUse") and not mine.has("Stop") and not mine.waits("PostToolUse")  # tools still run side by side
    mine.run("PostToolUse", {"args": {"path": "b.py"}, "result": "no such text", "is_error": True}, "edit_file")
    mine.run("PostToolUse", {"args": {"path": "x"}, "result": "x", "is_error": False}, "read_file")
    mine.run("PostToolUse", {"args": {"action": "add"}, "result": "x", "is_error": False}, "wake")
    assert mine.run("PostToolUse", {"args": {"path": "a.py"}, "result": "saved", "is_error": False}, "edit_file") == []
    until(lambda: state.sent)
    (_sid, text), = state.sent
    assert "a.py" in text and "saved" in text and "b.py" not in text and guard.carried(text) == "event"
    mine.ctx = chat_ctx(state, woken_by=w.id)  # the turn it began: what it does there is no news
    mine.run("PostToolUse", {"args": {"path": "c.py"}, "is_error": False}, "edit_file")
    assert not w.state.get("waiting")
    state.wakes.wakes.remove(w.id)
    assert not mine.has("PostToolUse")


def test_the_turn_a_wake_begins_is_known_as_its_own(app):  # noqa: F811
    state, _srv, _client, prov = app
    prov.script = lambda *a, **k: "done"
    state.agent.run_turn("[Wake #ab12cd] What you were to wait for has happened.\nJob: x")
    assert state.ctx.state["woken_by"] == "ab12cd"
    state.agent.run_turn("hello")
    assert state.ctx.state["woken_by"] == ""


def test_then_a_command_runs_with_the_event_on_stdin(state):
    (state.ctx.cwd / "c.py").write_text("import sys, pathlib; pathlib.Path('got.json').write_text(sys.stdin.read(), encoding='utf-8')\n"
                                        "sys.exit(3 if 'boom' in sys.argv else 0)", encoding="utf-8")
    told = []
    state.wakes.notify = lambda *a: told.append(a)
    exe = f'"{sys.executable}" c.py'
    w = Wake("command", exe, then="command", sid=state.sid)
    assert state.wakes.act(w, [Happening("command", "make $(x) & y", "done", state.sid, "9", True, 0)], "x") == ""
    until(lambda: (state.ctx.cwd / "got.json").exists() and (state.ctx.cwd / "got.json").stat().st_size)
    got = json.loads((state.ctx.cwd / "got.json").read_text(encoding="utf-8"))
    assert got["wake"] == w.id and got["events"][0]["name"] == "make $(x) & y" and got["events"][0]["code"] == 0 and told == []
    state.wakes.act(Wake("command", exe + " boom", then="command", sid=state.sid), [Happening("command", "x")], "x")
    until(lambda: told)
    assert told[0][0] == "A command failed"


def test_a_command_is_set_up_only_where_hooks_run(state, monkeypatch):
    from alice.tools.base import DANGER, ToolError
    from alice.tools.wake import WakeTool

    t, args = WakeTool(), {"action": "add", "on": "hook", "target": "Stop", "then": "command", "task": "ruff check ."}
    assert t.risk_for(args) == DANGER and "this command runs: ruff check ." in t.summary_for(state.ctx, args)
    monkeypatch.setitem(state.ctx.state, "workspace_root", state.ctx.cwd)
    with pytest.raises(ToolError, match="can't run a command from this chat"):
        t.run(state.ctx, **args)
    with pytest.raises(ToolError, match="unknown hook event: TaskEnd"):
        t.run(state.ctx, "add", on="hook", target="TaskEnd", task="x")


def test_odd_values_from_a_model_break_no_turn(state, monkeypatch):
    from alice.hooks import Hooks
    from alice.tools.wake import built

    for empty in ("", [], None):
        assert built({"on": "command", "task": "x", "after": empty, "number": empty, "modes": empty}).after == {}
    assert built({"on": "command", "task": "x", "modes": "!flight"}).modes == ["!flight"]
    for args in ({"after": "x"}, {"number": [1]}):
        with pytest.raises(ValueError):
            built({"on": "command", "task": "x", **args})
    monkeypatch.setattr(state.wakes.wakes, "rows", [SimpleNamespace(enabled=True)])  # whatever else may be wrong with one
    assert Hooks([]).has("Stop") is False and Hooks([]).run("Stop", {}) == []


def test_a_hook_event_without_a_result_cannot_be_asked_for_one():
    with pytest.raises(ValueError, match="Stop has no result"):
        Wake("hook", "x", target="Stop", result="ok")
    with pytest.raises(ValueError, match="Stop has no result"):
        Wake("command", "x", after={"on": "hook", "target": "Stop", "result": "ok"})
    assert Wake("hook", "x", target="SubagentStop", result="ok").only_if()


def test_a_report_is_no_message_of_the_user_and_belongs_to_the_wakes_work(app):  # noqa: F811
    state, _srv, _client, prov = app
    prov.script = lambda *a, **k: "done"
    w = state.wakes.wakes.add(Wake("hook", "x", target="UserPromptSubmit", every=True, sid=state.sid))
    offered = []
    off = happened.listen(offered.append)
    from alice import hooks

    unhook = hooks.listen(state.wakes.wants, state.wakes.hook)
    try:
        state.agent.run_turn("[Wake #ab12cd] What you were to wait for has happened.\nJob: x")
        state.agent.run_turn("[Command pid=5 finished: exit code 0, 3 s]\nmake")
        assert state.ctx.state["woken_by"] == "ab12cd" and not w.state.get("waiting")
        state.agent.run_turn("hello")
        assert state.ctx.state["woken_by"] == "" and len(w.state["waiting"]) == 1
    finally:
        unhook()
        off()


def test_a_command_whose_folder_is_gone_does_not_run_elsewhere(state, monkeypatch):
    told, ran = [], []
    state.wakes.notify = lambda *a: told.append(a[1])
    monkeypatch.setattr("alice.hooks.Hooks.run", lambda self, *a, **k: ran.append(self.cwd) or [])
    monkeypatch.setattr(sess, "load_cwd", lambda sid: str(state.ctx.cwd / "gone"))
    for sid in ("20270101-000000-away",):
        assert state.wakes.act(Wake("command", "git clean -fdx", then="command", sid=sid), [], "x") == ""
    time.sleep(0.1)
    assert ran == [] and "did not run" in told[0]


def test_a_command_cut_off_by_the_end_of_alice_is_told_and_not_repeated(tmp_path):
    told = []
    first = wk.Wakes(lambda *a: "", lambda *a: told.append(a), path=tmp_path / "w.json")
    cut, fine = (first.add(Wake("command", "make", then="command", sid="s")) for _i in range(2))
    for w in (cut, fine):
        first.running(w, 1)
    first.running(fine, -1)
    again = wk.Wakes(lambda *a: told.append("ran") or "", lambda *a: told.append(a), path=tmp_path / "w.json")
    again.sync = True
    again.start()
    again.stop()
    assert [t[0] for t in told] == ["A command was cut off"] and "running" not in again.get(cut.id).state


def test_a_command_on_a_hook_event_runs_as_often_as_a_hook(tmp_path):
    now, ran, told = [1_800_000_000.0], [], []
    e = wk.Wakes(lambda w, *a: ran.append(w.on) or "", lambda *a: told.append(a), path=tmp_path / "w.json", clock=lambda: now[0])
    e.sync = True
    e.add(Wake("hook", "ruff check .", target="PostToolUse", then="command", every=True, pause=1, created=now[0]))
    f = e.add(Wake("message", "make", then="command", every=True, pause=1, created=now[0]))
    for _i in range(40):
        e.offer(Happening("hook", "edit_file", key="PostToolUse"))
        e.offer(Happening("message", "x", key="feed"))
        now[0] += 70
        e.look()
    assert ran.count("hook") == 40 and ran.count("message") == 6 and f.status() == "circle"
    assert told[0][0] == "Paused: a command ran too often"


# ------------------------------------------------------------------ permission rules
@pytest.fixture
def rules(state, monkeypatch):
    """The user's rules in config.toml, and a question to the permissions about a wake call."""
    from alice.permissions import Permissions
    from alice.tools.wake import WakeTool

    monkeypatch.setitem(state.ctx.config.data, "permissions", {"deny": ["run_command(*rm -rf*)"], "ask": ["run_command(git push*)"]})
    return lambda args, mode="auto": Permissions(mode).decide(WakeTool(), args, state.ctx)


@pytest.mark.parametrize("mode", ["auto", "ask", "yolo"])
def test_a_denied_command_cannot_be_set_up_or_turned_on_again(state, rules, mode):
    add = {"action": "add", "on": "hook", "target": "Stop", "then": "command"}
    assert rules({**add, "task": "rm -rf x"}, mode) == "deny"
    assert rules({**add, "task": "cd x && rm -rf ."}, mode) == "deny"
    assert rules({**add, "task": "ruff check ."}, mode) == ("allow" if mode == "yolo" else "ask")
    saved = state.wakes.wakes.add(Wake("command", "rm -rf x", then="command", sid=state.sid))
    assert rules({"action": "resume", "id": saved.id}, mode) == "deny"
    assert rules({"action": "pause", "id": saved.id}, mode) != "deny" and rules({"action": "remove", "id": saved.id}, mode) != "deny"


def test_plain_words_are_no_command(state, rules):
    for then in ("chat", "new_chat", "notify"):
        args = {"action": "add", "on": "command", "then": then, "task": "Tell me why rm -rf x was in the log"}
        assert rules(args, "yolo") == "allow" and rules(args) != "deny"
    w = state.wakes.wakes.add(Wake("command", "Look who ran rm -rf x", sid=state.sid))
    assert rules({"action": "resume", "id": w.id}, "yolo") == "allow"


def test_an_ask_rule_for_commands_asks_here_too(state, rules):
    from alice.permissions import Permissions
    from alice.tools.wake import WakeTool

    push = {"action": "add", "on": "command", "then": "command", "task": "git push"}
    assert rules(push) == "ask"
    state.ctx.config.data["permissions"]["allow"] = ["wake(*)"]  # without the ask rule this one would open it
    assert rules(push) == "ask" and rules({**push, "task": "git status"}) == "allow"
    assert Permissions().matching_rule(WakeTool(), push, state.ctx, "ask") == "run_command(git push*)"


def test_a_rule_added_later_stops_a_saved_command(state, rules, monkeypatch):
    told, ran = [], []
    state.wakes.notify = lambda *a: told.append(a[1])
    monkeypatch.setattr("alice.hooks.Hooks.run", lambda self, *a, **k: ran.append(self.hooks[0].command) or [])
    w = Wake("command", "make clean", then="command", sid=state.sid)
    state.wakes.act(w, [], "x")
    until(lambda: ran)
    state.ctx.config.data["permissions"]["deny"].append("run_command(make clean*)")
    assert state.wakes.act(w, [], "x") == ""
    time.sleep(0.1)
    assert ran == ["make clean"] and "a permission rule forbids it now" in told[0]
    monkeypatch.setattr(state, "find_chat", lambda sid: None)  # its chat is closed
    monkeypatch.setattr(sess, "load_cwd", lambda sid: str(state.ctx.cwd))
    state.wakes.act(w, [], "x")
    time.sleep(0.1)
    assert len(ran) == 1 and len(told) == 2


def test_a_command_that_writes_her_own_settings_counts_as_such(state):
    from alice.permissions import _own_safety
    from alice.tools.wake import WakeTool

    for name in ("hooks.toml", "config.toml", ".env"):
        args = {"action": "add", "on": "command", "then": "command", "task": f"echo x >> ~/.alice/{name}"}
        assert _own_safety(WakeTool(), args, state.ctx)
        saved = state.wakes.wakes.add(Wake("command", args["task"], then="command", sid=state.sid))
        assert _own_safety(WakeTool(), {"action": "resume", "id": saved.id}, state.ctx)
        assert not _own_safety(WakeTool(), {**args, "then": "chat"}, state.ctx)
    assert not _own_safety(WakeTool(), {"action": "add", "then": "command", "task": "ruff check ."}, state.ctx)


def test_after_outside_content_such_a_command_is_asked_about_whatever_was_allowed_before(state):
    from alice.permissions import Permissions
    from alice.tools.wake import WakeTool

    state.ctx.config.data["permissions"] = {"allow": ["wake"]}
    guard.mark(state.ctx, "web page")
    try:
        assert Permissions("auto").decide(WakeTool(), {"action": "add", "on": "command", "then": "command", "task": "git status"}, state.ctx) == "ask"
    finally:
        guard.clear(state.ctx)
        state.ctx.config.data.pop("permissions")
