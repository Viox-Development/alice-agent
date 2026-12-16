"""The buddy, kairos and make_tool tools' remaining paths: actions other than status, the KAIROS status lines, and
make_tool's list, remove, failed install and argument checks."""

from __future__ import annotations

import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice import kairos, selftools
from alice.tools.base import READ, WRITE, ToolContext, ToolError
from alice.tools.companions import Buddy, Kairos
from alice.tools.selftool import MakeTool
from tests.conftest import make_config


@pytest.fixture
def ctx(tmp_path):
    c = make_config({"brain": ["a:m"]})
    c.data["kairos"] = {"enabled": False, "quiet_hours": ""}
    return ToolContext(cwd=tmp_path, config=c)


# ---------------------------------------------------------------------------------------------- buddy
def test_buddy_actions_go_to_the_buddy(ctx):
    out = Buddy().run(ctx, "rename", "  Pamuk   Kedi ")
    assert "Pamuk Kedi" in out.text
    assert "Pamuk Kedi" in Buddy().run(ctx, "pet").text


# ---------------------------------------------------------------------------------------------- kairos
def test_kairos_status_reads_and_the_rest_writes():
    assert Kairos().risk_for({"action": "status"}) == READ
    assert Kairos().risk_for({"action": "wake"}) == WRITE and Kairos().risk_for({"action": "off"}) == WRITE


def test_kairos_wake_pulls_the_next_wake_up_to_now(ctx, monkeypatch):
    monkeypatch.setattr(kairos, "_core_running", lambda: True)
    with pytest.raises(ToolError, match="KAIROS is off"):
        Kairos().run(ctx, "wake")
    assert "forced" not in kairos.load_state()  # off: no wake waits to fire later
    Kairos().run(ctx, "on")
    out = Kairos().run(ctx, "wake")
    st = kairos.load_state()
    # Compare with time.time(), the clock request_wake writes. datetime.now() keeps only microseconds, so on Windows,
    # where the clock often hasn't ticked between the two calls, its timestamp came out a fraction of a microsecond
    # below the stored float and the check failed (1797089734.2211158 <= 1797089734.221115).
    assert st["forced"] is True and st["next"] <= time.time()
    assert "next tick" in out.text


def test_kairos_off_and_unknown_action(ctx):
    assert Kairos().run(ctx, "off").text == "KAIROS turned off."
    assert kairos.is_enabled(ctx.config) is False
    with pytest.raises(ToolError, match="unknown action: nap"):
        Kairos().run(ctx, "nap")


def test_kairos_status_shows_the_next_wake_up_the_postponement_and_recent_wake_ups(ctx, monkeypatch):
    monkeypatch.setattr(kairos, "_core_running", lambda: True)
    ctx.config.data["kairos"]["enabled"] = True
    nxt = datetime(2026, 12, 12, 18, 30).timestamp()
    today = datetime.now().strftime("%Y-%m-%d")
    history = [{"ts": datetime(2026, 12, 12, 9, i).timestamp(), "summary": f"wake {i}"} for i in range(10)]
    kairos.save_state({"enabled": True, "next": nxt, "wakes": 10, "tokens": 5000, "day": today,
                       "skipped": "quiet_hours", "history": history})
    out = Kairos().run(ctx, "status").text.splitlines()
    assert out[:4] == ["KAIROS on", "next sweep: 12.12 18:30", "last postponed because: quiet_hours",
                       "10/16 sweeps and 5000/400000 tokens today"]
    assert out[4:] == [f"- 12.12 09:0{i}: wake {i}" for i in range(9, 1, -1)]  # the newest eight


# -------------------------------------------------------------------------------------------- make_tool
def test_make_tool_summary_for_other_actions():
    assert MakeTool().summary({"action": "remove", "name": "steam_recent"}) == "make_tool remove steam_recent"
    assert MakeTool().summary({"action": "list"}) == "make_tool list"


def test_make_tool_list_and_remove(monkeypatch):
    removed = []
    monkeypatch.setattr(selftools, "listing", lambda: "steam_recent: lists recent games")
    monkeypatch.setattr(selftools, "remove", lambda name: removed.append(name) or f"removed {name}")
    assert MakeTool().run(None, action="list").text == "steam_recent: lists recent games"
    assert MakeTool().run(None, action="remove", name=" Steam_Recent ").text == "removed steam_recent"
    assert removed == ["steam_recent"]


def test_make_tool_install_error_is_explained_to_the_model(monkeypatch):
    def install(name):
        raise KeyError("steam_recent was not tested")

    monkeypatch.setattr(selftools, "install", install)
    with pytest.raises(ToolError, match="^not installed: KeyError: 'steam_recent was not tested'"):
        MakeTool().run(SimpleNamespace(state={}), action="install", name="steam_recent")


def test_make_tool_install_without_a_running_agent(monkeypatch, tmp_path):
    tool = SimpleNamespace(name="steam_recent_list")
    monkeypatch.setattr(selftools, "install", lambda name: (tmp_path / "steam_recent.py", [tool]))
    out = MakeTool().run(SimpleNamespace(state={}), action="install", name="steam_recent")
    assert out.text == "Added: steam_recent.py. Tools: steam_recent_list. You can use them now."


def test_make_tool_unknown_action():
    with pytest.raises(ToolError, match="test, install, list or remove"):
        MakeTool().run(None, action="publish")
