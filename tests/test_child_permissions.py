"""A child agent's permission question goes to the parent first (#1004): yolo passes it, auto asks the parent's model,
ask and plan (and the "user" setting) send it to the user as before."""

from __future__ import annotations

import json
import types

import pytest

from alice import child_permissions as cp
from alice import subagents
from alice.permissions import history_path
from alice.team import MemberUI
from tests.conftest import tool_call
from tests.test_agent import make_agent
from tests.test_team_more import make_team

PARENT_ASKED = "You are ALICE, the parent agent"


def _is_decision(messages) -> bool:
    return messages[0]["role"] == "system" and messages[0]["content"].startswith(PARENT_ASKED)


class _UserUI:
    """The main chat's interface: records what reached the user."""

    def __init__(self, answer="y"):
        self.answer, self.asked, self.notes = answer, [], []

    def ask_permission(self, name, summary, risk, cancelled=None):
        self.asked.append((name, summary))
        return self.answer

    def info(self, msg, level=""):
        self.notes.append(msg)

    def __getattr__(self, name):
        return lambda *a, **k: None


def _parent(workdir, decision, mode="auto", **cfg):
    """A parent agent whose model answers child permission questions with `decision` (a dict, or raw text)."""
    seen: list[dict] = []

    def script(model, messages, tools, **kw):
        if _is_decision(messages):
            seen.append(json.loads(messages[1]["content"]))
            return decision if isinstance(decision, str) else json.dumps(decision)
        return "ok"

    agent, _, _ = make_agent(script, workdir, mode=mode, **cfg)
    agent.ui = _UserUI()
    agent.messages.append({"role": "user", "content": "clean the build folder"})
    return agent, seen


def _sub_ui(agent):
    sub = subagents.Sub(id="a1", label="cleaner", prompt="delete build/ and report")
    return subagents.SubUI(sub, agent.ui, None, parent=agent)


@pytest.mark.parametrize(("mode", "setting", "where"), [
    ("yolo", "parent", cp.ALLOW), ("auto", "parent", "model"), ("ask", "parent", cp.USER), ("plan", "parent", cp.USER),
    ("yolo", "user", cp.USER), ("auto", "user", cp.USER)])
def test_route_follows_the_parents_mode_and_the_setting(workdir, mode, setting, where):
    agent, _ = _parent(workdir, {}, mode=mode, child_permissions=setting)
    assert cp.route(agent) == where


def test_route_without_a_parent_or_router_goes_to_the_user():
    assert cp.route(None) == cp.USER
    no_router = types.SimpleNamespace(permissions=types.SimpleNamespace(mode="auto"), router=None)
    assert cp.route(no_router) == cp.USER


def test_parent_model_allows_and_the_user_is_not_asked(workdir):
    agent, seen = _parent(workdir, {"decision": "allow", "reason": "build output only"})
    ui = _sub_ui(agent)
    assert ui.ask_permission("run_command", "make clean", "exec") == "y"
    assert agent.ui.asked == []
    facts = seen[0]
    assert facts["child_job"] == "delete build/ and report" and facts["call"] == "make clean"
    assert facts["user_request"] == "clean the build folder" and facts["child"].startswith("subagent a1")
    assert "build output only" in agent.ui.notes[0]  # the user sees what ALICE approved for the child
    assert cp.take_note(ui) == "build output only" and cp.take_note(ui) == ""


def test_parent_model_denial_reaches_the_child_with_its_reason(workdir):
    """End to end: the parent starts a subagent, the subagent's step needs permission, the parent's model denies it, and
    the child reads who denied it and why. The user is never asked and nothing is recorded as theirs."""
    child_saw: list[str] = []

    def script(model, messages, tools, **kw):
        if _is_decision(messages):
            return '{"decision": "deny", "reason": "keep to the project folder"}'
        last = messages[-1]
        if last["role"] == "user" and last["content"] == "temizle":
            return tool_call("write_file", {"path": "a.txt", "content": "x"}, "k1")
        if last["role"] == "tool" and last.get("tool_call_id") == "k1":
            child_saw.append(last["content"])
            return "could not delete"
        if last["role"] == "tool":
            return "done"
        return tool_call("task", {"prompt": "temizle", "name": "cleaner"})

    agent, _, _ = make_agent(script, workdir)
    agent.config.data["permissions"] = {"ask": ["write_file"]}
    agent.ui = _UserUI()
    assert agent.run_turn("clean up") == "done"
    assert agent.ui.asked == []
    assert "parent agent that started you denied this call: keep to the project folder" in child_saw[0]
    assert not history_path().exists()


@pytest.mark.parametrize("risk", ["send", "danger"])
def test_a_step_that_cannot_be_undone_reaches_the_user_whatever_the_model_says(workdir, risk):
    agent, seen = _parent(workdir, {"decision": "allow", "reason": "fine"})
    agent.ui.answer = "n"
    assert _sub_ui(agent).ask_permission("gmail", "send", risk) == "n"
    assert seen == [] and len(agent.ui.asked) == 1


@pytest.mark.parametrize(("url", "asked"), [("https://shop.example/order", 1), ("http://localhost:9/api", 0)])
def test_a_childs_request_that_changes_something_outside_reaches_the_user(workdir, url, asked):
    """An order goes to the user; a call to the project's own server stays with the parent's model."""
    judged: list[str] = []

    def script(model, messages, tools, **kw):
        if _is_decision(messages):
            judged.append(messages[1]["content"])
            return '{"decision": "deny", "reason": "no"}'
        last = messages[-1]
        if last["role"] == "user" and last["content"] == "order":
            return tool_call("http_request", {"url": url, "method": "POST", "json": "{}"}, "k1")
        return "done" if last["role"] == "tool" else tool_call("task", {"prompt": "order", "name": "buyer"})

    agent, _, _ = make_agent(script, workdir)
    agent.config.data["permissions"] = {"ask": ["http_request"]}
    agent.ui = _UserUI("n")
    agent.run_turn("go")
    assert len(agent.ui.asked) == asked and len(judged) == 1 - asked


def test_a_childs_dangerous_command_reaches_the_user(workdir):
    """End to end: the model would allow everything; the recursive delete is still the user's to answer."""
    def script(model, messages, tools, **kw):
        if _is_decision(messages):
            return '{"decision": "allow", "reason": "ok"}'
        last = messages[-1]
        if last["role"] == "user" and last["content"] == "temizle":
            return tool_call("run_command", {"command": "rm -rf ."}, "k1")
        return "done" if last["role"] == "tool" else tool_call("task", {"prompt": "temizle", "name": "cleaner"})

    agent, _, _ = make_agent(script, workdir)
    agent.ui = _UserUI("n")
    agent.run_turn("clean up")
    assert [name for name, _ in agent.ui.asked] == ["run_command"]


@pytest.mark.parametrize("reply", [
    '{"decision": "user", "reason": "pushes to main"}',  # the model hands it to the user
    "I think it is fine",  # not JSON
    '{"decision": "maybe"}',  # not a known decision
    '["allow"]',  # JSON, but not an object
])
def test_question_goes_to_the_user_when_the_model_does_not_decide(workdir, reply):
    agent, _ = _parent(workdir, reply)
    agent.ui.answer = "n"
    ui = _sub_ui(agent)
    assert ui.ask_permission("git", "push origin main", "write") == "n"
    assert agent.ui.asked == [("git", "[alt ajan a1 · cleaner] push origin main")]
    assert cp.take_note(ui) == ""  # the user answered: a denial reads as the user's


def test_a_failing_model_sends_the_question_to_the_user(workdir):
    def script(model, messages, tools, **kw):
        raise RuntimeError("no model")

    agent, _, _ = make_agent(script, workdir)
    agent.ui = _UserUI("y")
    assert _sub_ui(agent).ask_permission("run_command", "make clean", "exec") == "y"
    assert len(agent.ui.asked) == 1


def test_parent_in_yolo_lets_the_child_go_on_without_asking_anyone(workdir):
    agent, seen = _parent(workdir, {}, mode="yolo")
    ui = _sub_ui(agent)
    assert ui.ask_permission("run_command", "rm -rf build", "danger") == "y"
    assert agent.ui.asked == [] and seen == []
    assert cp.take_note(ui)  # the parent answered: not written to the user's permission history


def test_parent_in_ask_mode_leaves_the_question_to_the_user(workdir):
    agent, seen = _parent(workdir, {"decision": "allow"}, mode="ask")
    assert _sub_ui(agent).ask_permission("write_file", "a.py", "write") == "y"
    assert seen == [] and len(agent.ui.asked) == 1


def test_a_notice_that_fails_does_not_stop_the_child(workdir):
    agent, _ = _parent(workdir, {"decision": "deny"})

    def broken(msg):
        raise RuntimeError("UI went away")

    agent.ui.info = broken
    ui = _sub_ui(agent)
    assert ui.ask_permission("run_command", "make clean", "exec") == "n"
    assert cp.take_note(ui) == "denied"  # no reason given: the plain verdict


def test_project_agent_asks_the_parent_model_with_its_task(workdir):
    team = make_team(workdir)
    agent, seen = _parent(workdir, {"decision": "allow", "reason": "part of the task"})
    team.parent_ctx.state["agent"] = agent
    member = team.add({"name": "backend", "task": "write the endpoint", "constraints": "no new dependencies"})
    ui = MemberUI(team, member)
    assert ui.ask_permission("run_command", "pip install flask", "exec") == "y"
    assert agent.ui.asked == []
    assert seen[0]["child_job"] == "write the endpoint\nno new dependencies"
    assert seen[0]["child"].endswith("/ backend")
    assert cp.take_note(ui) == "part of the task"


def test_project_agent_of_a_yolo_parent_never_waits_on_the_user(workdir):
    """A project agent keeps the mode it started with; a parent switched to yolo later still lets it go on."""
    team = make_team(workdir)
    agent, _ = _parent(workdir, {}, mode="yolo")
    team.parent_ctx.state["agent"] = agent
    member = team.add({"name": "backend", "task": "x"})
    member.status = "running"
    assert MemberUI(team, member).ask_permission("run_command", "rm -rf build", "danger") == "y"
    assert agent.ui.asked == [] and member.status == "running"


def test_take_note_ignores_uis_that_answer_every_attribute():
    class Anything:
        def __getattr__(self, name):
            return lambda *a, **k: None

    assert cp.take_note(Anything()) == ""


def test_user_request_skips_background_results_and_reads_list_content():
    parent = types.SimpleNamespace(messages=[
        {"role": "system", "content": "sys"},
        {"role": "user", "content": [{"type": "text", "text": "fix the tests"}, "not a part"]},
        {"role": "assistant", "content": "on it"},
        {"role": "user", "content": "[Subagent a1 · x finished]\nresult"},
        {"role": "user", "content": "   "},
        "not a message"])
    assert cp._user_request(parent) == "fix the tests"
    assert cp._user_request(types.SimpleNamespace()) == ""
