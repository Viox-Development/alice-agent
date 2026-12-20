"""Waiting for a short (5-hour) usage limit and continuing by itself (#966)."""

from __future__ import annotations

import threading
import time

import pytest

from alice import limitwait
from alice.app import cliproxy

NOW = 1_800_000_000.0


def acc(provider="claude", short=100, long=40, reset=NOW + 2 * 3600 + 13 * 60, ready=False, **kw):
    return {"provider": provider, "ready": ready, **kw, "quota": {"windows": [
        {"label": "5 hours", "percent": short, "reset": int(reset), "span": "short"},
        {"label": "7 days", "percent": long, "reset": int(NOW + 4 * 86400), "span": "long"}]}}


CLAUDE_FAIL = ["cliproxy-claude:claude-opus-5-5: [quota] auth_unavailable: no auth available (rate_limit)"]


def test_a_full_five_hour_window_gives_its_reset():
    reset = limitwait.short_limit_reset(CLAUDE_FAIL, NOW, accounts=lambda: [acc()])
    assert reset == NOW + 2 * 3600 + 13 * 60


def test_the_earliest_account_reset_wins():
    accounts = [acc(reset=NOW + 3 * 3600), acc(reset=NOW + 3600)]
    assert limitwait.short_limit_reset(CLAUDE_FAIL, NOW, accounts=lambda: accounts) == NOW + 3600


@pytest.mark.parametrize("accounts", [
    [acc(long=100)],                       # the weekly window is full too
    [acc(), acc(short=10, ready=True)],    # another account is ready: the failure is something else
    [acc(reset=NOW + 9 * 3600)],           # too far away to be a session window
    [acc(provider="codex")],               # not the failing service
])
def test_no_wait_when_it_is_not_a_short_limit(accounts):
    assert limitwait.short_limit_reset(CLAUDE_FAIL, NOW, accounts=lambda: accounts) is None


@pytest.mark.parametrize("errors", [
    ["gemini:x: [quota] exceeded the daily quota, try again in 3h"],
    ["cliproxy-claude:x: [quota] weekly usage limit reached, resets in 2h"],
    ["a:m: [network] connection reset"],
    ["a:m: [auth] invalid key"],
    [],
])
def test_long_quotas_and_other_errors_keep_the_old_behaviour(errors):
    assert limitwait.short_limit_reset(errors, NOW, accounts=lambda: []) is None


@pytest.mark.parametrize("text,secs", [
    ("[rate_limit] usage limit reached, resets in 2h 13m", 2 * 3600 + 13 * 60),
    ("[quota] 429 try again in 47 minutes", 47 * 60),
    ("[rate_limit] limit reached; retry after 600 s", 600),
])
def test_a_wait_named_in_the_error_text(text, secs):
    assert limitwait.short_limit_reset([text], NOW, accounts=lambda: []) == NOW + secs


@pytest.mark.parametrize("text", ["[rate_limit] Rate limit reached. Please try again in 250ms.",
                                  "[rate_limit] limit reached; retry after 90 s"])
def test_short_waits_are_left_to_the_router(text):
    assert limitwait.short_limit_reset([text], NOW, accounts=lambda: []) is None


def test_only_the_failing_cliproxy_route_counts():
    other = ["openrouter:anthropic/claude-sonnet-5: [rate_limit] limit reached"]
    assert limitwait.short_limit_reset(other, NOW, accounts=lambda: [acc()]) is None
    plain = ["cliproxy:claude-sonnet-5: [quota] usage limit reached"]
    assert limitwait.short_limit_reset(plain, NOW, accounts=lambda: [acc()]) == NOW + 2 * 3600 + 13 * 60


def test_cliproxy_windows_carry_their_span():
    q = {"signals": {"Anthropic-Ratelimit-Unified-5h-Utilization": "1.0",
                     "Anthropic-Ratelimit-Unified-5h-Reset": str(int(time.time()) + 3600),
                     "Anthropic-Ratelimit-Unified-7d-Utilization": "0.3",
                     "Anthropic-Ratelimit-Unified-7d-Reset": str(int(time.time()) + 86400)}}
    spans = {w["span"]: w["percent"] for w in cliproxy._quota_summary(q)["windows"]}
    assert spans == {"short": 100, "long": 30}


def test_resumer_plans_survive_a_restart_and_run_once(tmp_path):
    sent: list[tuple[str, str]] = []
    path = tmp_path / "resume.json"
    r = limitwait.Resumer(lambda sid, text: sent.append((sid, text)) or True, path=path)
    at = r.plan("chat1", NOW)
    assert at == NOW + limitwait.MARGIN and r.planned("chat1") == at
    again = limitwait.Resumer(lambda sid, text: sent.append((sid, text)) or True, path=path)  # after a restart
    assert again.due(NOW) == []  # not yet
    assert again.due(at + 1) == ["chat1"] and sent == [("chat1", limitwait.RESUME_TEXT)]
    assert again.due(at + 100) == [] and len(sent) == 1


def test_resumer_waits_for_a_busy_chat_and_can_be_cancelled_or_run_now(tmp_path):
    sent: list[str] = []
    busy = {"a": True}
    r = limitwait.Resumer(lambda sid, text: sent.append(sid) or True, busy=lambda sid: busy.get(sid, False),
                          path=tmp_path / "r.json")
    r.plan("a", NOW)
    r.plan("b", NOW)
    r.plan("c", NOW + 3600)
    assert r.due(NOW + 120) == ["b"]  # "a" is busy: next tick
    busy["a"] = False
    assert r.due(NOW + 140) == ["a"]
    assert r.cancel("c") and not r.cancel("c") and r.due(NOW + 7200) == []
    r.plan("d", NOW + 3600)
    assert r.now("d") and sent[-1] == "d" and not r.now("d")


def test_a_failed_send_keeps_the_plan_for_the_next_tick(tmp_path):
    results = [False, True]
    done: list[tuple[str, str]] = []
    r = limitwait.Resumer(lambda sid, text: results.pop(0), path=tmp_path / "r.json",
                          on_done=lambda sid, how: done.append((sid, how)))
    r.plan("a", NOW)
    assert r.due(NOW + 120) == [] and r.planned("a")  # the app was full: kept
    assert r.due(NOW + 140) == ["a"] and not r.planned("a") and done == [("a", "continued")]
    r.plan("b", NOW)
    r.cancel("b")
    assert done[-1] == ("b", "cancelled")


def test_resumer_thread_fires(tmp_path):
    done = threading.Event()
    r = limitwait.Resumer(lambda sid, text: done.set() or True, path=tmp_path / "r.json", tick=0.05)
    r.plan("x", time.time() - limitwait.MARGIN - 1)
    r.start()
    try:
        assert done.wait(5)
    finally:
        r.stop()


def test_the_agent_halts_with_the_resume_time(workdir, monkeypatch):
    from alice.agent import Agent
    from alice.permissions import Permissions
    from alice.providers.openai_compat import ProviderError
    from alice.providers.router import Router
    from alice.tools.base import ToolContext
    from tests.conftest import FakeProvider, make_config

    cfg = make_config({"brain": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: ProviderError("quota", "usage limit reached", 429))
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    agent = Agent(cfg, router, [], ToolContext(cwd=workdir, config=cfg, router=router), Permissions("auto"),
                  system_prompt="s")
    monkeypatch.setattr(limitwait, "short_limit_reset", lambda errors: time.time() + 3600)
    agent.run_turn("no host that resumes")  # the CLI: nothing would continue, so the old message stays
    assert agent.halt_reason == "error" and "continue by myself" not in agent.messages[-1]["content"]
    agent.can_resume = True
    reset = time.time() + 3600
    monkeypatch.setattr(limitwait, "short_limit_reset", lambda errors: reset)
    agent.run_turn("do the job")
    assert agent.halt_reason == "limit" and agent.limit_reset == reset
    note = agent.messages[-1]["content"]
    assert "continue by myself at" in note and time.strftime("%H:%M", time.localtime(reset + 60)) in note
    cfg.agent["resume_after_limit"] = False
    agent.run_turn("again")
    assert agent.halt_reason == "error" and agent.limit_reset == 0


def test_the_app_plans_a_resume_and_a_user_message_cancels_it(workdir, monkeypatch):
    from alice.agent import Agent
    from alice.app.server import AppState
    from tests.conftest import make_config

    reset = time.time() + 3600
    calls: list[str] = []

    def fake_turn(self, prompt, images=None, max_steps=None):
        calls.append(prompt)
        # Like the real run_turn, every turn starts with no halt reason (#1444): the old fake left the first turn's
        # "limit" on the agent, so the user's next turn, when it ended before the assert, planned the resume again.
        self.halt_reason, self.limit_reset = ("limit", reset) if len(calls) == 1 else ("", 0.0)
        return "x"

    monkeypatch.setattr(Agent, "run_turn", fake_turn)
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: None)
    try:
        sid = state.chat.sid
        state.send("long job")
        end = time.time() + 10
        while not state.resumer.planned(sid) and time.time() < end:
            time.sleep(0.05)
        assert state.resumer.planned(sid) == reset + limitwait.MARGIN
        from alice import work

        # the plan is made first and its card written right after it (_plan_resume): on a slow disk the card can
        # land a moment after planned() turns true
        while not any(c.get("kind") == "resume" for c in work.feed_for(sid)) and time.time() < end:
            time.sleep(0.05)
        assert any(c.get("kind") == "resume" for c in work.feed_for(sid))
        while state.chat.busy and time.time() < end:
            time.sleep(0.05)
        state.send("never mind, do this instead")
        assert state.resumer.planned(sid) == 0
        # and the user's own turn, once it has run, plans nothing again
        end = time.time() + 10
        while (len(calls) < 2 or state.chat.busy) and time.time() < end:
            time.sleep(0.05)
        assert len(calls) == 2 and not state.chat.busy
        assert state.resumer.planned(sid) == 0
        card = next(c for c in work.feed_for(sid) if c.get("kind") == "resume")
        # the card no longer offers its buttons, and says the user went on themselves: they never pressed Cancel (#1225)
        assert card.get("answer") == "Continued with your message"
    finally:
        state.shutdown()


def test_turns_that_hit_the_limit_again_keep_one_card(workdir, monkeypatch):
    """#1225: the same usage-limit card came five times within a second; one stop has one card, moved in place."""
    from alice.agent import Agent
    from alice.app.server import AppState
    from tests.conftest import make_config

    resets = [time.time() + 3600, time.time() + 3700]

    def fake_turn(self, prompt, images=None, max_steps=None):
        self.halt_reason, self.limit_reset = "limit", resets[0] if prompt == "one" else resets[1]
        return "x"

    monkeypatch.setattr(Agent, "run_turn", fake_turn)
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: None)
    try:
        from alice import work

        sid = state.chat.sid
        state.send("one")
        end = time.time() + 10
        while not any(c.get("kind") == "resume" for c in work.feed_for(sid)) and time.time() < end:
            time.sleep(0.05)
        while state.chat.busy and time.time() < end:
            time.sleep(0.05)
        assert not state.chat.busy
        state.send("[Session finished] 'x' (y): a task's report", background=True)  # it hits the limit again
        moved = int(resets[1] + limitwait.MARGIN)
        end = time.time() + 10  # the second asynchronous turn gets its own deadline
        while not any(c.get("at") == moved for c in work.feed_for(sid)) and time.time() < end:
            time.sleep(0.05)
        cards = [c for c in work.feed_for(sid) if c.get("kind") == "resume"]
        assert len(cards) == 1 and cards[0]["at"] == int(resets[1] + limitwait.MARGIN)
        assert state.resume_answer(sid, "cancel")
        assert work.feed_for(sid)[-1].get("answer") == "Cancelled"  # its own Cancel button still says Cancelled
    finally:
        state.shutdown()
