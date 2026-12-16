"""In-app call: ALICE ringing the user, the user interrupting ALICE, and the live call's text and reconnects."""

from __future__ import annotations

import queue
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.app import call
from alice.app.server import AppState
from alice.config import alice_home
from tests.conftest import FakeProvider, make_config
from tests.test_call import FakeRealtime, FakeTTS, wait_for


@pytest.fixture
def setup(workdir):
    # Same app as the `setup` fixture in tests/test_call.py (a fixture can't be imported without shadowing it).
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    tts = FakeTTS()
    state._calls = call.CallManager(state, tts_factory=lambda: tts)
    events = state.bus.subscribe()
    yield state, prov, tts, events
    call.register(None)


class RingClock:
    """Stands in for `call.time` so the ring timeout waits for the test instead of RING_SECONDS."""

    def __init__(self):
        self.go = threading.Event()
        self.slept: list[float] = []
        self.time, self.monotonic = time.time, time.monotonic

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.go.wait(5)


def _until(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


# ------------------------------------------------------------------------------------------------- ring


def test_unanswered_ring_becomes_a_missed_call_after_ring_seconds(setup, monkeypatch):
    state, prov, tts, events = setup
    clock = RingClock()
    monkeypatch.setattr(call, "time", clock)
    r = state.calls.ring("  Proje bitti  ", "")
    assert r["ok"]
    ev, _ = wait_for(events, lambda e: e["type"] == "call")
    assert ev == {"type": "call", "id": r["id"], "reason": "Proje bitti", "text": "Proje bitti", "from": "alice"}
    assert _until(lambda: clock.slept == [call.RING_SECONDS])  # the timeout waits RING_SECONDS, faked here
    assert state.calls.view()["state"] == "ringing"
    clock.go.set()
    end, _ = wait_for(events, lambda e: e["type"] == "call_end")
    assert end["reason"] == "missed" and end["outbound"] and end["text"] == "Proje bitti"
    info, _ = wait_for(events, lambda e: e["type"] == "info")
    assert "didn't pick up" in info["text"] and "Proje bitti" in info["text"]
    assert state.calls.active() is None and state.calls.view()["end_reason"] == "missed"


def test_answered_ring_is_not_turned_into_a_missed_call(setup, monkeypatch):
    state, prov, tts, events = setup
    clock = RingClock()
    monkeypatch.setattr(call, "time", clock)
    cid = state.calls.ring("Hatırlatma", "Toplantın beş dakika sonra.")["id"]
    assert _until(lambda: clock.slept)
    r = state.calls.answer(cid)
    assert r["ok"] and r["state"] == "active" and r["outbound"]
    spoken, _ = wait_for(events, lambda e: e["type"] == "call_audio")
    assert spoken["text"] == "Toplantın beş dakika sonra."
    clock.go.set()  # the ring timeout wakes up after the user already answered
    time.sleep(0.2)
    assert state.calls.view()["state"] == "active"
    while True:
        try:
            ev = events.get_nowait()
        except queue.Empty:
            break
        assert ev["type"] != "call_end" and "didn't pick up" not in str(ev.get("text", ""))
    # Answering again only reports the call.
    again = state.calls.answer(cid)
    assert again["ok"] and again["id"] == cid and again["state"] == "active"
    state.calls.hangup(cid)


def test_ring_while_a_call_is_open_is_refused(setup, monkeypatch):
    state, prov, tts, events = setup
    monkeypatch.setattr(call, "time", RingClock())
    first = state.calls.ring("Bir", "Bir.")
    second = state.calls.ring("İki", "İki.")
    assert first["ok"] and second == {"ok": False, "error": "there is already a call"}
    assert state.calls.view()["id"] == first["id"]
    assert state.call_action("start", {})["id"] == first["id"]  # the user calling at that moment answers it
    assert state.call_action("start", {}) == {"ok": False, "error": "there is already a call"}
    state.calls.hangup(first["id"])


def test_answering_an_ended_call_is_not_ok(setup, monkeypatch):
    state, prov, tts, events = setup
    monkeypatch.setattr(call, "time", RingClock())
    cid = state.calls.ring("Uyarı", "GPU sıcak.")["id"]
    state.calls.decline(cid)
    r = state.calls.answer(cid)
    assert not r["ok"] and r["state"] == "ended" and r["end_reason"] == "declined"
    assert state.calls.decline(cid) == {"ok": True}  # declining twice changes nothing
    assert state.calls.view()["end_reason"] == "declined"


def test_answered_ring_in_a_live_call_opens_with_alices_sentence(setup, monkeypatch):
    state, prov, tts, events = setup
    monkeypatch.setattr(call, "time", RingClock())
    made = []
    state._calls = call.CallManager(state, tts_factory=lambda: tts,
                                    live_factory=lambda agent, out: made.append(FakeRealtime(agent, out)) or made[-1])
    cid = state.calls.ring("İlaç", "İlacını içme vakti.")["id"]
    r = state.calls.answer(cid)
    assert r["ok"] and r["live"] and r["lines"][0] == {"who": "alice", "text": "İlacını içme vakti."}
    assert _until(lambda: made and made[0].firsts)
    first = made[0].firsts[0]
    assert "You called the user's phone (İlaç)" in first and first.endswith("İlacını içme vakti.")
    assert not tts.said  # the live path speaks through Realtime, not the sentence TTS
    state.calls.hangup(cid)


# ------------------------------------------------------------------------------------------------- say


def test_new_sentence_while_alice_answers_interrupts_her(setup):
    state, prov, tts, events = setup
    cid = state.calls.start()["id"]
    wait_for(events, lambda e: e["type"] == "call_audio")  # the greeting
    chat = state.calls.call.chat
    started, release = threading.Event(), threading.Event()

    def script(model, messages, tools, **kw):
        if "uzun bir şey anlat" in str(messages[-1]["content"]):
            started.set()
            release.wait(5)  # the first answer is still being worked on when the user speaks again
            return "Eski cevabın ilk cümlesi. Eski cevabın ikinci cümlesi."
        return "Yeni cevap."

    prov.script = script
    stops = []
    orig_stop = chat.agent.stop

    def stop(*a, **k):
        stops.append(True)
        orig_stop(*a, **k)
        threading.Timer(0.3, release.set).start()  # the old reply arrives after the stop was seen

    chat.agent.stop = stop
    assert state.calls.say(cid, "uzun bir şey anlat") == {"ok": True, "turn": 1}
    assert started.wait(5) and chat.busy
    assert state.calls.say(cid, "dur, saat kaç") == {"ok": True, "turn": 2}
    assert stops  # the running answer was stopped
    done, seen = wait_for(events, lambda e: e["type"] == "call_turn_done")
    assert done["turn"] == 2 and not done["end"]  # turn 1 never reports done: it was interrupted
    spoken = [e["text"] for e in seen if e["type"] == "call_audio"]
    if "Yeni cevap." not in spoken:  # speech may come after the turn ends
        spoken.append(wait_for(events, lambda e: e["type"] == "call_audio")[0]["text"])
    assert spoken == ["Yeni cevap."]
    assert not any("Eski" in t for t in tts.said)
    users = [x["text"] for x in state.calls.view()["lines"] if x["who"] == "user"]
    assert users == ["uzun bir şey anlat", "dur, saat kaç"]
    state.calls.hangup(cid)


def test_sentences_of_an_older_turn_are_not_spoken(setup):
    state, prov, tts, events = setup
    cid = state.calls.start()["id"]
    wait_for(events, lambda e: e["type"] == "call_audio")
    c = state.calls.call
    c.turn = 3
    state.calls._say(c, "Eski tur.", 2)
    state.calls._say(c, "Bu tur. [kapat]", 3)
    ev, seen = wait_for(events, lambda e: e["type"] == "call_audio")
    assert ev["text"] == "Bu tur." and ev["turn"] == 3  # the end mark is never read aloud
    assert [e for e in seen if e["type"] == "call_audio"] == [ev]
    assert tts.said[-1] == "Bu tur." and "Eski tur." not in tts.said
    state.calls._say(c, "  [kapat] ")  # nothing left to say once the mark is removed
    state.calls.hangup(cid)
    state.calls._say(c, "Kapandıktan sonra.")  # an ended call takes no more speech
    assert c.seg == ev["n"]


def test_say_refuses_empty_text_and_calls_that_are_not_active(setup, monkeypatch):
    state, prov, tts, events = setup
    monkeypatch.setattr(call, "time", RingClock())
    cid = state.calls.ring("Selam", "Selam.")["id"]
    assert state.calls.say(cid, "alo") == {"ok": False, "error": "no call is open"}  # still ringing
    state.calls.answer(cid)
    assert state.calls.say(cid, "   ") == {"ok": False, "error": "empty"}
    assert state.call_action("say", {"id": "yok", "text": "alo"}) == {"ok": False, "error": "no such call"}
    state.calls.hangup(cid)


def test_model_error_in_a_turn_keeps_the_call_and_asks_again(setup):
    state, prov, tts, events = setup
    cid = state.calls.start()["id"]
    wait_for(events, lambda e: e["type"] == "call_audio")
    chat = state.calls.call.chat

    def broken(text):
        raise RuntimeError("[Errno 104] Connection reset by peer")

    chat.agent.run_turn = broken
    state.calls.say(cid, "hava nasıl")
    info, seen = wait_for(events, lambda e: e["type"] == "info")
    # what happened and what to do, not the exception text (#1047); that stays in voice.log
    assert info["text"] == "Call: ALICE could not answer: the connection was lost. Check the internet connection."
    log = (alice_home() / "voice.log").read_text(encoding="utf-8")
    assert "call: turn error: RuntimeError: [Errno 104] Connection reset by peer" in log
    done, more = wait_for(events, lambda e: e["type"] == "call_turn_done")
    assert done["turn"] == 1 and not done["end"]
    spoken = [e["text"] for e in seen + more if e["type"] == "call_audio"]
    if not spoken:
        spoken = [wait_for(events, lambda e: e["type"] == "call_audio")[0]["text"]]
    assert spoken == ["Something went wrong, could you say that again?"]
    assert state.calls.view()["state"] == "active" and not chat.queued
    state.calls.hangup(cid)


def test_turn_still_finishes_when_the_chat_cannot_be_saved(setup):
    state, prov, tts, events = setup
    cid = state.calls.start()["id"]
    chat = state.calls.call.chat

    def no_disk():
        raise OSError("disk dolu")

    chat.save = no_disk
    prov.script.append("Tamam.")
    state.calls.say(cid, "not al")
    done, _ = wait_for(events, lambda e: e["type"] == "call_turn_done")
    assert done["turn"] == 1
    assert state.calls.view()["lines"][-1] == {"who": "alice", "text": "Tamam."}
    state.calls.hangup(cid)  # ending saves again and still closes the call
    end, _ = wait_for(events, lambda e: e["type"] == "call_end")
    assert end["reason"] == "hangup"


def test_hanging_up_during_an_answer_stops_it(setup):
    state, prov, tts, events = setup
    cid = state.calls.start()["id"]
    chat = state.calls.call.chat
    started, release = threading.Event(), threading.Event()

    def script(model, messages, tools, **kw):
        started.set()
        release.wait(5)
        return "Geç kalan cevap."

    prov.script = script
    stops = []
    orig_stop = chat.agent.stop
    chat.agent.stop = lambda *a, **k: (stops.append(True), release.set(), orig_stop(*a, **k))
    state.calls.say(cid, "bir şey sor")
    assert started.wait(5)
    state.calls.hangup(cid)
    assert stops
    wait_for(events, lambda e: e["type"] == "call_end")
    time.sleep(0.2)
    assert "Geç kalan cevap." not in tts.said


def test_say_in_a_live_call_goes_to_the_realtime_session(setup):
    state, prov, tts, events = setup
    made = []
    state._calls = call.CallManager(state, tts_factory=lambda: tts,
                                    live_factory=lambda agent, out: made.append(FakeRealtime(agent, out)) or made[-1])
    cid = state.calls.start()["id"]
    c = state.calls.call
    rt, c.rt = c.rt, None
    assert state.calls.say(cid, "alo") == {"ok": False, "error": "ALICE isn't ready yet; try again in a second"}
    c.rt = rt
    rt.inject = lambda text: False  # the session is reconnecting
    assert not state.calls.say(cid, "alo")["ok"]
    rt.inject = lambda text: True
    assert state.calls.say(cid, "alo") == {"ok": True, "turn": 0}
    ev, _ = wait_for(events, lambda e: e["type"] == "call_text" and e["who"] == "user")
    assert ev["text"] == "alo" and c.lines[-1] == {"who": "user", "text": "alo"}
    state.calls.hangup(cid)


# ------------------------------------------------------------------------------------------- live call text


class QuietRealtime(FakeRealtime):
    """A live session that says nothing by itself: the test drives on_heard / on_said."""

    def converse(self, first, frames, stop):
        self.firsts.append(first)
        self._out = self.out_factory()
        stop.wait(10)


def _live(state, tts, cls=QuietRealtime):
    made = []
    state._calls = call.CallManager(state, tts_factory=lambda: tts,
                                    live_factory=lambda agent, out: made.append(cls(agent, out)) or made[-1])
    cid = state.calls.start()["id"]
    assert _until(lambda: made and made[0]._out is not None)
    return cid, state.calls.call, made[0]


def test_live_call_text_from_both_sides_is_shown_and_kept(setup):
    state, prov, tts, events = setup
    cid, c, rt = _live(state, tts)
    rt.on_heard("hava nasıl")
    rt.on_said("Güneşli, yirmi derece.")
    heard, _ = wait_for(events, lambda e: e["type"] == "call_text" and e["who"] == "user")
    said, _ = wait_for(events, lambda e: e["type"] == "call_text" and e["who"] == "alice")
    assert heard["text"] == "hava nasıl" and said["text"] == "Güneşli, yirmi derece."
    assert said["id"] == cid and not c.hang_after_turn
    assert c.lines[-2:] == [{"who": "user", "text": "hava nasıl"}, {"who": "alice", "text": "Güneşli, yirmi derece."}]
    time.sleep(0.8)
    assert c.state == "active"  # no farewell: the call stays open after ALICE speaks
    state.calls.hangup(cid)


def test_live_call_hangs_up_after_the_farewell_finishes_playing(setup):
    state, prov, tts, events = setup
    cid, c, rt = _live(state, tts)
    rt.on_heard("görüşürüz")
    assert c.hang_after_turn
    rt._out.put(b"\x00\x00" * 2400)  # 0.1 s of ALICE's goodbye still playing on the phone
    assert rt._out.playing
    rt.on_said("Görüşürüz.")
    assert c.state == "active"  # not cut off mid-sentence
    end, _ = wait_for(events, lambda e: e["type"] == "call_end", timeout=5)
    assert end["reason"] == "hangup" and not rt._out.playing
    assert c.lines[-1] == {"who": "alice", "text": "Görüşürüz."}


def test_phone_audio_after_the_call_ended_is_dropped(setup):
    state, prov, tts, events = setup
    cid, c, rt = _live(state, tts)
    out = rt._out
    out.put(b"")
    assert not out.playing
    state.calls.hangup(cid)
    wait_for(events, lambda e: e["type"] == "call_end")
    out.put(b"\x01\x00" * 480)
    out.close()
    time.sleep(0.1)
    leftovers = []
    while True:
        try:
            leftovers.append(events.get_nowait()["type"])
        except queue.Empty:
            break
    assert "call_pcm" not in leftovers and not out.playing


def test_drain_waits_until_playback_ends_or_is_stopped(setup):
    state, prov, tts, events = setup
    cid, c, rt = _live(state, tts)
    out = rt._out
    out.put(b"\x00\x00" * 24000)  # one second
    t0 = time.monotonic()
    out.drain(5.0, stopped=lambda: True)
    assert time.monotonic() - t0 < 0.5 and out.playing  # stopped: no waiting
    out.drain(0.1)
    assert out.playing  # timed out first
    out.clear()
    t0 = time.monotonic()
    out.drain(5.0)
    assert time.monotonic() - t0 < 0.5 and not out.playing
    state.calls.hangup(cid)


class FailingRealtime(FakeRealtime):
    errors: list[str] = []

    def converse(self, first, frames, stop):
        self.firsts.append(first)
        self._out = self.out_factory()
        if self.errors:
            raise RuntimeError(self.errors.pop(0))
        stop.wait(10)


def test_live_call_reconnects_after_a_dropped_connection(setup, monkeypatch):
    state, prov, tts, events = setup
    monkeypatch.setattr(FailingRealtime, "errors", ["realtime connection dropped: received 1006"])
    cid, c, rt = _live(state, tts, FailingRealtime)
    info, _ = wait_for(events, lambda e: e["type"] == "info")
    assert info["text"] == "Live call voice: the connection was lost. Check the internet connection. Reconnecting…"
    assert "call: live error: " in (alice_home() / "voice.log").read_text(encoding="utf-8")
    assert _until(lambda: len(rt.firsts) == 2)
    # The dropped session may not have said the greeting yet, so the reconnect sends the opening again.
    assert "greeting" in rt.firsts[0] and rt.firsts[1] == rt.firsts[0]
    assert c.live and c.state == "active"
    state.calls.hangup(cid)


def test_live_call_falls_back_to_a_normal_call_when_quota_runs_out(setup, monkeypatch):
    state, prov, tts, events = setup
    monkeypatch.setattr(FailingRealtime, "errors", ["Quota exceeded"])
    made = []
    state._calls = call.CallManager(state, tts_factory=lambda: tts,
                                    live_factory=lambda agent, out: made.append(FailingRealtime(agent, out)) or made[-1])
    cid = state.calls.start()["id"]
    done, seen = wait_for(events, lambda e: e["type"] == "call_turn_done")
    assert not done["end"]
    c = state.calls.call
    assert not c.live and c.rt is None and len(made[0].firsts) == 1  # no retry after a quota error
    assert {"type": "info", "level": "warn", "text": "Live call voice stopped: the usage limit or quota is reached; it resets on its own. "
            "The call goes on with the normal voice."} in seen
    system = c.chat.agent.messages[0]["content"]
    assert call.call_prompt(False) in system and call.call_prompt(True) not in system
    spoken = [e["text"] for e in seen if e["type"] == "call_audio"]
    if not spoken:
        spoken = [wait_for(events, lambda e: e["type"] == "call_audio")[0]["text"]]
    assert spoken == ["The live connection dropped, I switched to a normal call. Go ahead."]
    assert any(e["type"] == "call_state" and not e["live"] for e in seen)
    # From now on the user's sentences take the normal path.
    prov.script.append("Buradayım.")
    state.calls.say(cid, "duyuyor musun")
    done, _ = wait_for(events, lambda e: e["type"] == "call_turn_done" and e["turn"] == 1)
    assert prov.calls
    state.calls.hangup(cid)


def test_live_call_falls_back_after_three_failed_reconnects(setup, monkeypatch):
    state, prov, tts, events = setup
    monkeypatch.setattr(FailingRealtime, "errors", ["kopma 1", "kopma 2", "kopma 3"])
    monkeypatch.setattr(call, "time", NS(time=time.time, monotonic=time.monotonic, sleep=lambda s: None))
    made = []
    state._calls = call.CallManager(state, tts_factory=lambda: tts,
                                    live_factory=lambda agent, out: made.append(FailingRealtime(agent, out)) or made[-1])
    cid = state.calls.start()["id"]
    wait_for(events, lambda e: e["type"] == "call_turn_done")
    assert len(made[0].firsts) == 3 and not state.calls.call.live
    state.calls.hangup(cid)


def test_fallback_on_an_ended_call_does_nothing(setup):
    state, prov, tts, events = setup
    cid, c, rt = _live(state, tts)
    state.calls.hangup(cid)
    state.calls._fallback(c)
    assert c.live and c.rt is rt


# ------------------------------------------------------------------------------------------------- odds and ends


def test_mic_audio_is_refused_without_a_live_call_and_drops_old_frames_when_full(setup):
    state, prov, tts, events = setup
    cid = state.calls.start()["id"]  # make_config turns the live path off
    assert state.calls.mic(cid, b"\x01\x00" * 960) == {"ok": False, "live": False}
    state.calls.hangup(cid)
    c = call.Call(id="x", outbound=False, state="active", live=True, mic=queue.Queue(maxsize=2))
    state.calls.call = c
    assert state.calls.mic("x", bytes(range(256)) * 15 + b"\x07") == {"ok": True}  # 3840 + an odd byte
    assert c.mic.qsize() == 2 and c.mic_bytes == 3840
    frames = [c.mic.get_nowait(), c.mic.get_nowait()]
    data = bytes(range(256)) * 15
    # A frame that meets a full queue removes the oldest one, so the first frame is gone and the last one is kept.
    # Which middle frame survives is left to the mic-queue fix (#649).
    assert data[:call.PCM_FRAME] not in frames and frames[-1] == data[3 * call.PCM_FRAME:]


def test_audio_interrupt_and_view_without_the_call(setup):
    state, prov, tts, events = setup
    assert state.calls.view() == {} and state.calls.audio("yok", 1) is None
    cid = state.calls.start()["id"]
    assert state.calls.audio("başka", 1) is None
    assert state.calls.interrupt(cid) == {"ok": True}  # nothing to interrupt on the normal path
    assert state.call_action("interrupt", {"id": "başka"}) == {"ok": False, "error": "no such call"}
    state.calls.hangup(cid)
    assert state.calls.hangup(cid) == {"ok": True}


def test_speech_language_errors_fall_back_to_english(monkeypatch):
    def broken():
        raise RuntimeError("no config")

    monkeypatch.setattr(call, "speech_language", broken)
    assert call.greetings() == call.greetings("en")
    assert "Speak English" in call.call_prompt(True)
    assert call.goodbyes("fr") == call.goodbyes("en")


def test_live_path_follows_the_setting_and_the_realtime_session(setup, monkeypatch):
    state, prov, tts, events = setup
    from alice.voice import live_chatgpt

    mgr = state.calls
    assert mgr._live_ok() is False  # call_live = false in make_config
    state.cfg.data["voice"]["call_live"] = True
    monkeypatch.setattr(live_chatgpt, "RealtimeSession", lambda cfg, agent: NS(available=True))
    assert mgr._live_ok() is True

    def no_session(cfg, agent):
        raise RuntimeError("no key")

    monkeypatch.setattr(live_chatgpt, "RealtimeSession", no_session)
    assert mgr._live_ok() is False


def test_voice_role_is_used_for_the_call_chat_when_configured(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"], "voice": ["a:m"]})
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    state._calls = call.CallManager(state, tts_factory=FakeTTS)
    cid = state.calls.start()["id"]
    assert state.calls.call.chat.agent.role == "voice"
    state.calls.hangup(cid)
