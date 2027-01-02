"""Hooks that only tell something (TaskEnd, SubagentStop, PermissionRequest, SessionEnd), background hooks and the run
history (#1969)."""

from __future__ import annotations

import json
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice import hook_runs, tools
from alice import hooks as hk
from alice.agent import NullUI
from alice.app.automations import Automations
from alice.tools import shell
from alice.tools.base import ToolContext, ToolError
from alice.tools.hooks_usage import HooksTool
from tests.conftest import FakeProvider, make_config
from tests.test_agent_internals import call, make_agent
from tests.test_subagent_options import _parent, _start
from tests.test_task_helpers_report import World, _wait

PYTHON = f'"{sys.executable}"'


@pytest.fixture
def ear(tmp_path):
    """A hook command that writes down the events it gets, and what it wrote."""
    script, out = tmp_path / "ear.py", tmp_path / "heard.jsonl"
    script.write_text("import sys\nline = sys.stdin.buffer.read().replace(b'\\n', b' ')\n"
                      f"open({str(out)!r}, 'ab').write(line + b'\\n')\n", encoding="utf-8")

    def heard(event: str, n: int = 1) -> list[dict]:
        rows = lambda: [r for r in map(json.loads, out.read_text("utf-8").splitlines() if out.exists() else [])  # noqa: E731
                        if r["event"] == event]
        _wait(lambda: len(rows()) >= n)
        return rows()

    heard.command = f'{PYTHON} "{script}"'
    heard.hook = lambda event, **kw: hk.Hook(event, heard.command, **kw)
    return heard


def idle() -> bool:
    return _wait(lambda: not hook_runs.later._jobs)


# ------------------------------------------------------------------------------------------------ the events
def test_a_finished_background_command_is_told(workdir, ear):
    agent, _, _ = make_agent(workdir)
    agent.hooks = hk.Hooks([ear.hook("TaskEnd")], workdir)
    amp = "& " if shell.IS_WIN else ""
    shell.RunCommand().run(agent.ctx, command=f"{amp}{PYTHON} -c \"print('built'); raise SystemExit(3)\"", background=True)
    (told,) = ear("TaskEnd")
    assert told["kind"] == "command" and told["code"] != 0 and told["ok"] is False and "built" in told["result"]


def test_a_command_that_was_stopped_did_not_end_by_itself(workdir, monkeypatch):
    told = []
    monkeypatch.setattr(hk, "tell", lambda ctx, event, payload, tool="": told.append(payload()["name"]))
    monkeypatch.setattr(shell, "kill_tree", lambda pid: gate.set())
    monkeypatch.setattr(shell, "_reap", lambda pop: None)
    for how in ("process_stop", "chat closed", "ends"):
        gate = threading.Event()
        ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
        pop = NS(wait=lambda g=gate: g.wait(10) and 0, poll=lambda g=gate: 0 if g.is_set() else None, pid=7, returncode=0)
        proc = shell.BgProc(7, how, pop, workdir / "none.log", time.time())
        ctx.state["bg_procs"] = {7: proc}
        shell._tell_hooks(ctx, proc)
        if how == "process_stop":
            shell.ProcessStop().run(ctx, 7)
        elif how == "chat closed":
            shell.cleanup(ctx)
        gate.set()
    assert _wait(lambda: told) and not _wait(lambda: len(told) > 1, 0.3) and told == ["ends"]


def test_a_finished_subagent_is_told(workdir, ear):
    agent, _ = _parent(workdir)
    agent.hooks = hk.Hooks([ear.hook("SubagentStop")], workdir)
    sub = _start(agent)
    (told,) = ear("SubagentStop")
    assert told["id"] == sub.id and told["status"] == "done" and told["result"].endswith("did it")


def test_a_report_of_a_watch_is_told(workdir, ear):
    from alice import cli
    from alice.app.watches import Watches
    from alice.tools import monitor

    w = monitor.Watcher(4, "file", "train.log", "", "the training", time.time() + 60)
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    cfg.data["hooks"] = {"Watch": [{"command": ear.command}]}
    agent, _, ctx = cli.build(cfg, workdir, "auto")
    try:
        w.tell(lambda t: None, "PROBLEM: no new output", "problem")
        (told,) = ear("Watch")
        assert told["name"] == "train.log" and told["level"] == "problem" and told["note"] == "the training"
        assert told["result"] == "PROBLEM: no new output" and told["ended"] is False
    finally:
        tools.cleanup(ctx)
    w.tell(lambda t: None, "again")  # the terminal is closed
    # In the app the chat's own hooks run, and the config's when the chat isn't open.
    for chat in (NS(agent=agent), None):
        state = NS(cfg=cfg, find_chat=lambda sid, c=chat: c)
        Watches(state).tell_hooks(monitor.Report("s1", 4, "file", "train.log", "", "seen", (), "epoch 2", True))
    assert idle() and [r["result"] for r in ear("Watch", 3)] == ["PROBLEM: no new output", "epoch 2", "epoch 2"]


def test_a_permission_question_is_told_before_it_is_asked(workdir, ear, monkeypatch):
    from alice.app.server import AppUI, EventBus
    from alice.cli import RichUI
    from alice.voice.assistant import VoiceUI

    agent, _, _ = make_agent(workdir, mode="ask")
    agent.ctx.state["agent"] = agent
    agent.hooks = hk.Hooks([ear.hook("PermissionRequest", matcher="save"), ear.hook("PermissionRequest", matcher="other")])
    ui = AppUI(EventBus())
    ui.agent, agent.ui = agent, ui
    agent.cancel.set()  # the question is answered with no
    agent._prepare(call("save", {"path": "x.txt"}))
    (told,) = ear("PermissionRequest")
    assert told["tool"] == "save" and told["risk"] and "x.txt" in told["summary"] and idle()
    monkeypatch.setattr("alice.cli.console", NS(print=lambda *a: None, input=lambda *a: "n"))
    term = RichUI()
    term.agent = agent
    assert term.ask_permission("save", "x", "write") == "n" and len(ear("PermissionRequest", 2)) == 2
    asked = []
    voice = VoiceUI(NS(speaking=False), ask=lambda q: asked.append(q))
    voice.agent = agent
    assert voice.ask_permission("save", "x", "write") == "n" and asked and len(ear("PermissionRequest", 3)) == 3
    # A question nobody gets to see is not one: the task answers it itself.
    agent.ui = NullUI(approve="n")
    agent._prepare(call("save", {"path": "x.txt"}))
    assert idle() and len(ear("PermissionRequest", 3)) == 3


def test_the_end_of_a_chat_is_told_and_given_a_moment(workdir, ear):
    agent, _, _ = make_agent(workdir)
    agent.ctx.state.update(agent=agent, session_id="s1")
    agent.hooks = hk.Hooks([ear.hook("SessionEnd")], workdir)
    tools.cleanup(agent.ctx)
    assert idle() and ear("SessionEnd", 0) == []  # nobody wrote in it
    agent.messages.append({"role": "user", "content": "hi"})
    tools.cleanup(agent.ctx)
    (told,) = ear("SessionEnd")
    assert told["session"] == "s1" and told["messages"] == 1


def test_closing_does_not_wait_long_for_a_slow_hook(workdir, monkeypatch):
    monkeypatch.setattr(tools, "HOOKS_WAIT", 0.1)
    agent, _, _ = make_agent(workdir, script=[])
    agent.ctx.state["agent"] = agent
    agent.messages.append({"role": "user", "content": "hi"})
    go = threading.Event()
    agent.hooks = hk.Hooks([hk.Hook("SessionEnd", "slow")])
    monkeypatch.setattr(hk.Hooks, "_run_one", lambda self, h, p, t: go.wait(10) and hk.HookResult(h, 0, "", ""))
    t0 = time.monotonic()
    tools.cleanup(agent.ctx)
    assert time.monotonic() - t0 < 5
    monkeypatch.setattr(tools, "HOOKS_WAIT", 60)
    tools.cleanup(agent.ctx)  # the next chat doesn't wait for the same hook again
    assert time.monotonic() - t0 < 10
    go.set()
    assert idle() and not hook_runs.later._slow


def test_quitting_waits_once_for_all_chats(monkeypatch):
    later = hook_runs.Later()
    monkeypatch.setattr(later, "until", time.monotonic() + 0.3)
    t0 = time.monotonic()
    for n in range(20):  # every chat's own hook takes longer than is left
        go = threading.Event()
        later.add(str(n), lambda g=go: g.wait(3))
        later.wait({str(n)}, 1.5)
    assert time.monotonic() - t0 < 5


def test_a_standing_task_and_a_task_in_its_own_chat_are_told(workdir, monkeypatch):
    from alice.core.tasks import Task, make_task_agent
    from alice.providers.router import Router

    told = []
    monkeypatch.setattr(hk, "tell", lambda ctx, event, payload, tool="": told.append((event, payload())))
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    run = make_task_agent(cfg, router_factory=lambda: Router(cfg, provider_factory=lambda pc: FakeProvider("a", ["all quiet"]),
                                                             sleep=lambda s: None))
    assert run(Task("Issues", "watch them"), "go", "auto", "deny", {}) == "all quiet"
    ends = [p for e, p in told if e == "TaskEnd"]
    assert [(p["kind"], p["name"], p["ok"], p["result"]) for p in ends] == [("standing", "Issues", True, "all quiet")]
    told.clear()

    w = World(workdir, helpers=1)
    try:
        w.start()
        assert not [1 for e, _p in told if e == "TaskEnd"]  # its helper still works
        w.gates["1"].set()
        assert _wait(lambda: [p for e, p in told if e == "TaskEnd"])
        (p,) = [p for e, p in told if e == "TaskEnd"]
        assert p["kind"] == "task" and p["name"] == "Deep research" and p["ok"] and w.first in p["result"]
    finally:
        w.gates["1"].set()
        w.state.shutdown()


def test_a_standing_task_that_got_no_answer_is_not_ok(workdir, monkeypatch):
    from alice.agent import Agent
    from alice.core.tasks import Task, make_task_agent
    from alice.providers.router import Router

    told = []
    monkeypatch.setattr(hk, "tell", lambda ctx, event, payload, tool="": told.append((event, payload()["ok"])))
    monkeypatch.setattr(Agent, "run_turn", lambda self, text, **k: setattr(self, "halt_reason", "error") or "no model answered")
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    run = make_task_agent(cfg, router_factory=lambda: Router(cfg, provider_factory=lambda pc: FakeProvider("a", [])))
    run(Task("Issues", "watch them"), "go", "auto", "deny", {})
    assert told == [("TaskEnd", False)]  # and no SessionEnd: a job of ALICE's is no chat


def test_a_one_shot_run_gives_its_background_hooks_a_moment(workdir, ear):
    agent, _, _ = make_agent(workdir)
    agent.ctx.state["agent"] = agent
    agent.hooks = hk.Hooks([ear.hook("PostToolUse", background=True)], workdir)
    agent.hooks.run("PostToolUse", {}, "save")
    tools.HOOKS_WAIT, before = 20, tools.HOOKS_WAIT
    try:
        tools.cleanup(agent.ctx)
    finally:
        tools.HOOKS_WAIT = before
    assert not hook_runs.later._jobs and len(ear("PostToolUse")) == 1


def test_a_text_is_cut_between_words():
    assert hk.part("one two three", 9) == "one two" and hk.part("one two three", 9, end=True) == "two three"
    assert hk.part("one two three", 8, end=True) == "three" and hk.part("short", 9) == "short"
    assert hk.part("x" * 20, 5) == hk.part("x" * 20, 5, end=True) == "…"  # half a key is no good to anyone


def test_an_event_goes_on_when_its_hooks_can_not_be_started(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir)
    agent.ctx.state["agent"] = agent
    agent.hooks = hk.Hooks([hk.Hook("TaskEnd", "x")])
    monkeypatch.setattr(hk.Hooks, "run", lambda *a, **k: 1 / 0)
    hk.tell(agent.ctx, "TaskEnd", dict)
    hk.tell(ToolContext(cwd=workdir, config=None), "TaskEnd", dict)  # a context without an agent


# ------------------------------------------------------------------------------------------------ background
def test_a_background_hook_costs_no_time_and_keeps_its_order(workdir, monkeypatch):
    go, seen = threading.Event(), []

    def slow(self, h, payload, tool):
        go.wait(10)
        seen.append((payload["args"]["n"], threading.current_thread().name))
        return hk.HookResult(h, 2, "ignored", "ignored")

    monkeypatch.setattr(hk.Hooks, "_run_one", slow)
    hooks = hk.Hooks([hk.Hook("PostToolUse", "log", background=True)])
    args = {"n": 0}
    for n in range(5):
        args["n"] = n  # the turn goes on with the same object
        assert hooks.run("PostToolUse", {"args": args}, "save") == []  # exit code 2 gives no feedback either
    assert not seen and hooks.has("PostToolUse") and not hooks.waits("PostToolUse")
    go.set()
    assert idle() and [n for n, _t in seen] == [0, 1, 2, 3, 4] and {t for _n, t in seen} == {"alice-hook"}


def test_a_hook_that_gets_no_thread_or_no_json_does_not_break_the_turn(monkeypatch):
    hooks = hk.Hooks([hk.Hook("PostToolUse", "log", background=True)])
    loop: dict = {}
    loop["self"] = loop
    assert hooks.run("PostToolUse", loop, "save") == []
    with monkeypatch.context() as m:
        m.setattr(hook_runs.threading, "Thread", lambda **k: NS(start=lambda: (_ for _ in ()).throw(RuntimeError("no room"))))
        assert hooks.run("PostToolUse", {}, "save") == [] and "left out" in hooks.hooks[0].last()["error"]
    monkeypatch.setattr(hk.Hooks, "_run_one", lambda self, h, p, t: hk.HookResult(h, 0, "", ""))
    hooks.run("PostToolUse", {}, "save")
    assert idle() and hooks.hooks[0].last()["fails"] == 0  # the next one runs


def test_too_many_waiting_runs_are_left_out_and_say_so(monkeypatch):
    monkeypatch.setattr(hook_runs, "QUEUE", 2)
    go, hook = threading.Event(), hk.Hook("PostToolUse", "log", background=True)
    monkeypatch.setattr(hk.Hooks, "_run_one", lambda self, h, p, t: go.wait(10) and hk.HookResult(h, 0, "", ""))
    hooks = hk.Hooks([hook])
    for _ in range(8):
        hooks.run("PostToolUse", {}, "save")
    assert "left out" in hook.last()["error"]
    go.set()
    assert idle() and hook.last()["fails"] == 0


def test_tools_still_run_side_by_side_with_only_background_hooks(workdir, ear, monkeypatch):
    script = [{"content": "", "tool_calls": [call("peek", {"path": p}, p) for p in "ab"]}, "done"]
    agent, _, _ = make_agent(workdir, script=script)
    agent.hooks = hk.Hooks([ear.hook("PostToolUse", background=True)])
    monkeypatch.setattr(type(agent.tools["peek"]), "parallel_safe", True)
    prep = (agent.tools["peek"], {"path": "a"}, "peek")
    assert agent._parallel_ok(prep)
    assert agent.run_turn("look") == "done"
    assert idle() and [r["args"]["path"] for r in ear("PostToolUse", 2)] == ["a", "b"]  # both were told, once each
    agent.hooks = hk.Hooks([ear.hook("PostToolUse")])
    assert not agent._parallel_ok(prep)


def test_hooks_that_can_block_are_always_waited_for():
    for event in hk.CAN_BLOCK:
        with pytest.raises(ValueError, match="background is not possible"):
            hk.add_hook(event, "x", background=True)
        (h,) = hk._parse({event: [{"command": "x", "background": True}]})  # written by hand: it still blocks
        assert h.waited and not h.background
    assert hk.add_hook("PostToolUse", "x", background=True).background and hk.file_hooks()[0].background
    assert not hk._parse({"PostToolUse": [{"command": "x", "background": "no"}]})[0].background
    assert not any(hk.Hook(e, "x").waited for e in hk.TELLS)


# ------------------------------------------------------------------------------------------------ history
def test_the_last_run_is_kept(workdir):
    hook = hk.Hook("PostToolUse", f'{PYTHON} -c "import sys; sys.stderr.write(\'no such file\'); sys.exit(1)"')
    assert hook.last() == {}
    hk.Hooks([hook]).run("PostToolUse", {}, "save")
    row = hook.last()
    assert row["code"] == 1 and row["fails"] == 1 and row["error"] == "no such file" and time.time() - row["at"] < 60
    assert hook.command not in hook_runs.path().read_text("utf-8")  # a command can hold something private
    assert hk.Hook("PostToolUse", "other").last() == {}


def test_a_blocking_hook_did_not_fail(monkeypatch):
    hook = hk.Hook("PreToolUse", "check")
    monkeypatch.setattr(hk.Hooks, "_run_one", lambda self, h, p, t: hk.HookResult(h, 2, "", "not on Fridays"))
    hk.Hooks([hook]).run("PreToolUse", {}, "save")
    assert hook.last()["fails"] == 0 and "error" not in hook.last()


def test_the_third_failure_in_a_row_is_said_once(workdir, monkeypatch):
    agent, _, ui = make_agent(workdir)
    said = []
    ui.info = lambda text, *a: said.append(text)
    agent.hooks.hooks, agent.hooks._cfg_hooks = [hk.Hook("PostToolUse", "ruff")], None
    codes = [1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1]  # the last three: told within a day already
    monkeypatch.setattr(hk.Hooks, "_run_one", lambda self, h, p, t: hk.HookResult(h, codes.pop(0), "", "not found"))
    for n in range(11):
        agent.hooks.run("PostToolUse", {}, "save")
        assert len(said) == (0 if n < 5 else 1)
    assert "ruff" in said[0] and "not found" in said[0]
    agent.hooks.tell = lambda text: 1 / 0  # a chat that is gone
    monkeypatch.setattr(hook_runs, "note", lambda *a: True)
    codes.append(1)
    agent.hooks.run("PostToolUse", {}, "save")


def test_a_failure_nobody_saw_is_still_said(monkeypatch):
    for _ in range(5):
        assert hook_runs.note("x", 1, 0.1, "boom", can_tell=False) is False
    assert hook_runs.note("x", 1, 0.1, "boom") is True and hook_runs.note("x", 1, 0.1, "boom") is False


def test_a_history_that_can_not_be_read_right_now_is_not_thrown_away(monkeypatch):
    hook_runs.note("x", 0, 0.1)
    before = hook_runs.path().read_bytes()
    with monkeypatch.context() as m:
        m.setattr(hook_runs.Path, "read_text", lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
        m.setattr(hook_runs.Path, "read_bytes", lambda *a: (_ for _ in ()).throw(PermissionError()))
        hook_runs.note("y", 0, 0.1)
    assert hook_runs.path().read_bytes() == before


def test_a_timeout_does_not_write_the_command_down():
    hook = hk.Hook("PostToolUse", f'{PYTHON} -c "import time; time.sleep(30)" --token sk-test-0000', timeout=1)
    hk.Hooks([hook]).run("PostToolUse", {}, "save")
    assert "did not finish" in hook.last()["error"] and "sk-test" not in hook_runs.path().read_text("utf-8")


def test_a_broken_or_full_history_does_not_stop_a_hook(monkeypatch):
    hook_runs.path().parent.mkdir(parents=True, exist_ok=True)
    for text in ("[1]", "{broken", '{"x": 5}'):
        hook_runs.path().write_text(text, encoding="utf-8")
        assert hook_runs.last("x") == {}
    monkeypatch.setattr(hook_runs, "KEEP", 2)
    for k in "abc":
        hook_runs.note(k, 0, 0.1)
    assert hook_runs.last("a") == {} and hook_runs.last("c")["code"] == 0
    monkeypatch.setattr(hook_runs.Path, "write_text", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert hook_runs.note("d", 1, 0.1, "x") is False


# ------------------------------------------------------------------------------------------------ Settings and the tool
def test_settings_show_the_last_run_and_keep_background(tmp_path, monkeypatch):
    a = Automations(None, NS(data={}))
    assert a.action("hook_add", {"event": "PostToolUse", "command": "log", "background": True})["ok"]
    assert not a.action("hook_add", {"event": "Stop", "command": "x", "background": True})["ok"]
    v = a.view()
    assert v["hook_background"] == ["SessionStart", "PostToolUse"] and set(hk.TELLS) < set(v["hook_events"])
    assert v["hooks"][0]["background"] and v["hooks"][0]["last"] == {}
    hook_runs.note(hk.file_hooks()[0].key, 1, 0.5, "boom")
    assert a.view()["hooks"][0]["last"]["error"] == "boom"
    undo = a.action("hook_rm", {"index": 0})["undo"]
    assert undo["background"] is True and a.action("hook_add", undo)["ok"] and hk.file_hooks()[0].background
    seen = []
    monkeypatch.setattr(hk.Hooks, "_run_one", lambda self, h, p, t: seen.append((p, t)) or hk.HookResult(h, 0, "", ""))
    for event in hk.TELLS:
        hk.add_hook(event, "x")
        assert a.action("hook_test", {"index": len(hk.file_hooks()) - 1})["ok"]
    assert seen[0][0]["kind"] == "command" and [t for _p, t in seen] == ["", "", "", "edit_file", ""]


def test_the_hooks_tool_lists_how_the_last_run_went(workdir):
    t, ctx = HooksTool(), ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    t.run(ctx, "add", event="PostToolUse", command="log", background=True)
    assert "in the background) · never ran" in t.run(ctx, "list").text
    k = hk.file_hooks()[0].key
    hook_runs.note(k, 1, 0.5, "boom")
    assert "0.5 s, exit 1, failed 1 times in a row: boom" in t.run(ctx, "list").text
    hook_runs.note(k, 0, 0.5)
    assert "exit 0 (last error" in t.run(ctx, "list").text
    with pytest.raises(ToolError, match="background is not possible"):
        t.run(ctx, "add", event="Stop", command="x", background=True)
