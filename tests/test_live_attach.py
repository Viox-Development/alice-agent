"""ALICE Live: attach the window in front (#1558)."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from alice.app import live_attach
from alice.app.server import AppServer, AppState
from alice.safety import privacy
from alice.safety.privacy import WindowInfo
from tests.conftest import FakeProvider, make_config

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8")


def test_the_bar_itself_and_slivers_are_skipped_on_windows(monkeypatch):
    monkeypatch.setattr(live_attach.sys, "platform", "win32")
    wins = [WindowInfo("ALICE Live", "python.exe", (0, 900, 640, 972), True),
            WindowInfo("", "explorer.exe", (0, 0, 10, 10)),
            WindowInfo("Invoice - Acrobat", "Acrobat.exe", (100, 100, 900, 700)),
            WindowInfo("Mail", "outlook.exe", (0, 0, 800, 600))]
    assert live_attach.front_window(wins).title == "Invoice - Acrobat"
    assert live_attach.front_window([wins[0]]) is None


def test_elsewhere_the_window_the_system_says_is_in_front(monkeypatch):
    monkeypatch.setattr(live_attach.sys, "platform", "linux")
    monkeypatch.setattr(privacy, "foreground_window", lambda: WindowInfo("Notes", "gedit", None, True))
    wins = [WindowInfo("Notes", "gedit", (5, 5, 400, 300))]
    assert live_attach.front_window(wins).rect == (5, 5, 400, 300)
    monkeypatch.setattr(privacy, "foreground_window", lambda: WindowInfo("ALICE Live", "python", None, True))
    assert live_attach.front_window(wins) is None


def test_capture_takes_the_picture_and_the_text(monkeypatch):
    win = WindowInfo("Invoice - Acrobat", "Acrobat.exe", (100, 100, 900, 700))
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: win)
    monkeypatch.setattr(privacy, "current_policy", lambda: SimpleNamespace(active=False))
    seen = {}
    monkeypatch.setattr(live_attach, "_picture", lambda rect: seen.setdefault("rect", rect) and "PNG64")
    monkeypatch.setattr(live_attach, "_text", lambda title: "Total 120 TL")
    out = live_attach.capture(SimpleNamespace(data={}))
    assert out == {"title": "Invoice - Acrobat", "app": "Acrobat.exe", "image": "PNG64", "text": "Total 120 TL"}
    assert seen["rect"] == (100, 100, 900, 700)


def test_an_excluded_app_is_never_taken(monkeypatch):
    win = WindowInfo("Bank", "bank.exe", (0, 0, 800, 600))
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: win)
    monkeypatch.setattr(privacy, "current_policy", lambda: SimpleNamespace(active=True))
    monkeypatch.setattr(privacy, "excluded_app", lambda w, pol, target="": "bank")
    monkeypatch.setattr(live_attach, "_picture", lambda rect: pytest.fail("took a picture of an excluded app"))
    with pytest.raises(live_attach.AttachError, match="excluded"):
        live_attach.capture(SimpleNamespace(data={}))


def test_no_window_says_what_to_do(monkeypatch):
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: None)
    with pytest.raises(live_attach.AttachError, match="click the window"):
        live_attach.capture(SimpleNamespace(data={}))


def test_text_is_the_trees_words_once_and_capped(monkeypatch):
    import alice.tools.desktop as desktop

    items = [{"name": "Total", "value": "120 TL"}, {"name": "Total", "value": "120 TL"}, {"name": "Pay", "value": ""},
             {"name": "x" * 7000, "value": ""}]
    monkeypatch.setattr(desktop, "collect_ui_elements", lambda ctx, title=None, limit=0, budget=0: ("t", items))
    text = live_attach._text("Invoice")
    assert text.startswith("Total 120 TL\nPay\n") and len(text) == live_attach.MAX_TEXT
    monkeypatch.setattr(desktop, "collect_ui_elements", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    assert live_attach._text("Invoice") == ""


@pytest.fixture
def app(workdir):
    c = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def test_the_route_answers_the_capture_or_why_not(app, monkeypatch):
    _state, client = app
    png = base64.b64encode(b"\x89PNG").decode()
    monkeypatch.setattr(live_attach, "capture", lambda cfg: {"title": "W", "app": "a", "image": png, "text": ""})
    r = client.post("/api/live/attach", json={}).json()
    assert r["ok"] and r["image"] == png

    def refuse(cfg):
        raise live_attach.AttachError("nope")

    monkeypatch.setattr(live_attach, "capture", refuse)
    r = client.post("/api/live/attach", json={})
    assert r.status_code == 409 and r.json()["error"] == "nope"


def test_the_bar_attaches_and_sends_it_with_the_next_message():
    html = (STATIC / "live.html").read_text(encoding="utf-8")
    assert 'id="attachBtn"' in html and 'id="att"' in html and 'id="attDrop"' in html
    assert 'api("/api/live/attach", {})' in JS
    assert "body.images = [att.image];" in JS and 'body.files = [{ name:' in JS
    assert 'e.ctrlKey && e.shiftKey && e.code === "KeyA"' in JS
