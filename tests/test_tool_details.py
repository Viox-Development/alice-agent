"""The full tool descriptions (alice/tools/details): every built-in tool has one, and only text models get it."""

from __future__ import annotations

import pytest

from alice.tools import all_tools, builtin_tools
from alice.voice.live import declarations
from tests.conftest import make_config
from tests.test_agent_internals import make_agent

TOOLS = builtin_tools()


@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t.name)
def test_every_tool_has_a_full_description(tool):
    assert len(tool.details) >= len(tool.description), "the full text says less than the short one"
    assert tool.details == tool.details.strip()
    assert len(tool.details) <= 8000


def test_no_text_is_left_for_a_tool_that_is_gone():
    from alice.tools.details import DETAILS

    assert set(DETAILS) == {t.name for t in TOOLS}


def test_live_still_gets_the_short_one_whole():
    decls = declarations([t.spec() for t in TOOLS])
    assert all(d["description"] == t.description for d, t in zip(decls, TOOLS))


def _sent(agent, name="read_file"):
    return next(s["function"]["description"] for s in agent.tool_specs() if s["function"]["name"] == name)


def test_a_chat_gets_the_full_text_and_a_spoken_or_narrow_one_the_short(workdir):
    agent, _, _ = make_agent(workdir, script=[])
    tool = next(t for t in TOOLS if t.name == "read_file")
    agent.tools[tool.name] = tool
    assert _sent(agent) == tool.details
    agent._lean = True
    assert _sent(agent) == tool.description
    agent._lean = False
    agent.role = "voice"
    assert _sent(agent) == tool.description


def test_flowing_screen_work_has_its_own_full_text():
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["computer_use"] = {"stream_commands": True}
    text = next(t for t in all_tools(cfg) if t.name == "computer_task").details
    assert text and "SLOW" not in text
    assert next(t for t in builtin_tools() if t.name == "computer_task").details != text


def test_a_narrow_model_and_all_tools_at_once_get_the_short_texts(workdir):
    from tests.test_agent import make_agent as whole_agent  # with ALICE's own tools

    def texts(limit, **kw):
        providers = {"a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": limit}}
        agent, _, _ = whole_agent(["ok"], workdir, providers=providers, **kw)
        return {s["function"]["name"]: s["function"]["description"] for s in agent.tool_specs()}["read_file"]

    tool = {t.name: t for t in builtin_tools()}["read_file"]
    assert texts(200_000) == tool.details
    assert texts(32_000) == tool.description  # the full ones would take two thirds of its context
    assert texts(200_000, tool_groups="all") == tool.description  # ~100K tokens with the full texts


def test_the_todo_list_names_the_states_it_takes():
    """Its description said "completed" while the tool takes "done", so a model that followed it was refused."""
    from alice.tools import builtin_tools

    tool = next(t for t in builtin_tools() if t.name == "todo_write")
    assert "completed" not in tool.description


def test_the_full_text_of_scroll_says_the_same_direction_as_its_parameter():
    """The long text said "positive is up" after the tool had been turned round to match hands and browser."""
    tool = next(t for t in TOOLS if t.name == "computer")
    assert "positive down" in tool.parameters["properties"]["amount"]["description"]
    assert "Positive is down" in tool.details and "Positive is up" not in tool.details
