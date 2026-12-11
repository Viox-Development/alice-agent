"""In-app call: when the user speaks while ALICE is still answering, nothing of the interrupted answer is spoken, even
when its text streams in after the new turn has started."""

from __future__ import annotations

import threading

import pytest

from alice.app import call
from alice.app.server import AppState
from alice.voice.tone import SentenceSplitter
from tests.conftest import FakeProvider, make_config
from tests.test_call import FakeTTS, wait_for


@pytest.fixture
def calls(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    tts = FakeTTS()
    state._calls = call.CallManager(state, tts_factory=lambda: tts)
    events = state.bus.subscribe()
    yield state, prov, tts, events
    call.register(None)


def _spoken_until_done(events, turn):
    done, seen = wait_for(events, lambda e: e["type"] == "call_turn_done" and e["turn"] == turn)
    spoken = [e["text"] for e in seen if e["type"] == "call_audio"]
    return done, spoken


@pytest.mark.parametrize("run", range(3))  # the old answer arrives right after the stop: it used to win the race
def test_answer_that_arrives_right_after_a_barge_in_is_not_spoken(calls, run):
    state, prov, tts, events = calls
    cid = state.calls.start()["id"]
    wait_for(events, lambda e: e["type"] == "call_audio")  # the greeting
    chat = state.calls.call.chat
    started, release = threading.Event(), threading.Event()

    def script(model, messages, tools, **kw):
        if "uzun bir şey anlat" in str(messages[-1]["content"]):
            started.set()
            release.wait(5)
            return "Eski cevabın ilk cümlesi. Eski cevabın ikinci cümlesi."
        return "Yeni cevap."

    prov.script = script
    orig_stop = chat.agent.stop

    def stop(*a, **k):
        orig_stop(*a, **k)
        release.set()  # no delay: the old reply streams while the new turn is already the current one

    chat.agent.stop = stop
    assert state.calls.say(cid, "uzun bir şey anlat")["turn"] == 1
    assert started.wait(5)
    assert state.calls.say(cid, "dur, saat kaç")["turn"] == 2
    done, spoken = _spoken_until_done(events, 2)
    if "Yeni cevap." not in spoken:  # speech may come after the turn ends
        spoken.append(wait_for(events, lambda e: e["type"] == "call_audio")[0]["text"])
    assert spoken == ["Yeni cevap."]
    assert not any("Eski" in t for t in tts.said)
    state.calls.hangup(cid)


def test_streamed_sentences_carry_the_turn_that_produced_them(calls):
    """The stream hook tags each sentence with the turn whose answer is streaming, not the call's turn at the time."""
    state, prov, tts, events = calls
    cid = state.calls.start()["id"]
    wait_for(events, lambda e: e["type"] == "call_audio")
    c = state.calls.call
    queued = []
    state.calls._say = lambda cc, text, turn=None: queued.append((text, turn))
    box = c.chat._call_splitter
    # Turn 1 is streaming when the user barges in (turn 2); its splitter is still the active one.
    c.turn = 1
    box["s"] = SentenceSplitter()
    box["turn"] = 1
    c.turn = 2
    c.chat.ui.stream_delta("Eski cümle bitti. Yarım")
    assert queued and all(turn == 1 for _text, turn in queued)
    state.calls.hangup(cid)
