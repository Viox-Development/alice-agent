"""The `app` tool: the permission level of a flow when the desktop app takes over, install lookups, summaries."""

from __future__ import annotations

import pytest

from alice import apps
from alice.tools import apps as appsmod
from alice.tools.apps import AppTool
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config

USER = """
[chat_web]
title = "Chat (web)"
kind = "web"
url = "https://chat.example/app"
desktop = "chat_app"
sends = ["send"]
[chat_web.flows]
send = "Open {kanal} and write {mesaj}"

[chat_app]
title = "Chat"
kind = "app"
exe = "Chat"
sends = ["send", "dm"]
[chat_app.flows]
send = "Open {kanal} and write {mesaj}"
dm = "Open the chat with {kime} and write {mesaj}"
mute = "Press the microphone button"
"""


@pytest.fixture
def user_apps(tmp_path, monkeypatch):
    f = tmp_path / "apps.toml"
    f.write_text(USER, encoding="utf-8")
    monkeypatch.setattr(apps, "user_file", lambda: f)
    return f


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


# ------------------------------------------------------------------------------- risk when the desktop app runs the flow
def test_desktop_only_dm_is_still_a_send(user_apps):
    # The web entry has no "dm" flow, but run() switches to the installed desktop app and runs its DM flow.
    # Before: risk_for looked only at the web entry's sends and called it "computer", so auto mode did not ask.
    assert AppTool().risk_for({"action": "flow", "name": "chat_web", "flow": "dm"}) == "send"


def test_desktop_counterpart_flow_that_sends_nothing_stays_computer(user_apps):
    t = AppTool()
    assert t.risk_for({"action": "flow", "name": "chat_web", "flow": "mute"}) == "computer"
    assert t.risk_for({"action": "flow", "name": "chat_web", "flow": "send"}) == "send"


def test_dm_runs_on_the_desktop_app_that_risk_for_names(user_apps, ctx, monkeypatch):
    seen = {}

    class Loop:
        def __init__(self, observer, decider, writer, min_confidence=0.0, emit=None):
            seen["observer"] = observer

        def run(self, goal, max_steps=20):
            seen["goal"] = goal
            return type("R", (), {"report": lambda self: "done"})()

    monkeypatch.setattr(appsmod, "desktop_available", lambda app: app.name == "chat_app")
    monkeypatch.setattr("alice.reflex.loop.ReflexLoop", Loop)
    monkeypatch.setattr("alice.reflex.loop.make_text_writer", lambda router: None)
    monkeypatch.setattr("alice.reflex.observers.DesktopObserver", lambda c, title: {"window": title})
    monkeypatch.setattr(appsmod, "_ensure_window", lambda app, **k: app.window_title)
    ctx.decider, ctx.router = object(), object()
    out = AppTool().run(ctx, action="flow", name="chat_web", flow="dm", args={"kime": "Ali", "mesaj": "selam"})
    assert out.text == "done" and seen["observer"] == {"window": "Chat"} and "Ali" in seen["goal"]


def test_risk_for_list_open_and_unknown_names(user_apps):
    t = AppTool()
    assert t.risk_for({"action": "list"}) == "read"
    assert t.risk_for({"action": "open", "name": "chat_web"}) == "computer"
    assert t.risk_for({"action": "flow", "name": "no_such_app", "flow": "send"}) == "computer"
    assert t.risk_for({"action": "flow", "flow": "send"}) == "computer"


def test_dangling_desktop_name_does_not_break_risk_for(tmp_path, monkeypatch):
    f = tmp_path / "apps.toml"
    f.write_text('[solo]\nkind = "web"\nurl = "https://s.example"\ndesktop = "gone"\nsends = ["post"]\n'
                 '[solo.flows]\npost = "Post {text}"\n', encoding="utf-8")
    monkeypatch.setattr(apps, "user_file", lambda: f)
    t = AppTool()
    assert t.risk_for({"action": "flow", "name": "solo", "flow": "post"}) == "send"
    assert t.risk_for({"action": "flow", "name": "solo", "flow": "other"}) == "computer"


# ------------------------------------------------------------------------------- desktop_available
@pytest.fixture
def fresh_cache(monkeypatch):
    cache: dict[str, bool] = {}
    monkeypatch.setattr(appsmod, "_installed", cache)
    return cache


def test_open_window_counts_without_install_lookup(fresh_cache, monkeypatch):
    monkeypatch.setattr("alice.tools.desktop.list_windows", lambda: ["Spotify Premium"])
    monkeypatch.setattr("alice.tools.desktop.find_installed_apps", lambda *a, **k: pytest.fail("no lookup"))
    assert appsmod.desktop_available(apps.find("spotify")) is True and fresh_cache == {}


def test_install_lookup_is_remembered(fresh_cache, monkeypatch):
    calls = []

    def find_installed(name, limit=0):
        calls.append((name, limit))
        return [{"name": name}]

    monkeypatch.setattr("alice.tools.desktop.list_windows", lambda: ["Not Defteri"])
    monkeypatch.setattr("alice.tools.desktop.find_installed_apps", find_installed)
    app = apps.find("spotify")
    assert appsmod.desktop_available(app) is True and appsmod.desktop_available(app) is True
    assert calls == [("Spotify", 1)] and fresh_cache == {"spotify": True}


def test_window_list_error_falls_back_to_install_lookup(fresh_cache, monkeypatch):
    def broken():
        raise RuntimeError("no display")

    monkeypatch.setattr("alice.tools.desktop.list_windows", broken)
    monkeypatch.setattr("alice.tools.desktop.find_installed_apps", lambda *a, **k: [])
    assert appsmod.desktop_available(apps.App(name="x", title="Thing", kind="app")) is False
    assert fresh_cache == {"thing": False}


def test_install_lookup_error_counts_as_not_installed(fresh_cache, monkeypatch):
    def boom(*a, **k):
        raise OSError("registry")

    monkeypatch.setattr("alice.tools.desktop.list_windows", lambda: [])
    monkeypatch.setattr("alice.tools.desktop.find_installed_apps", boom)
    assert appsmod.desktop_available(apps.find("spotify")) is False and fresh_cache == {"spotify": False}


# ------------------------------------------------------------------------------- run and summary
def test_flow_needs_the_decision_engine(ctx, monkeypatch):
    monkeypatch.setattr(appsmod, "desktop_available", lambda app: False)
    with pytest.raises(ToolError, match="decision engine"):
        AppTool().run(ctx, action="flow", name="whatsapp", flow="send", args={"kime": "a", "mesaj": "b"})


def test_summary_lines():
    t = AppTool()
    assert t.summary({"action": "list"}) == "defined apps"
    assert t.summary({"action": "flow", "name": "wp", "flow": "send"}) == "wp · send"
    assert "spotify" in t.summary({"action": "open", "name": "spotify"})
    assert t.summary({}).strip() != ""
