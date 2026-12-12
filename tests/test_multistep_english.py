"""multistep: the error texts and the planner prompt are English like the rest of the module."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from alice.multistep import TaskRunner, _first_json


def test_no_json_error_is_english():
    with pytest.raises(ValueError, match="no JSON in the plan: I can't"):
        _first_json("I can't")


def test_missing_agent_error_is_english():
    ctx: Any = SimpleNamespace(state={}, router=None, emit=lambda m: None)
    with pytest.raises(RuntimeError, match="no agent to run the step"):
        TaskRunner(ctx, "g")._agent()


def test_planner_prompt_without_tools_says_unknown():
    prompts: list[str] = []

    class Router:
        def chat(self, role, messages, max_tokens=0):
            prompts.append(messages[0]["content"])
            return SimpleNamespace(text='{"steps": ["open the inbox"]}')

    ctx: Any = SimpleNamespace(state={}, router=Router(), emit=lambda m: None)
    TaskRunner(ctx, "g").make_plan()
    assert "Tools available: (unknown)." in prompts[0]
