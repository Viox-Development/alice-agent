"""ALICE Live gets ready while the user still talks (#1555): prewarm, what was said so far, and the time from the last
word to the first action."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from alice.app import live
from alice.app.server import AppServer, AppState
from alice.config import alice_home, default_config_dict
from tests.conftest import FakeProvider, make_config

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8")


def test_off_by_default():
    assert default_config_dict()["live"]["stream"] is False
    assert live.stream_on(SimpleNamespace(data={})) is False
    assert live.stream_on(SimpleNamespace(data={"live": {"stream": "on"}})) is True
    assert AppState.ASSISTANT_SETTINGS[("live", "stream")] == (True, False)


class Engine:
    def __init__(self):
        self.warmed = 0

    def warm_up(self):
        self.warmed += 1


def test_prewarm_opens_lives_chat_and_warms_engines_that_can(monkeypatch):
    class Inline:
        def __init__(self, target, **kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(live.threading, "Thread", Inline)
    eng = Engine()
    opened = []
    st = SimpleNamespace(cfg=SimpleNamespace(data={}), _stt=SimpleNamespace(engines=[eng, object()]),
                         live_chat=lambda: opened.append(1))
    live.prewarm(st)
    assert opened == [1] and eng.warmed == 1


def test_a_partial_opens_the_tools_it_points_to_and_never_starts_a_turn():
    enabled = []
    chat = SimpleNamespace(busy=False, agent=SimpleNamespace(_enable_groups_for=enabled.append))
    st = SimpleNamespace(cfg=SimpleNamespace(data={}),
                         _stt=SimpleNamespace(transcribe_file=lambda data, name: "youtube'u aç"),
                         live_chat=lambda: chat)
    assert live.partial(st, b"x", "speech.webm") == "youtube'u aç"
    assert enabled == ["youtube'u aç"]
    chat.busy = True  # a working turn's tools are its own business
    live.partial(st, b"x", "speech.webm")
    assert enabled == ["youtube'u aç"]


def test_first_action_timing_is_logged():
    live.log_first_action(1830)
    live.log_first_action("soon")
    log = (alice_home() / "logs" / "voice-timing.log").read_text(encoding="utf-8")
    assert "source=live first_action_ms=1830" in log and "soon" not in log


@pytest.fixture
def app(workdir):
    c = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def test_partials_are_refused_unless_streaming_is_on(app, monkeypatch):
    state, client = app
    audio = base64.b64encode(b"x" * 100).decode()
    assert client.post("/api/live/partial", json={"audio": audio}).status_code == 409
    state.cfg.data.setdefault("live", {})["stream"] = True
    monkeypatch.setattr(live, "partial", lambda st, data, name: "open")
    r = client.post("/api/live/partial", json={"audio": audio}).json()
    assert r == {"ok": True, "text": "open"}
    assert client.post("/api/live/prewarm", json={}).json()["ok"]
    assert client.post("/api/live/timing", json={"first_action_ms": 900}).json()["ok"]


def test_the_bar_streams_shows_and_measures():
    assert 'rec.start(live.stream ? 1000 : undefined);' in JS and 'api("/api/live/partial"' in JS
    assert 'api("/api/live/prewarm", {});' in JS
    assert 'case "listening": return live.note ? live.note : live.partial ?' in JS
    assert 'api("/api/live/timing", { first_action_ms:' in JS and "live.lastWordAt = voiceTimes.last || 0;" in JS
