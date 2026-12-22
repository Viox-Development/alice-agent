"""One sentence, one listener, and "dur" is for all of them (#1640): "Hey Alice", the ALICE Live bar and a phone call."""

from __future__ import annotations

import base64
import os
import queue
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from alice.app import live as app_live
from alice.app import live_voice
from alice.app.call import CallManager
from alice.config import alice_home
from alice.voice import floor
from alice.voice.live_command import Decision
from tests.test_call import FakeRealtime, setup, wait_for  # noqa: F401 - setup is a fixture
from tests.test_live_direct_voice import app, voice, wait_idle  # noqa: F401 - app is a fixture
from tests.test_voice_assistant_paths import listening_va

STATIC = Path(live_voice.__file__).parent / "static"
LOUD = b"\x00\x20" * 480


def until(done, seconds=5.0):
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        time.sleep(0.02)
    assert done()


# ------------------------------------------------------------------ who listens
def test_the_bar_comes_before_a_call_and_both_before_hey_alice():
    assert not floor.taken() and floor.holder() == ""
    assert floor.take(floor.CALL) and floor.holder() == floor.CALL
    assert floor.take(floor.BAR) and floor.holder() == floor.BAR
    assert not floor.take(floor.CALL)
    floor.free(floor.CALL)  # not its own
    assert floor.holder() == floor.BAR
    floor.free(floor.BAR)
    assert not floor.taken() and floor.take(floor.CALL)


def test_a_listener_that_is_gone_loses_the_floor():
    floor.take(floor.BAR, 0.2)
    assert floor.taken()
    time.sleep(0.3)
    assert not floor.taken() and floor.take(floor.CALL)
    os.utime(alice_home() / "voice" / "floor", (time.time() + 9999,) * 2)  # the clock was changed: nobody goes deaf
    assert not floor.taken()


def test_a_stop_reaches_the_others_once_and_not_the_one_who_heard_it():
    bar, call, wake = (floor.Stops(w) for w in (floor.BAR, floor.CALL, floor.WAKE))
    assert not bar.new() and not wake.new()
    floor.stop_all(floor.BAR)
    assert wake.new() and call.new() and not bar.new()
    assert not wake.new() and not call.new()
    assert not floor.Stops(floor.WAKE).new()  # said before this one began


def test_the_app_and_the_core_are_two_processes():
    stops = floor.Stops(floor.WAKE)
    subprocess.run([sys.executable, "-c", "from alice.voice import floor; floor.take(floor.BAR, 30); floor.stop_all(floor.BAR)"],
                   check=True, timeout=60, cwd=Path(floor.__file__).parents[2])
    assert floor.holder() == floor.BAR and stops.new()
    assert "dur" not in (alice_home() / "voice" / "stopped").read_text(encoding="utf-8")


def test_without_the_folder_each_listens_for_itself(monkeypatch, tmp_path):
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setattr(floor, "_dir", lambda: tmp_path / "file" / "voice")
    assert floor.take(floor.BAR) and not floor.taken() and floor.holder() == ""
    floor.stop_all(floor.BAR)
    floor.free(floor.BAR)
    assert not floor.Stops(floor.WAKE).new()


# ------------------------------------------------------------------ "Hey Alice"
class Mic:
    def __init__(self, va, n, each=None):
        self.va, self.n, self.each = va, n, each

    def read(self):
        self.n -= 1
        if self.each:
            self.each(self.n)
        if self.n <= 0:
            self.va.stop_event.set()
        return LOUD


def test_hey_alice_hears_nothing_while_the_bar_listens(monkeypatch):
    va, _agent, _sp = listening_va(monkeypatch)
    va._listen(Mic(va, 6, lambda n: floor.take(floor.BAR) if n == 3 else None), None, None)
    assert [any(f) for f in va.frames_seen] == [True, True, False, False, False, False]
    assert {len(f) for f in va.frames_seen} == {len(LOUD)}


@pytest.mark.parametrize("speaking", [True, False])
def test_dur_said_to_the_bar_ends_alices_voice_and_is_not_passed_round(monkeypatch, speaking):
    va, agent, sp = listening_va(monkeypatch)
    sp.speaking = speaking
    if speaking:
        va._busy.set()  # ...and a request is being worked on
    bar = floor.Stops(floor.BAR)
    va._listen(Mic(va, 4, lambda n: floor.stop_all(floor.BAR) if n == 2 else None), None, None)
    assert (agent.stops > 0) == speaking and ("<stop>" in sp.said) == speaking
    assert va.muted == speaking  # with nothing to stop, "Hey Alice" goes on listening
    assert not bar.new()


def test_dur_said_to_the_bar_ends_a_live_conversation(monkeypatch):
    hushed = []
    va, _agent, _sp = listening_va(monkeypatch)
    va.live, va._live_q, va._live_q_at = NS(hush=lambda: hushed.append(1)), queue.Queue(), time.monotonic()
    va._listen(Mic(va, 3, lambda n: floor.stop_all(floor.CALL) if n == 1 else None), None, None)
    assert hushed == [1]


def test_alice_sus_ends_the_work_of_the_others_too():
    from tests.test_voice_assistant_paths import make

    va, _agent, _sp = make()
    bar = floor.Stops(floor.BAR)
    va._hush("alice sus")
    assert bar.new()


# ------------------------------------------------------------------ the bar
def test_the_bar_has_the_floor_while_it_records():
    state = NS(live_voice=NS(ear=None))
    app_live.listening(state, True)
    assert floor.holder() == floor.BAR
    app_live.listening(state, False)
    assert not floor.taken()
    app_live.listening(state, True)
    state.live_voice.ear = object()  # the open microphone: the page's own recording ended, its ear did not
    app_live.listening(state, False)
    assert floor.holder() == floor.BAR


def test_dur_to_an_idle_bar_stops_the_others_and_asks_no_model():
    v, _ear = voice(Decision("dur", None))
    said, stopped = [], []
    v._publish, v.state.stop = said.append, stopped.append
    wake = floor.Stops(floor.WAKE)
    assert v.end(v.start()["id"]) == {"ok": True, "live": True, "done": True}
    assert wake.new() and stopped and [e["type"] for e in said] == ["live_said"]
    assert not v.end(v.start()["id"]).get("text")


def test_dur_typed_to_an_idle_bar_asks_no_model_and_other_chats_are_left_alone(app):  # noqa: F811
    from alice import session as sess

    _http, st, provider = app
    wake, n = floor.Stops(floor.WAKE), len(provider.calls)
    st.live_chat()
    assert st.send("dur", sid=sess.LIVE_SID)[0]
    assert wake.new() and len(provider.calls) == n and not st.live_chat().busy


def test_a_stop_said_elsewhere_ends_the_bars_work():
    chat, stopped = NS(busy=True, sid="live", agent=NS(first=None)), []

    def stop(sid):
        stopped.append(sid)
        chat.busy = False

    floor.watch(floor.BAR, lambda: chat.busy, lambda: stop(chat.sid), every=0.02)
    time.sleep(0.1)
    floor.stop_all(floor.BAR)
    time.sleep(0.2)
    assert not stopped  # its own
    floor.stop_all(floor.WAKE)
    until(lambda: stopped == ["live"])


# ------------------------------------------------------------------ a call
@pytest.fixture
def live_call(setup):  # noqa: F811
    state, _prov, tts, events = setup
    made = []
    state._calls = CallManager(state, tts_factory=lambda: tts,
                               live_factory=lambda agent, out: made.append(FakeRealtime(agent, out)) or made[-1])
    cid = state.call_action("start", {})["id"]
    until(lambda: made and floor.holder() == floor.CALL)
    yield state, made[0], events, cid
    state.call_action("hangup", {"id": cid})


def test_a_call_leaves_the_words_to_the_bar(live_call):
    state, rt, _events, cid = live_call
    c = state.calls.call
    assert not c.heard_elsewhere
    floor.take(floor.BAR, 30)
    until(lambda: c.heard_elsewhere)
    n = len(rt.frames)
    state.call_action("mic", {"id": cid, "pcm": base64.b64encode(LOUD * 2).decode()})
    until(lambda: len(rt.frames) >= n + 2)
    assert not any(b"".join(rt.frames[n:n + 2]))
    assert not state.call_action("say", {"id": cid, "text": "saat kaç"})["ok"]  # the phone's own speech recognition
    assert state.call_action("say", {"id": cid, "text": "saat kaç", "typed": True})["ok"]
    floor.free(floor.BAR)
    until(lambda: not c.heard_elsewhere)
    state.call_action("hangup", {"id": cid})
    until(lambda: not floor.taken())


def test_a_stop_goes_from_the_call_to_the_others_and_back(live_call):
    state, _rt, events, _cid = live_call
    bar, stops = floor.Stops(floor.BAR), []
    state.calls.call.chat.agent.stop = lambda: stops.append(1)
    state.calls._tell_stop("saat kaç")
    assert not bar.new()
    state.calls._tell_stop("dur")
    assert bar.new()
    time.sleep(0.3)
    assert not stops  # its own
    floor.stop_all(floor.BAR)
    wait_for(events, lambda e: e["type"] == "call_pcm_clear")
    until(lambda: stops)


def test_a_stop_clears_the_sentences_waiting_on_the_phone(setup):  # noqa: F811
    state, _prov, _tts, events = setup
    cid = state.call_action("start", {})["id"]
    until(lambda: floor.holder() == floor.CALL)
    floor.stop_all(floor.BAR)
    wait_for(events, lambda e: e["type"] == "call_pcm_clear" and e["id"] == cid)
    state.call_action("hangup", {"id": cid})


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_takes_the_floor_from_the_first_moment(tmp_path):
    js = (STATIC / "live.js").read_text(encoding="utf-8")
    start = js[js.index("async function startRec"):]
    assert start.index("hold(true)") < start.index("getUserMedia")
    f = tmp_path / "h.js"
    f.write_text("const calls = [], api = (p, b) => calls.push(b);\n" + js[js.index("let holding = 0;"):js.index("async function startRec")]
                 + "hold(true); hold(false, true); hold(false); console.log(JSON.stringify(calls));", encoding="utf-8")
    out = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30, check=True).stdout
    assert out.strip() == '[{"on":true,"words":false},{"on":false,"words":true}]'
