"""What was chosen is what happens: the mode, the model's abilities, who is told and what is sent out."""

from __future__ import annotations

import queue
from types import SimpleNamespace

import pytest

from alice import actionlog, undercover
from alice.config import Config
from alice.modes import dry_run, policy, step_confirm
from alice.providers import reasoning_caps, thinking
from alice.tools.base import ToolContext


def ctx(tmp_path, **state) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=Config({}), router=None, decider=None, state=state, emit=lambda s: None)


@pytest.mark.parametrize("model,off", [("claude-opus-5-6", False), ("claude-sonnet-5-5", False), ("claude-fable-5-2", False),
                                       ("claude-haiku-5-5", True), ("claude-opus-4-8", True), ("claude-sonnet-5", True)])
def test_thinking_off_is_only_sent_to_a_model_that_takes_it(model, off):
    caps = thinking.static_caps("anthropic", model)
    sent = thinking.request_fields(caps, *thinking.resolve(caps, "off"))
    assert sent == ({"thinking": {"type": "disabled"}} if off else {"reasoning_effort": "low"})


def test_a_refused_off_keeps_the_effort():
    caps = reasoning_caps._apply_rejection(thinking.static_caps("anthropic", "claude-opus-4-8"), {"fields": ["thinking"]})
    assert "off" not in caps.modes and "xhigh" in caps.efforts


def test_run_live_acts_for_one_turn_only(tmp_path):
    c = ctx(tmp_path)
    policy.set_mode(c, "dry_run")
    assert not dry_run.go_ahead(c, "Run live")  # nothing was planned
    dry_run.start_plan(c, "open the settings")
    assert not dry_run.go_ahead(c, "what would you do?")
    assert dry_run.go_ahead(c, "Run live") and policy.current_mode(c) == "drive"
    c.state.pop(policy.TURN_KEY)
    assert policy.current_mode(c) == "dry_run"


def test_a_helper_follows_the_chats_mode(tmp_path):
    from alice.subagents import child_context

    c = ctx(tmp_path)
    child = child_context(c)
    grandchild = child_context(child)
    policy.set_mode(c, "guide")
    assert policy.current_mode(child) == policy.current_mode(grandchild) == "guide"
    policy.set_mode(c, "drive")
    c.state[step_confirm.STATE_KEY] = True
    assert step_confirm.active(grandchild)


def test_background_mode_brings_nothing_to_the_front(tmp_path, monkeypatch):
    from alice.tools import desktop, extras, selection
    from alice.tools.apps import AppTool

    monkeypatch.setattr(desktop, "navigate_tab", lambda *a, **k: pytest.fail("the user's browser"))
    monkeypatch.setattr(desktop, "open_app", lambda *a, **k: pytest.fail("a window in front"))
    monkeypatch.setattr("alice.modes.background.quiet.windows", lambda ctx, action, title, target: f"behind: {target}")
    c = ctx(tmp_path, execution_mode="background")
    assert "behind: https://youtu.be/x" in extras.YouTube().run(c, "play", url="https://youtu.be/x").text
    with pytest.raises(policy.BackgroundRefusalError):
        extras.YouTube().run(c, "seek", url="https://youtu.be/x", at=5)
    with pytest.raises(policy.BackgroundRefusalError):
        selection.replace(c, "new")
    assert "behind" in AppTool().run(c, "open", name="youtube").text


def test_guide_leaves_no_picture_behind():
    assert not policy.ModePolicy("guide").allows_tool("generate_image", "network")
    assert policy.ModePolicy("guide").allows_tool("web_search", "network")


def test_the_log_of_what_was_sent_knows_a_click_and_a_comment():
    assert actionlog.sends("gmail", {}, "send")
    assert actionlog.sends("github", {"action": "pr_comment"}, "write") and not actionlog.sends("github", {"action": "pr_list"}, "read")
    assert actionlog.sends("reflex", {"goal": "Mesajı gönder"}, "computer") and not actionlog.sends("reflex", {"goal": "open settings"}, "computer")


def test_a_projects_commits_are_the_users_while_undercover(tmp_path, monkeypatch):
    monkeypatch.setattr(undercover.__name__ + ".active", lambda cfg, repo, api=None: True)
    assert "ALICE" not in " ".join(undercover.ident(Config({}), "o/r", tmp_path))
    monkeypatch.setattr(undercover.__name__ + ".active", lambda cfg, repo, api=None: False)
    assert "user.name=ALICE" in undercover.ident(Config({}), "o/r", tmp_path)


def test_a_late_result_waits_for_its_turn_in_the_call():
    from alice.voice.live_chatgpt import RealtimeSession

    rt = SimpleNamespace(_news=queue.Queue())
    RealtimeSession.tell(rt, "the backup is done")
    assert rt._news.get_nowait() == "the backup is done"
