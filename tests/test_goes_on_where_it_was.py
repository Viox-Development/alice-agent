"""Going on: a saved chat, a limit that is over, an update that waits, a PR that is still red."""

from __future__ import annotations

import time
import tomllib
from types import SimpleNamespace

import pytest

from alice import cli, config_cli, council, limitwait, prwatch, timeline
from alice import session as sess
from alice.config import DEFAULT_CONFIG_TOML
from alice.core.schedule import ScheduledTask, TaskStore


@pytest.mark.parametrize("route,provider", [("cliproxy:gpt-6.1-terra", "codex"), ("cliproxy:gemini-3-pro", "antigravity"),
                                            ("cliproxy:claude-opus-5-6", "claude")])
def test_every_service_waits_for_its_own_limit(route, provider):
    now = time.time()
    acc = [{"provider": provider, "quota": {"windows": [{"span": "short", "percent": 100, "reset": now + 3600}]}}]
    errors = [f"{route}: [rate_limit] usage limit reached"]
    assert limitwait.short_limit_reset(errors, now, lambda: acc) == pytest.approx(now + 3600)
    assert limitwait.short_limit_reset([*errors, "groq:x: 429 daily limit reached"], now, lambda: acc) == pytest.approx(now + 3600)
    assert limitwait.short_limit_reset(["groq:x: 429 daily limit reached"], now, lambda: acc) is None


def test_config_set_takes_what_the_comments_say(monkeypatch):
    written = []
    monkeypatch.setattr(config_cli, "set_config_value", lambda s, k, v: written.append((s, k, v)))
    data = tomllib.loads(DEFAULT_CONFIG_TOML)
    config_cli.set_value(data, "ui.language", "tr")
    config_cli.set_value(data, "agent.compact_at_tokens", "100000")
    config_cli.set_value(data, "agent.preload_tools", '["browser"]')
    config_cli.set_value(data, "mine.key", "1", new=True)
    assert written == [("ui", "language", "tr"), ("agent", "compact_at_tokens", 100000), ("agent", "preload_tools", ["browser"]),
                       ("mine", "key", 1)]
    for path, raw in (("ui.nothing", "x"), ("agent.max_steps", "x"), ("nothing.x", "1")):
        with pytest.raises(config_cli.ConfigError):
            config_cli.set_value(data, path, raw)


@pytest.mark.parametrize("said,gone", [("", False), ("no", False), ("evet", True)])
def test_the_screen_record_is_not_wiped_without_a_yes(monkeypatch, said, gone):
    wiped = []
    fake = SimpleNamespace(count=lambda: 3, wipe=lambda: wiped.append(1) or 3, close=lambda: None)
    monkeypatch.setattr(timeline, "Timeline", lambda: fake)
    monkeypatch.setattr("builtins.input", lambda _q: said)
    timeline.timeline_cmd(["wipe"])
    assert bool(wiped) is gone
    timeline.timeline_cmd(["wipe", "--yes"])
    assert wiped


def test_a_plan_with_a_vote_that_does_not_count_is_not_an_unanswered_one():
    from alice.council import Vote

    assert council.plan_decision(council.tally([Vote("critic", "m", 1.0, last="reject")], []), [])["decision"] == "approve"
    assert council.plan_decision(council.tally([Vote("critic", "m", 1.0)], []), [])["decision"] == "contested"


def test_an_attempt_is_not_the_end_of_a_red_pr(monkeypatch):
    w = prwatch.Watch("o/r", 1, "")
    monkeypatch.setattr(prwatch, "_update", lambda _k, fn: fn(w))
    p = prwatch.Problems(ci=[{"name": "t"}], conflict=False, comments=[{"id": 5}])
    prwatch._mark(w, "abc", p, "tried", over=False)
    assert w.handled == [] and w.seen == [5]
    prwatch._mark(w, "abc", p, "given up")
    assert w.handled == ["ci:abc"]


def test_a_one_off_that_was_missed_is_told_of(tmp_path):
    store = TaskStore(tmp_path / "t.json")
    t = ScheduledTask(cron="0 7 1 1 *", prompt="lights on", once=True, catch_up=False)
    t.created = time.time() - 400 * 86400
    store.tasks = [t]
    assert store.due() == [] and store.gone == [t] and store.tasks == []


def test_a_resumed_chat_in_the_terminal_is_the_same_chat(monkeypatch, tmp_path):
    sess.save("20260101-000000-abc", [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], tmp_path)
    sess.save_checkpoints("20260101-000000-abc", {1: {"a.txt": b"old"}})
    agent = SimpleNamespace(messages=[{"role": "system", "content": "new"}], checkpoints={})
    ctx = SimpleNamespace(state={}, cwd=tmp_path)
    assert cli._resume(agent, ctx, "20260101-000000-abc") == "20260101-000000-abc"
    assert [m["content"] for m in agent.messages] == ["new", "hi"] and agent.checkpoints == {1: {"a.txt": b"old"}}
    assert cli._resume(agent, ctx, "nothing") is None
