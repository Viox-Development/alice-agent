"""Edge paths of the hook runner (broken hooks.toml shapes, a hook that cannot start or times out, killing a stuck
hook without psutil) and of the core tools (metrics status, feeds actions that need a name, test_action errors)."""

from __future__ import annotations

import subprocess

import pytest

from alice import hooks as hk
from alice.core import feeds as F
from alice.core import feedfile
from alice.tools.base import ToolContext, ToolError
from alice.tools.core import Feeds, Metrics, _obj_arg
from tests.conftest import make_config


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    return tmp_path


# ------------------------------------------------------------------------------------------------ hooks file
@pytest.mark.parametrize("text", ["hooks = 5\n", "Stop = 3\n", 'hooks = "x"\n', "[hooks]\nStop = [1, 2]\n"])
def test_odd_hooks_files_give_no_hooks_instead_of_raising(home, text):
    (home / "hooks.toml").write_text(text, encoding="utf-8")
    assert hk.file_hooks() == []
    h = hk.Hooks.from_config(make_config({"brain": ["a:m"]}), home)
    assert not h.has("Stop") and h.run("Stop", {}) == []


def test_a_single_table_counts_as_one_hook(home):
    (home / "hooks.toml").write_text('[hooks.Stop]\ncommand = "echo hi"\n\n[[hooks.PreToolUse]]\n'
                                     'command = "echo pre"\n', encoding="utf-8")
    assert [(h.event, h.command) for h in hk.file_hooks()] == [("PreToolUse", "echo pre"), ("Stop", "echo hi")]


def test_config_hooks_with_a_bad_shape_do_not_break_from_config(home):
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["hooks"] = 7
    assert hk.Hooks.from_config(cfg, home).hooks == []
    cfg.data["hooks"] = {"Stop": {"command": "make lint"}}
    assert [h.command for h in hk.Hooks.from_config(cfg, home).hooks] == ["make lint"]


def test_unreadable_hooks_file_and_bad_matcher(home):
    (home / "hooks.toml").write_text("[[hooks.Stop]\nbroken", encoding="utf-8")
    assert hk.file_hooks() == []
    # A matcher that is not a regex (only possible by hand) still matches its exact text.
    h = hk.Hook("PreToolUse", "x", matcher="(")
    assert h.matches("(") and not h.matches("edit_file")
    with pytest.raises(ValueError, match="empty"):
        hk.add_hook("Stop", "   ")


# ------------------------------------------------------------------------------------------------ running hooks
def test_a_hook_that_cannot_start_reports_and_can_block(home, monkeypatch):
    def boom(*a, **k):
        raise OSError("no shell")

    monkeypatch.setattr(subprocess, "Popen", boom)
    soft = hk.Hook("PreToolUse", "x")
    hard = hk.Hook("PreToolUse", "y", on_failure="block")
    res = hk.Hooks([soft, hard], home).run("PreToolUse", {"args": {}}, "edit_file")
    assert [r.code for r in res] == [1, 1] and "could not be run: no shell" in res[0].stderr
    assert not res[0].blocked and res[1].blocked


class _Proc:
    pid = 4242

    def __init__(self, first: Exception):
        self.first = first
        self.calls = 0
        self.killed = False

    def communicate(self, data=None, timeout=None):
        self.calls += 1
        if self.calls == 1:
            raise self.first
        raise subprocess.TimeoutExpired("x", timeout)  # still stuck after the kill: must not hang or raise

    def kill(self):
        self.killed = True
        raise OSError("already gone")


def test_a_pipe_error_kills_the_hook(home, monkeypatch):
    p = _Proc(OSError("broken pipe"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: p)
    monkeypatch.setattr("alice.tools.shell.kill_tree", lambda pid: (_ for _ in ()).throw(ImportError("psutil")))
    r = hk.Hooks([], home)._run_one(hk.Hook("Stop", "x"), {}, "")
    assert r.code == 1 and "could not be run: broken pipe" in r.stderr
    assert p.killed and p.calls == 2


def test_a_timed_out_hook_is_killed_by_its_tree(home, monkeypatch):
    p = _Proc(subprocess.TimeoutExpired("x", 1))
    killed = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: p)
    monkeypatch.setattr("alice.tools.shell.kill_tree", killed.append)
    r = hk.Hooks([], home)._run_one(hk.Hook("Stop", "sleep 99", timeout=1), {}, "")
    assert r.code == 1 and "did not finish within 1s" in r.stderr
    assert killed == [4242] and not p.killed


def test_decision_skips_non_object_json_and_bad_values(home):
    h = hk.Hook("PreToolUse", "x")
    res = [hk.HookResult(h, 0, "[1, 2]", ""), hk.HookResult(h, 0, "{not json", ""),
           hk.HookResult(h, 0, '{"permissionDecision": "maybe", "updatedInput": "x"}', ""),
           hk.HookResult(h, 2, '{"permissionDecision": "deny"}', "")]
    assert hk.decision(res) == {}


# ------------------------------------------------------------------------------------------------ metrics
def test_metrics_status_when_the_core_runs(workdir, monkeypatch):
    monkeypatch.setattr("alice.core.service.read_state", lambda: {
        "running": True, "mode": "flight", "forced": True,
        "policy": {"min_severity": "warning", "voice": False, "local_gpu": True}})
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["core_store"] = object()
    out = Metrics().run(ctx, action="status").text
    assert out == ("the core is running, mode: flight (pinned by hand), lowest notification: warning, voice: False, "
                   "local GPU: True")


def test_obj_arg_needs_an_object():
    assert _obj_arg("when", None) == {} and _obj_arg("when", {"a": 1}) == {"a": 1}
    with pytest.raises(ToolError, match="must be a JSON object"):
        _obj_arg("when", "[1]")


# ------------------------------------------------------------------------------------------------ feeds
@pytest.fixture
def ffile(tmp_path, monkeypatch):
    p = tmp_path / "feeds.toml"
    monkeypatch.setattr(F, "feeds_path", lambda: p)
    monkeypatch.setattr(feedfile, "feeds_path", lambda: p)
    monkeypatch.setattr(F, "state_path", lambda: tmp_path / "st.json")
    return p


@pytest.fixture
def ctx(workdir, monkeypatch):
    monkeypatch.setenv("STEAM_API_KEY", "k")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "t")
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_feeds_summary_and_risk():
    t = Feeds()
    assert t.summary({"action": "add", "name": "x"}) == "add x" and t.summary({"action": "remove"}) == "remove"
    assert t.summary({"action": "test_action", "connector": "steam", "connector_action": "profile"}) == \
        "steam.profile"
    assert t.summary({"action": "list"}) == "list"
    assert t.risk_for({"action": "connectors"}) == "read" and t.risk_for({"action": "test_action"}) == "network"
    assert t.risk_for({"action": "add", "agent": "summarize"}) == "danger" and t.risk_for({"action": "add"}) == "write"


def test_feeds_actions_that_need_a_name_or_a_known_feed(ffile, ctx):
    t = Feeds()
    for action in ("remove", "enable", "disable", "test"):
        with pytest.raises(ToolError, match=f"{action} needs name"):
            t.run(ctx, action=action)
    assert t.run(ctx, action="remove", name="ghost").text == "no feed: ghost"
    assert t.run(ctx, action="enable", name="ghost").text == "no feed: ghost"
    with pytest.raises(ToolError, match="no feed: ghost"):
        t.run(ctx, action="test", name="ghost")
    with pytest.raises(ToolError, match="unknown action: nope"):
        t.run(ctx, action="nope")
    with pytest.raises(ToolError, match="add needs name, connector and connector_action"):
        t.run(ctx, action="add", name="x")


def test_feeds_list_shows_file_errors(ffile, ctx):
    ffile.write_text('[[feed]]\nname = "x"\n', encoding="utf-8")
    out = Feeds().run(ctx, action="list").text
    assert out.startswith("error: ")


def test_feeds_add_turns_a_file_error_into_a_tool_error(ffile, ctx, monkeypatch):
    def refuse(feed):
        raise ValueError("feed already exists: x")

    monkeypatch.setattr(feedfile, "add_feed", refuse)
    with pytest.raises(ToolError, match="already exists"):
        Feeds().run(ctx, action="add", name="x", connector="steam", connector_action="profile",
                    args={"steamids": "1"})


def test_test_action_errors(ctx, monkeypatch):
    from alice.connect import runner

    t = Feeds()
    with pytest.raises(ToolError, match="no such connection: slack"):
        t.run(ctx, action="test_action", connector="slack", connector_action="x")
    with pytest.raises(ToolError, match="Available: "):
        t.run(ctx, action="test_action", connector="steam", connector_action="nope")
    with pytest.raises(ToolError, match="changes/sends something"):
        t.run(ctx, action="test_action", connector="discord", connector_action="send")
    monkeypatch.setattr(runner, "ready", lambda m: (False, "no key"))
    with pytest.raises(ToolError, match="is not ready: no key"):
        t.run(ctx, action="test_action", connector="steam", connector_action="profile", args={"steamids": "1"})
    monkeypatch.setattr(runner, "ready", lambda m: (True, ""))

    def fail(*a, **k):
        raise runner.ConnectError("HTTP 500")

    monkeypatch.setattr(runner, "call", fail)
    with pytest.raises(ToolError, match="HTTP 500"):
        t.run(ctx, action="test_action", connector="steam", connector_action="profile", args={"steamids": "1"})
    monkeypatch.setattr(runner, "call", lambda *a, **k: {"one": 1})
    out = t.run(ctx, action="test_action", connector="discord", connector_action="messages",
                args={"channel_id": "1"}).text
    assert out.startswith("1 items. The first 1")


def test_feeds_test_shows_verdicts_and_poll_errors(ffile, ctx, monkeypatch):
    from types import SimpleNamespace as NS

    t = Feeds()
    t.run(ctx, action="add", name="g", connector="steam", connector_action="profile", args={"steamids": "1"},
          mode="change", watch=["gameextrainfo"], id_field="steamid", severity="info")
    verdicts = [NS(ok=True, title="Ali", body="DCS", reason="matched", severity="urgent"),
                NS(ok=True, title="Ayşe", body="", reason="matched", severity="info"),
                NS(ok=False, title="Can", body="", reason="no change", severity="info")]
    monkeypatch.setattr(F.FeedMonitor, "explain", lambda self, feed: verdicts)
    out = t.run(ctx, action="test", name="g").text.split("\n")
    assert out == ["2/3 items pass", "✓ Ali — DCS  (matched, urgent)", "✓ Ayşe  (matched)", "✗ Can  (no change)"]

    def down(self, feed):
        raise ConnectionError("steam is down")

    monkeypatch.setattr(F.FeedMonitor, "explain", down)
    with pytest.raises(ToolError, match="could not poll: steam is down"):
        t.run(ctx, action="test", name="g")


def test_metrics_health_uses_the_health_report(workdir, monkeypatch):
    seen = []
    monkeypatch.setattr("alice.health_report.summary_now", lambda cfg, st: seen.append(st) or "all good")
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    store = ctx.state["core_store"] = object()
    assert Metrics().run(ctx, action="health").text == "all good" and seen == [store]
