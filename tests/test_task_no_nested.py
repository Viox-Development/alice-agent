"""A task does its own work: it is not offered `session` and cannot start or hand off another task (#1393)."""

from __future__ import annotations

import pytest

from alice.agent import Agent
from alice.permissions import Permissions
from alice.tools.base import ToolContext, ToolError
from alice.tools.meta import Task
from alice.tools.sessions import Session
from tests.conftest import make_config


def _agent(workdir, *, task: bool, child: bool = False):
    cfg = make_config({"brain": ["a:m"]})
    ctx = ToolContext(cwd=workdir, config=cfg)
    if task:
        ctx.state["report_to"] = "parent-chat"
    ctx.state["tool_groups"] = {"plan"}  # task is loaded with its group, session is a core tool
    return Agent(cfg, None, [Session(), Task()], ctx, Permissions("auto"), is_child=child)


def _names(agent):
    return {s["function"]["name"] if "function" in s else s.get("name") for s in agent.tool_specs()}


def test_the_main_chat_is_offered_session(workdir):
    assert "session" in _names(_agent(workdir, task=False))


def test_a_task_is_not_offered_session_but_keeps_subagents(workdir):
    names = _names(_agent(workdir, task=True))
    assert "session" not in names
    assert "task" in names  # legitimate parallel delegation stays


class _Api:
    def __init__(self):
        self.started = []

    def start(self, prompt, title, fork, opts=None):
        self.started.append(title)
        return "s1", ""

    def linked(self):
        return []


@pytest.mark.parametrize("action", ["start", "handoff"])
def test_a_task_that_calls_session_anyway_starts_nothing(workdir, action):
    api = _Api()
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state.update(sessions=api, report_to="parent-chat")
    with pytest.raises(ToolError, match="already running as a task"):
        Session().run(ctx, action=action, prompt="do the assigned job", title="job")
    assert api.started == []


def test_the_main_chat_still_starts_a_task(workdir):
    api = _Api()
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["sessions"] = api
    out = Session().run(ctx, action="start", prompt="do the job", title="job")
    assert api.started == ["job"] and "Separate session started" in out.text
