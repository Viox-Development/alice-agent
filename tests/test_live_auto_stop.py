"""ALICE Live's end of speech (#1553): an optional pause that ends the recording, and the timing log that shows the
time from the last word to the transcript."""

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


def cfg(value):
    return SimpleNamespace(data={"live": {"auto_stop": value}})


@pytest.mark.parametrize("value, want", [(0, 0.0), (None, 0.0), ("x", 0.0), (-1, 0.0), (0.8, 0.8), ("1.2", 1.2),
                                         (2, 2.0), (30, live.AUTO_STOP_MAX)])
def test_auto_stop_never_cuts_a_sentence(value, want):
    assert live.auto_stop(cfg(value)) == want


def test_one_press_and_a_sentence_are_enough_by_default():
    """Off by default, a press recorded for up to a minute and nothing said was sent until the next press: "it doesn't hear
    me and never lets go of the microphone"."""
    assert default_config_dict()["live"]["auto_stop"] == live.AUTO_STOP == 1.2
    assert live.auto_stop(SimpleNamespace(data={})) == 1.2


def test_the_bar_reads_it_from_the_state():
    st = SimpleNamespace(cfg=cfg(1.2), ctx=SimpleNamespace(state={}), agent=SimpleNamespace(busy=False), live=None)
    assert live.live_state(st)["auto_stop"] == 1.2


def test_settings_offer_it_on_the_computer_page():
    assert AppState.ASSISTANT_SETTINGS[("live", "auto_stop")] == (0, 0.8, 1.2, 2)
    js = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    page = js[js.index("SX_DRAW.computer"):js.index("/* ================================================================== Tools")]
    assert '(x) => sxSet("live", "auto_stop", Number(x)' in page


def test_the_page_ends_the_recording_after_the_pause():
    assert "function endOfSpeech(now)" in JS and "live.autoStop * 1000" in JS
    assert "if (isVoice(lv, now))" in JS and "endOfSpeech(now)) { stopRec(); return; }" in JS
    # nothing heard yet: a held key waits, a press gives up after ten seconds and says so
    body = JS[JS.index("function endOfSpeech"):JS.index("async function startRec")]
    assert "if (!voiceTimes.heard) return now - voiceTimes.start > (voiceTimes.held ? MAX_QUIET : NOBODY);" in body
    assert 'source: "live", tail_ms: tail' in JS


@pytest.fixture
def app(workdir):
    c = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def test_transcribe_logs_the_timing_without_the_words(app, monkeypatch):
    state, client = app
    monkeypatch.setattr(state, "transcribe", lambda data, name: "open the secret diary")
    r = client.post("/api/transcribe", json={"audio": base64.b64encode(b"x" * 3000).decode(), "mime": "audio/webm",
                                             "source": "quick", "tail_ms": 1250}).json()
    assert r["ok"] and r["text"] == "open the secret diary" and isinstance(r["stt_ms"], int)
    log = (alice_home() / "logs" / "voice-timing.log").read_text(encoding="utf-8")
    assert "source=quick tail_ms=1250 stt_ms=" in log and "audio_bytes=3000 chars=21" in log
    assert "diary" not in log


def test_a_bad_tail_is_logged_as_unknown(app, monkeypatch):
    state, client = app
    monkeypatch.setattr(state, "transcribe", lambda data, name: "hi")
    client.post("/api/transcribe", json={"audio": base64.b64encode(b"y" * 10).decode(), "tail_ms": "soon",
                                         "source": "<script>"})
    log = (alice_home() / "logs" / "voice-timing.log").read_text(encoding="utf-8")
    assert "source=script tail_ms=-1" in log


@pytest.mark.parametrize("text, nothing", [
    ("Altyazı M.K.", True), ("ALTYAZI M.K.", True), (" ... ", True), ("İzlediğiniz için teşekkürler.", True),
    ("Abone olmayı unutmayın.", True), ("Thanks for watching!", True),
    ("altyazıyı aç", False), ("kanala abone ol", False), ("Ne?", False), ("teşekkürler", False), ("dur", False)])
def test_what_whisper_makes_up_in_silence_is_no_request(app, monkeypatch, text, nothing):
    state, client = app
    monkeypatch.setattr(state, "_stt", SimpleNamespace(transcribe_file=lambda data, name: text))
    r = client.post("/api/transcribe", json={"audio": base64.b64encode(b"x" * 3000).decode(), "mime": "audio/webm", "source": "live"})
    assert r.json()["text"] == ("" if nothing else text)
    assert live.pause(state, b"x", "speech.webm")["text"] == ("" if nothing else text.strip())
