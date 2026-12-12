"""Call paths the other call tests don't reach: a model change mid-answer drops the half sentence, the speech engine
built from config, sentences that are empty or belong to an older turn, a live call whose chat can't be saved, and the
phone microphone log line."""

from __future__ import annotations

import queue
import threading
import time

import pytest

from alice.app import call
from alice.app.call import Call, CallManager
from alice.voice.tone import SentenceSplitter
from alice.app.server import AppState
from tests.conftest import FakeProvider, make_config
from tests.test_call import FakeRealtime, FakeTTS, wait_for


@pytest.fixture
def setup(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    tts = FakeTTS()
    state._calls = call.CallManager(state, tts_factory=lambda: tts)
    events = state.bus.subscribe()
    yield state, prov, tts, events
    call.register(None)


@pytest.fixture
def mgr(setup):
    state, prov, tts, events = setup
    return state, state.calls, tts, events


def test_a_model_change_mid_answer_drops_the_half_sentence(mgr):
    state, calls, tts, events = mgr
    cid = calls.start()["id"]
    wait_for(events, lambda e: e["type"] == "call_audio")
    box = calls.call.chat._call_splitter
    box["s"] = SentenceSplitter()
    box["s"].buf = "half a sent"
    calls.call.chat.ui.stream_reset()
    assert box["s"].buf == ""
    calls.hangup(cid)


def test_the_speech_engine_comes_from_config_once(setup, monkeypatch):
    from alice.voice import tts as tts_mod

    state = setup[0]
    made = []
    monkeypatch.setattr(tts_mod, "make_tts", lambda cfg: made.append(cfg) or FakeTTS())
    m = CallManager(state, publish=lambda e: None)
    assert m._speech_engine() is m._speech_engine()
    assert made == [state.cfg]


def test_empty_sentences_and_ended_calls_are_not_queued():
    m = CallManager.__new__(CallManager)
    m._speech = queue.Queue()
    c = Call(id="c1", outbound=False, state="active")
    m._say(c, "  ")
    m._say(c, call.END_MARK)
    c.state = "ended"
    m._say(c, "Hello.")
    assert m._speech.empty() and c.seg == 0


def test_sentences_from_an_older_turn_are_not_spoken(setup):
    state = setup[0]
    published, tts = [], FakeTTS()
    m = CallManager(state, tts_factory=lambda: tts, publish=published.append)
    c = Call(id="c1", outbound=False, state="active", turn=2)
    m._speech.put((c, 1, 1, "Old answer."))
    m._speech.put((c, 2, 2, "New answer."))
    end = time.time() + 5
    while not published and time.time() < end:
        time.sleep(0.02)
    m._speech.put(None)  # stop the speaker thread
    assert [e["text"] for e in published] == ["New answer."] and tts.said == ["New answer."]


def test_a_live_call_ends_cleanly_when_its_chat_cannot_be_saved(setup):
    state, prov, tts, events = setup
    state._calls = CallManager(state, tts_factory=lambda: tts, live_factory=FakeRealtime)
    r = state.call_action("start", {})
    c = state.calls.call

    def broken():
        raise OSError("disk full")

    c.chat.save = broken
    wait_for(events, lambda e: e["type"] == "call_pcm")
    live = [t for t in threading.enumerate() if t.name == "alice-call-live"]
    state.call_action("hangup", {"id": r["id"]})
    for t in live:
        t.join(5)
    assert live and not any(t.is_alive() for t in live)


def test_the_phone_microphone_level_is_logged_when_the_live_session_is_real(setup, monkeypatch):
    from alice.voice import assistant

    lines, published = [], []
    monkeypatch.setattr(assistant, "voice_log", lines.append)
    m = CallManager(setup[0], publish=published.append)  # no live factory: the real Realtime path
    c = Call(id="c1", outbound=False, state="active", live=True, mic_bytes=4096, mic_peak=16384)
    m._mic_check(c, wait=0)
    assert lines == ["call: phone microphone 4 kB, peak level 50%"]
    assert published == []  # audio arrived: no warning to the phone


def test_audio_older_than_forty_sentences_is_dropped(setup):
    state = setup[0]
    published, tts = [], FakeTTS()
    m = CallManager(state, tts_factory=lambda: tts, publish=published.append)
    c = Call(id="c1", outbound=False, state="active", turn=1)
    m._speech.put((c, 1, 1, "First."))
    m._speech.put((c, 50, 1, "Much later."))
    end = time.time() + 5
    while len(published) < 2 and time.time() < end:
        time.sleep(0.02)
    m._speech.put(None)  # stop the speaker thread
    assert list(c.audio) == [50]  # the phone already played sentence 1; keeping it would only grow memory
