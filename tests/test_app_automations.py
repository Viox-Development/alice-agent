"""Settings → Automation panel (alice/app/automations.py): the paths test_automations_panel.py leaves out.

Hooks added, removed and tried from the page, the model not answering a rule or task sentence, a task whose next
run never comes, opening feeds.toml on each platform, and trying a feed that asks the model or whose service fails.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import hooks as hk
from alice.app import automations
from alice.app.automations import Automations, open_file, rule_view, task_view
from alice.core.rules import Rule
from alice.core.schedule import ScheduledTask
from alice.providers.router import AllProvidersFailed


class Router:
    def __init__(self, reply=None, fail=False):
        self.reply, self.fail = reply, fail

    def chat(self, role, msgs, **kw):
        if self.fail:
            raise AllProvidersFailed(role, ["a:m: timed out"])
        return SimpleNamespace(text=json.dumps(self.reply))


def panel(tmp_path, router=None, cfg=None):
    return Automations(router or Router({}), cfg, rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")


# ---------------------------------------------------------------- views


def test_rule_view_hides_placeholders_and_shows_agent_prompt():
    r = Rule("pc.gpu.temp", ">", 85, "GPU {value:.0f}°C over {threshold}", duration=120, action="agent",
             prompt="close the game")
    v = rule_view(r)
    assert v["text"] == v["condition"] == "pc.gpu.temp > 85, for 2 min"
    assert v["message"] == "GPU …°C over …" and v["agent"] == "close the game"
    plain = rule_view(Rule("pc.cpu", ">=", 90.5, "hot", description="my own words"))
    assert plain["text"] == "my own words" and plain["condition"] == "pc.cpu >= 90.5" and plain["agent"] == ""


def test_task_view_next_run_that_never_comes_and_last_run():
    t = ScheduledTask("0 9 * * *", "x" * 100, last_run=datetime(2026, 3, 4, 5, 6).timestamp(), last_result="y" * 700)

    def never(after=None):
        raise ValueError("no date")

    t.next_run = never
    v = task_view(t)
    assert v["next"] == "never comes" and v["last"] == "04.03 05:06"
    assert v["text"] == "x" * 80 and len(v["result"]) == 600


def test_task_view_disabled_task_has_no_next_run():
    v = task_view(ScheduledTask("0 9 * * *", "p", description="every morning", enabled=False))
    assert v["next"] == "" and v["text"] == "every morning" and not v["enabled"]


# ---------------------------------------------------------------- open_file


def test_open_file_uses_startfile_on_windows(monkeypatch):
    seen = []
    monkeypatch.setattr(automations.sys, "platform", "win32")
    monkeypatch.setattr(automations.os, "startfile", seen.append, raising=False)
    open_file(Path("feeds.toml"))
    assert seen == ["feeds.toml"]


@pytest.mark.parametrize(("platform", "opener"), [("darwin", "open"), ("linux", "xdg-open")])
def test_open_file_uses_the_desktop_opener(monkeypatch, platform, opener):
    calls = []
    monkeypatch.setattr(automations.sys, "platform", platform)
    monkeypatch.setattr(automations.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))
    open_file(Path("feeds.toml"))
    (cmd, kw), = calls
    assert cmd == [opener, "feeds.toml"] and kw["start_new_session"]


# ---------------------------------------------------------------- hooks


def test_hook_add_list_remove_from_the_page(tmp_path):
    a = panel(tmp_path)
    assert a.view()["hooks"] == [] and a.view()["hook_events"] == list(hk.EVENTS)
    assert a.action("hook_add", {"event": "PostToolUse", "command": " ruff check ", "matcher": "edit_file",
                                 "timeout": "", "on_failure": ""})["ok"]
    (row,) = a.view()["hooks"]
    assert row == {"index": 0, "event": "PostToolUse", "matcher": "edit_file", "command": "ruff check",
                   "timeout": 30.0, "fixed": False, "background": False, "last": {},
                   "http": False, "fields": []}
    assert hk.file_hooks()[0].on_failure == "ignore"
    assert a.view()["hooks_path"] == str(hk.hooks_path())
    assert a.action("hook_rm", {"index": 0})["ok"] and a.view()["hooks"] == []


def test_hook_add_and_remove_errors_are_shown(tmp_path):
    a = panel(tmp_path)
    r = a.action("hook_add", {"event": "Nope", "command": "x"})
    assert not r["ok"] and "unknown event" in r["error"]
    assert not a.action("hook_add", {"event": "Stop", "command": "x", "timeout": "soon"})["ok"]
    assert not a.action("hook_rm", {"index": 3})["ok"]
    assert not a.action("hook_rm", {})["ok"]  # no index: nothing is removed
    assert not a.action("hook_rm", {"index": "first"})["ok"]


def test_config_hooks_are_listed_as_fixed(tmp_path):
    cfg = SimpleNamespace(data={"hooks": {"Stop": [{"command": "notify-send done"}]}})
    a = panel(tmp_path, cfg=cfg)
    hk.add_hook("Stop", "echo file")
    rows = a.view()["hooks"]
    assert [(r["command"], r["index"], r["fixed"]) for r in rows] == [("echo file", 0, False),
                                                                    ("notify-send done", -1, True)]


def test_config_without_hooks_section(tmp_path):
    assert panel(tmp_path, cfg=SimpleNamespace(data=None)).view()["hooks"] == []
    assert panel(tmp_path, cfg=SimpleNamespace(data={"hooks": None})).view()["hooks"] == []


def test_hook_test_runs_the_saved_hook_with_a_sample_edit(tmp_path, monkeypatch):
    a = panel(tmp_path)
    hk.add_hook("PreToolUse", "check.sh")
    runs = []

    def run_one(self, h, payload, tool):
        runs.append((h.command, payload, tool))
        return hk.HookResult(h, 2, "out", "blocked")

    monkeypatch.setattr(hk.Hooks, "_run_one", run_one)
    r = a.action("hook_test", {"index": 0})
    assert r == {"ok": True, "code": 2, "stdout": "out", "stderr": "blocked"}
    (cmd, payload, tool), = runs
    assert cmd == "check.sh" and tool == "edit_file" and payload["args"] == {"path": "ornek.py"}
    r = a.action("hook_test", {"index": 1})
    assert not r["ok"] and r["error"] == "no such hook" and len(runs) == 1


# ---------------------------------------------------------------- model not answering


def test_rule_and_task_sentence_when_no_model_answers(tmp_path):
    a = panel(tmp_path, Router(fail=True))
    r = a.action("rule_parse", {"text": "GPU 85'i geçerse haber ver"})
    # a sentence the form can show, not the router's raw lines (#1034)
    assert r == {"ok": False, "error": "No model could read the sentence: m (a): timed out"}
    r = a.action("task_parse", {"text": "her sabah 9'da özetle"})
    assert not r["ok"] and r["error"].startswith("No model could read the sentence:")


def test_task_sentence_empty(tmp_path):
    assert panel(tmp_path).action("task_parse", {"text": "  "}) == {"ok": False, "error": "empty"}


def test_action_reports_errors_without_a_message(tmp_path, monkeypatch):
    a = panel(tmp_path)

    def boom(d):
        raise KeyError()

    monkeypatch.setattr(a, "_rule_rm", boom)
    assert a.action("rule_rm", {}) == {"ok": False, "error": "KeyError"}


# ---------------------------------------------------------------- feeds


def test_feed_open_reports_when_the_editor_cannot_start(tmp_path, monkeypatch):
    def fail(path):
        raise OSError("no opener")

    monkeypatch.setattr(automations, "open_file", fail)
    r = panel(tmp_path).action("feed_open", {})
    assert not r["ok"] and "no opener" in r["error"] and "feeds.toml" in r["error"]


def fake_feed(monkeypatch, ask):
    from alice.core import feeds as feeds_mod

    feed = SimpleNamespace(name="mail", when=SimpleNamespace(ask=ask), escalate=SimpleNamespace(ask=""))
    monkeypatch.setattr(feeds_mod, "load_feeds", lambda: ([feed], []))
    return feeds_mod


def test_feed_test_builds_a_decider_when_the_feed_asks_the_model(tmp_path, monkeypatch):
    import alice.decider as decider_mod

    feeds_mod = fake_feed(monkeypatch, "is it urgent?")
    made, used = [], []
    monkeypatch.setattr(decider_mod.Decider, "from_config", classmethod(lambda cls, cfg, router: made.append(router)
                                                                         or "decider"))

    class Monitor:
        def __init__(self, cfg=None, decider=None):
            used.append(decider)

        def explain(self, feed):
            return [feeds_mod.Verdict({}, "t" * 200, "b" * 300, True, "urgent", "warn")] * 25

    monkeypatch.setattr(feeds_mod, "FeedMonitor", Monitor)
    router = Router({})
    r = panel(tmp_path, router).action("feed_test", {"name": "mail"})
    assert made == [router] and used == ["decider"]
    assert r["ok"] and r["total"] == 25 and r["passed"] == 25 and len(r["items"]) == 20
    assert len(r["items"][0]["title"]) == 160 and len(r["items"][0]["body"]) == 200


def test_feed_test_shows_a_service_error(tmp_path, monkeypatch):
    feeds_mod = fake_feed(monkeypatch, "")

    class Monitor:
        def __init__(self, cfg=None, decider=None):
            assert decider is None

        def explain(self, feed):
            raise RuntimeError("401 wrong key " + "x" * 500)

    monkeypatch.setattr(feeds_mod, "FeedMonitor", Monitor)
    r = panel(tmp_path).action("feed_test", {"name": "mail"})
    assert not r["ok"] and r["error"].startswith("401 wrong key") and len(r["error"]) == 400
