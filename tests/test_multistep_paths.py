"""multistep: plan parsing, approvals and the step loop, on the paths the agent-driven tests don't take."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from alice import multistep as ms
from alice.multistep import Plan, Step, TaskRunner, _TaskUI, parse_plan
from alice.tools.base import DANGER, ToolResult


def plan_json(*steps, question=""):
    return json.dumps({"steps": list(steps), "question": question})


def make_ctx(**state) -> Any:
    emitted: list[str] = []
    ctx: Any = SimpleNamespace(state=dict(state), router=None, emit=emitted.append, emitted=emitted)
    return ctx


class Router:
    def __init__(self, *texts):
        self.texts, self.calls = list(texts), 0

    def chat(self, role, messages, max_tokens=0):
        self.calls += 1
        return SimpleNamespace(text=self.texts.pop(0))


# ---------------------------------------------------------------------------------- parse_plan
def test_text_without_json_is_an_error():
    with pytest.raises(ValueError):
        parse_plan("g", "I could not plan this")


def test_two_json_objects_are_not_one_plan():
    with pytest.raises(ValueError):  # the greedy match spans both objects, which is not valid JSON
        ms._first_json('{"a": 1}, {"b": 2}')


def test_steps_without_a_goal_or_of_the_wrong_type_are_dropped():
    p = parse_plan("g", plan_json({"goal": "  "}, 7, None, {"goal": "open the inbox", "check": " list shows "}))
    assert [s.goal for s in p.steps] == ["open the inbox"] and p.steps[0].check == "list shows"


def test_a_single_text_step_is_one_step():
    p = parse_plan("g", json.dumps({"steps": "open the inbox"}))
    assert [s.goal for s in p.steps] == ["open the inbox"]


def test_a_plan_with_nothing_in_it_is_an_error():
    with pytest.raises(ValueError, match="no steps"):
        parse_plan("g", plan_json({"goal": ""}))


def test_a_question_alone_is_a_plan():
    p = parse_plan("g", plan_json(question=" which Ahmet? "))
    assert p.steps == [] and p.question == "which Ahmet?"


def test_steps_are_cut_to_the_maximum():
    p = parse_plan("g", plan_json(*({"goal": f"step {i}"} for i in range(10))), max_steps=3)
    assert len(p.steps) == 3


def test_english_risky_words_and_the_risk_text():
    p = parse_plan("g", plan_json({"goal": "Delete the old backups", "risk": " gone for good "}))
    assert p.steps[0].risky and p.steps[0].risk == "gone for good"


# ----------------------------------------------------------------------------------------- _TaskUI
def test_task_ui_logs_tool_errors_and_ignores_unknown_events():
    r = TaskRunner(make_ctx(), "g")
    ui = _TaskUI(r)
    ui.tool_start("c", "read_file", "x" * 300)
    ui.tool_end("c", "read_file", ToolResult("fine"))
    ui.tool_end("c", "write_file", ToolResult("disk full", is_error=True))
    assert ui.anything_else("a", b=1) is None
    assert r.lines == ["  tool read_file(" + "x" * 100 + ")", "  tool error write_file: disk full"]


def test_task_ui_auto_approves_inside_an_approved_step_but_not_danger():
    r = TaskRunner(make_ctx(), "g")
    asked: list[str] = []
    r.confirm = lambda q: asked.append(q) or False  # type: ignore[method-assign]
    ui = _TaskUI(r)
    r.step_approved = True
    assert ui.ask_permission("write_file", "a.txt", "write") == "y" and asked == []
    assert ui.ask_permission("shell", "rm -rf x", DANGER) == "n" and len(asked) == 1
    r.step_approved = False
    r.confirm = lambda q: True  # type: ignore[method-assign]
    assert ui.ask_permission("write_file", "a.txt", "write") == "y"


# ----------------------------------------------------------------------------------- log and say
def test_log_survives_an_emit_that_raises():
    ctx = make_ctx()

    def boom(msg):
        raise RuntimeError("ui gone")

    ctx.emit = boom
    seen: list[str] = []
    r = TaskRunner(ctx, "g", log=seen.append)
    r.log("  hello ")
    assert r.lines == ["  hello "] and seen == ["  hello "]


def test_say_goes_to_the_voice_hook_first():
    said: list[str] = []
    r = TaskRunner(make_ctx(task_hooks={"say": said.append}), "g")
    r.say("3 steps")
    assert said == ["3 steps"]


def test_say_falls_back_to_the_ui_when_the_voice_hook_fails():
    def closed(text):
        raise RuntimeError("conversation closed")

    shown: list[str] = []
    agent = SimpleNamespace(ui=SimpleNamespace(info=shown.append))
    r = TaskRunner(make_ctx(task_hooks={"say": closed}, agent=agent), "g")
    r.say("3 steps")
    assert shown == ["3 steps"]


def test_say_without_any_way_to_show_it_only_logs():
    r = TaskRunner(make_ctx(agent=SimpleNamespace(ui=None)), "g")
    r.say("x")
    assert len(r.lines) == 1


# --------------------------------------------------------------------------------------- confirm
def test_confirm_after_stop_is_no():
    r = TaskRunner(make_ctx(), "g")
    r.stop()
    assert r.confirm("send?") is False and r.lines == []


def test_confirm_in_the_ui_reads_the_answer():
    for answer, ok in (("y", True), ("a", True), ("p", True), ("n", False)):
        agent = SimpleNamespace(ui=SimpleNamespace(ask_permission=lambda name, q, risk, a=answer: a))
        assert TaskRunner(make_ctx(agent=agent), "g").confirm("send?") is ok
    assert TaskRunner(make_ctx(), "g").confirm("send?") is False  # no agent, no UI: no


def test_confirm_by_voice_is_no_when_the_hook_fails():
    def closed(text):
        raise RuntimeError("closed")

    r = TaskRunner(make_ctx(task_hooks={"say": closed}), "g")
    assert r.confirm("send?") is False and r.waiting == ""


def test_confirm_by_voice_times_out_as_no_answer():
    r = TaskRunner(make_ctx(task_hooks={"say": lambda t: None}), "g", answer_timeout=0.05)
    assert r.confirm("send?") is False
    assert r.waiting == "" and r.lines[-1] == "approval: no answer"


def test_confirm_by_voice_reads_the_answer():
    said: list[str] = []
    r = TaskRunner(make_ctx(task_hooks={"say": said.append}), "g", answer_timeout=5)
    threading.Timer(0.05, lambda: r.answer(True)).start()
    assert r.confirm("send?") is True and "send?" in said[0] and r.lines[-1] == "approval: yes"


def test_answer_without_a_question_is_ignored():
    assert TaskRunner(make_ctx(), "g").answer(True) is False


def test_stop_cancels_the_running_child_even_if_it_has_no_cancel():
    r = TaskRunner(make_ctx(), "g")
    r._child = SimpleNamespace(cancel=threading.Event())
    r.stop()
    assert r._child.cancel.is_set()
    r._child = object()  # no cancel attribute: stop still works
    r.stop()
    assert r.stopped.is_set()


def test_a_child_agent_needs_a_parent_and_a_router():
    with pytest.raises(RuntimeError):
        TaskRunner(make_ctx(), "g")._agent()


# ----------------------------------------------------------------------------------------- plans
def test_make_plan_retries_once_then_gives_up():
    ctx = make_ctx(agent=SimpleNamespace(tools={"read_file": 1, "mcp__x": 2, "run_plan": 3}))
    ctx.router = Router("no plan here", "still none")
    with pytest.raises(RuntimeError, match="could not make a plan"):
        TaskRunner(ctx, "g").make_plan()
    assert ctx.router.calls == 2


def test_make_plan_second_try_works():
    ctx = make_ctx()
    ctx.router = Router("nope", plan_json({"goal": "open the inbox"}))
    assert [s.goal for s in TaskRunner(ctx, "g").make_plan().steps] == ["open the inbox"]


def test_run_reports_a_plan_error():
    r = TaskRunner(make_ctx(), "g")

    def fail():
        raise RuntimeError("router down")

    r.make_plan = fail  # type: ignore[method-assign]
    assert r.run() == "error: router down" and r.lines[-1] == "plan error: router down"


def runner_with(steps: list[Step], answers: list[Any], **kw) -> TaskRunner:
    """A runner with a fixed plan whose child agents answer from the list (an Exception is raised)."""
    r = TaskRunner(make_ctx(), "main goal", **kw)
    r.make_plan = lambda: Plan(goal="main goal", steps=steps)  # type: ignore[method-assign]
    prompts: list[str] = []

    def ask(prompt, verify=False, steps=None):
        prompts.append(prompt)
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    r._ask = ask  # type: ignore[method-assign]
    r.prompts = prompts  # type: ignore[attr-defined]
    return r


def test_a_crashing_step_is_retried_with_the_reason():
    r = runner_with([Step("write a.txt")], [RuntimeError("model down"), "RESULT: DONE - written"])
    assert r.run().startswith("done: 1/1")
    assert "The previous try failed: RuntimeError: model down" in r.prompts[1]  # type: ignore[attr-defined]


def test_a_failing_risky_step_is_not_retried():
    r = runner_with([Step("send the mail", risky=True)], ["RESULT: FAILED - no network"])
    r.confirm = lambda q: True  # type: ignore[method-assign]
    out = r.run()
    assert out.startswith("fail: 0/1") and "no network" in out and len(r.prompts) == 1  # type: ignore[attr-defined]
    assert "Tell the user at which step it stopped" in out


def test_a_risky_step_with_its_reason_is_asked_about():
    asked: list[str] = []
    r = runner_with([Step("send the mail", risky=True, risk="goes to Ahmet")], ["RESULT: DONE - sent"])
    r.confirm = lambda q: asked.append(q) or True  # type: ignore[method-assign]
    assert r.run().startswith("done: 1/1") and "(goes to Ahmet)" in asked[0]
    assert r.step_approved is False


def test_a_failed_step_stops_the_rest():
    r = runner_with([Step("one"), Step("two")], ["RESULT: FAILED - a", "RESULT: FAILED - b"])
    out = r.run()
    assert out.startswith("fail: 0/2") and "✗ 1. one -> b" in out and "  2. two" in out


def test_a_report_without_a_result_line_is_looked_at():
    r = runner_with([Step("one")], ["I did it.", "VERIFIED: YES - it is there"])
    assert r.run().startswith("done: 1/1")
    assert len(r.prompts) == 2 and "I did it." in r.prompts[1]  # type: ignore[attr-defined]


@pytest.mark.parametrize("report", ["", "I did it."])
def test_a_step_nobody_could_confirm_is_not_done_and_not_done_twice(report):
    r = runner_with([Step("one"), Step("two")], [report, "I looked around.", "Hard to say."])
    out = r.run()
    assert out.startswith("fail: 0/2") and "? 1. one -> not confirmed" in out and "you could not check it" in out
    assert len(r.prompts) == 3  # type: ignore[attr-defined]


def test_stopping_during_a_step_ends_the_task():
    r = runner_with([Step("one"), Step("two")], [])

    def ask(prompt, verify=False, steps=None):
        r.stopped.set()
        return "RESULT: DONE - ok"

    r._ask = ask  # type: ignore[method-assign]
    out = r.run()
    assert out.startswith("stopped: 0/2")


def test_stopping_between_steps_skips_the_rest():
    r = runner_with([Step("one"), Step("two")], ["RESULT: DONE - ok"])
    real = r.log

    def log(msg):
        real(msg)
        if msg.startswith("step 1 done"):
            r.stopped.set()

    r.log = log  # type: ignore[method-assign]
    assert r.run().startswith("stopped: 1/2")


def test_verification_that_cannot_tell_is_asked_once_more():
    r = runner_with([Step("one", check="file there")], ["RESULT: DONE - ok", "I looked around.", "VERIFIED: YES - there"])
    assert r.run().startswith("done: 1/1")
    r = runner_with([Step("one", check="file there")], ["RESULT: DONE - ok", "I looked around.", ""])
    assert r.run().startswith("fail: 0/1")


def test_the_plan_with_several_steps_is_announced():
    r = runner_with([Step("one"), Step("two")], ["RESULT: DONE - a", "RESULT: DONE - b"])
    said: list[str] = []
    r.ctx.state["task_hooks"] = {"say": said.append}
    r.run()
    assert said and "2 steps: one; two" in said[0]
    assert "1. a" in r.prompts[1]  # type: ignore[attr-defined]


def test_status_text_shows_the_plan_and_a_pending_question():
    r = TaskRunner(make_ctx(), "g")
    assert r.status_text() == "task: g\nplanning"
    r.plan = Plan("g", [Step("one", status="done"), Step("two", status="running"), Step("three", status="skipped")])
    r.waiting = "send?"
    text = r.status_text()
    assert "send?" in text and "[x] 1. one" in text and "[~] 2. two" in text and "[-] 3. three" in text


# -------------------------------------------------------------------------------------- task_log
def test_task_log_appends_a_line(monkeypatch, tmp_path):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    ms.task_log("started")
    assert (tmp_path / "tasks.log").read_text(encoding="utf-8").endswith(" started\n")


def test_task_log_never_breaks_the_task(monkeypatch, tmp_path):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path / "missing" / "dir")
    ms.task_log("started")  # no folder: nothing happens
