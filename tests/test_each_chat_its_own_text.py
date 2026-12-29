"""Each kind of chat reads instructions about the tools it has (alice/prompts.py): no mouse for the cloud, no memory writing for a helper."""

from __future__ import annotations

import re
import tomllib
from types import SimpleNamespace

import pytest

from alice import prompts, standing, workspace
from alice.config import DEFAULT_CONFIG_TOML, Config, alice_home


@pytest.fixture()
def cfg():
    return Config(tomllib.loads(DEFAULT_CONFIG_TOML))


PC_ONLY = ("reflex", "windows action", "run_plan", "`team`", "computer_task", "blender", "send_file", "mouse and keyboard control")


def test_a_cloud_chat_is_told_only_what_it_has(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "active", lambda: True)
    monkeypatch.setattr(prompts, "environment", lambda *a: "# Environment\nCloud workspace")
    text = prompts.build_system_prompt(tmp_path, config=cfg, place="session")
    assert not [w for w in PC_ONLY if w in text]
    assert "# Safety" in text and "server" in text and "{" not in text.replace("{action", "")


def test_a_helper_reads_the_safety_rules_and_the_project_but_not_the_desktop(cfg, tmp_path):
    (tmp_path / "AGENTS.md").write_text("Run ruff first.", encoding="utf-8")
    text = prompts.build_helper_prompt(tmp_path, cfg)
    assert "Run ruff first." in text and "# Safety" in text and "# Environment" in text
    assert not [w for w in (*PC_ONLY, "memory args", "load_tools") if w in text]


def test_with_the_memory_off_nobody_is_told_to_use_it(cfg, tmp_path):
    assert prompts.MEMORY_RULE in prompts.build_system_prompt(tmp_path, config=cfg)
    cfg.data["memory"] = {"enabled": False}
    assert "beyin vault" not in prompts.build_system_prompt(tmp_path, config=cfg)
    assert "beyin vault" not in prompts.build_voice_base(cfg)


def test_a_subagent_only_reads_the_memory(cfg, tmp_path):
    system = prompts.with_memory(prompts.build_system_prompt(tmp_path, config=cfg), "write a receipt every time")
    text = prompts.for_helper(system)
    assert "receipt every time" not in text and prompts.MEMORY_RULE not in text and prompts.HELPER_MEMORY in text


def test_the_voice_keeps_the_users_rules_when_the_text_is_cut(cfg, monkeypatch):
    from alice.voice.live_chatgpt import RealtimeSession

    monkeypatch.setattr(standing, "for_prompt", lambda: "# Standing rules\n- never send a mail")
    alice_home().mkdir(parents=True, exist_ok=True)
    (alice_home() / "instructions.md").write_text("Call me Hayat.", encoding="utf-8")
    base = "x" * 30000 + "\n# Phone call\nThe user is on the phone.\n\n# Loadable tools\n- y"
    me = SimpleNamespace(agent=SimpleNamespace(messages=[{"content": base}], config=cfg), cfg=cfg, think=True, language="tr",
                         history_text=lambda: "- 10:00 User: hi", TEXT_LIMIT=RealtimeSession.TEXT_LIMIT)
    text = RealtimeSession._instructions(me)
    for part in ("never send a mail", "Call me Hayat.", "The user is on the phone.", "# Safety", "10:00 User: hi", "ALWAYS SPEAK"):
        assert part in text, part
    assert len(text) <= RealtimeSession.TEXT_LIMIT


def test_think_is_not_named_when_it_is_off():
    from alice.voice import live, live_chatgpt

    assert "think" in live_chatgpt.realtime_prompt("en") and "<think>" not in live_chatgpt.realtime_prompt("en")
    off = live_chatgpt.realtime_prompt("en", think=False)
    assert "call the `think`" not in off and "If `think` asked" not in off and "ALWAYS SPEAK" in off
    assert "call think" not in live._WHEN_THINK.sub("", live.LIVE_PROMPT)


def test_the_tools_a_subagent_opens_and_the_ones_it_does_not_get():
    from alice import subagents
    from alice.tools.base import ToolContext

    ctx = ToolContext(cwd=alice_home(), config=None)
    ctx.state["tool_groups"] = {"plan"}
    child = subagents.child_context(ctx)
    child.state["tool_groups"].add("computer")
    assert ctx.state["tool_groups"] == {"plan"}
    assert {"ask_user", "send_file", "session"} <= subagents.NOT_FOR_HELPERS


def test_a_job_is_not_told_that_the_user_reads_along(cfg, tmp_path):
    text = prompts.build_system_prompt(tmp_path, config=cfg, place="job")
    assert "Nobody opened this chat" in text and "The user opened this chat" not in text


def test_no_text_names_a_tool_that_was_never_there():
    from alice.voice.assistant import VOICE_PROMPT

    assert not re.search(r"(checklist|kneeboard) tool", VOICE_PROMPT)
