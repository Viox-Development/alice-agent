"""Edge paths in alice/voice/speaker.py. The synth and play loops are run in the test's own thread: the speaker's
threads are not started, and a queue that raises when it runs dry ends each loop. No sound is played."""
from __future__ import annotations

import queue
import threading
import time

import types

import pytest

from alice.voice import speaker as speaker_mod
from tests.conftest import patch_sleep


def _patch_thread(monkeypatch, thread_cls) -> None:
    """Replace only the Thread that speaker.py sees: patching threading.Thread itself breaks the test runner's own
    threads."""
    fake = types.SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    fake.Thread = thread_cls
    monkeypatch.setattr(speaker_mod, "threading", fake)
from alice.voice.audio import Audio


class _Dry(Exception):
    """The loop asked for the next item and there was none: the test is over."""


class _Queue(queue.Queue):
    def get(self, block=True, timeout=None):
        if not block:  # get_nowait() keeps its usual queue.Empty
            return super().get(block=False)
        try:
            return super().get(block=False)
        except queue.Empty:
            raise _Dry() from None


class _Player:
    def __init__(self, fail=None):
        self.played: list[Audio] = []
        self.stops = 0
        self.fail = fail

    def play(self, audio):
        if self.fail:
            raise self.fail
        self.played.append(audio)

    def stop(self):
        self.stops += 1


class _TTS:
    def __init__(self, fail=None, none=False):
        self.calls: list[tuple[str, str]] = []
        self.fail, self.none = fail, none

    def synth(self, text, emotion="calm"):
        self.calls.append((text, emotion))
        if self.fail:
            raise self.fail
        return None if self.none else Audio(b"\x10\x00" * 4, 16000)


@pytest.fixture
def make(monkeypatch):
    """A Speaker whose two threads never start and whose queues end the loops when empty."""
    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    _patch_thread(monkeypatch, NoThread)

    def build(tts=None, player=None, **kw):
        errors: list[str] = []
        sp = speaker_mod.Speaker(tts or _TTS(), player=player or _Player(), on_error=errors.append, **kw)
        sp._synth_q, sp._play_q = _Queue(), _Queue()
        sp.errors = errors
        return sp

    return build


def _run(loop):
    with pytest.raises(_Dry):
        loop()


# ------------------------------------------------------------------ volume
def test_scaled_keeps_full_volume_and_empty_audio_as_they_are():
    a = Audio(b"\x10\x00", 16000)
    assert speaker_mod.scaled(a, 1.0) is a
    empty = Audio(b"", 16000)
    assert speaker_mod.scaled(empty, 0.5) is empty


def test_scaled_drops_a_stray_byte_and_clamps_a_negative_volume():
    out = speaker_mod.scaled(Audio(b"\x10\x00\x20\x00\x01", 16000), 0.5)
    assert out.pcm == b"\x08\x00\x10\x00"
    assert speaker_mod.scaled(Audio(b"\x10\x00", 16000), -1).pcm == b"\x00\x00"


# ------------------------------------------------------------------ flight alerts
def test_an_urgent_alert_keeps_queued_speech_and_drops_only_minor_alerts(make):
    sp = make()
    sp.say("Hello there.")
    sp.say("Fuel at half.", severity="info", topic="flight")
    sp.say("Pull up!", severity="critical", topic="flight")
    items = [sp._synth_q.get_nowait() for _ in range(sp._synth_q.qsize())]
    assert [i[1] for i in items] == ["Hello there.", "Pull up!"]
    assert sp._pending == 2


def test_alerts_muted_refuses_a_flight_alert(make):
    sp = make()
    sp.alerts_muted = True
    assert sp.say("Enemy at two o'clock.", severity="warn", topic="flight") is False


def test_stop_alerts_cuts_only_an_alert_that_is_playing(make):
    player = _Player()
    sp = make(player=player)
    sp.stop_alerts()
    sp._playing, sp._now_alert = True, False
    sp.stop_alerts()
    assert player.stops == 0
    sp._now_alert = True
    sp.stop_alerts()
    assert player.stops == 1


def test_alerting_tells_an_alert_from_a_reply(make):
    sp = make()
    assert sp.alerting is False
    sp.say("Pull up!", severity="critical", topic="flight")
    assert sp.alerting is True
    sp.say("All good.")
    assert sp.alerting is False  # the last queued item is a reply
    sp._playing, sp._now_alert = True, True
    assert sp.alerting is True


# ------------------------------------------------------------------ prewarm
def test_prewarm_needs_an_engine_with_a_cache(make):
    assert make(tts=_TTS()).prewarm([("Hi.", "calm")], background=False) == 0


def test_prewarm_waits_while_alice_is_speaking(make, monkeypatch):
    class Cached(_TTS):
        def cached(self, text, emotion):
            return False

    sp = make(tts=Cached())
    sp._pending = 1
    naps: list = []

    def nap(s):
        naps.append(s)
        sp._pending = 0

    patch_sleep(monkeypatch, speaker_mod, nap)
    logs: list[str] = []
    assert sp.prewarm([("Hi.", "calm")], background=False, log=logs.append) == 1
    assert naps == [1] and logs == ["1 ready-made sentences cached"]


def test_prewarm_runs_in_the_background_by_default(monkeypatch):
    started: list = []

    class Caught:
        def __init__(self, target=None, daemon=False, name=""):
            self.target, self.name = target, name

        def start(self):
            started.append(self.name)
            if self.name == "alice-tts-prewarm":
                self.target()

    class Cached(_TTS):
        def cached(self, text, emotion):
            return text == "Old."

    _patch_thread(monkeypatch, Caught)
    tts = Cached()
    sp = speaker_mod.Speaker(tts, player=_Player())
    assert sp.prewarm([("Old.", "calm"), ("New.", "happy")]) == 0
    assert "alice-tts-prewarm" in started and tts.calls == [("New.", "happy")]


# ------------------------------------------------------------------ merging queued sentences
def test_merge_stops_at_a_sentence_that_does_not_fit_and_keeps_the_order(make):
    sp = make()
    sp.MERGE_CHARS = 20
    for item in [(0, "two", "calm", None, ""), (0, "x" * 30, "calm", None, ""), (0, "four", "calm", None, "")]:
        sp._synth_q.put(item)
    text, n = sp._merge_queued(0, "one", "calm")
    assert (text, n) == ("one two", 2)
    assert [sp._synth_q.get_nowait()[1] for _ in range(2)] == ["x" * 30, "four"]


def test_merge_does_not_take_another_tone_or_a_flight_alert(make):
    sp = make()
    sp._synth_q.put((0, "Pull up!", "urgent", 5.0, "critical"))
    sp._synth_q.put((0, "later", "calm", None, ""))
    assert sp._merge_queued(0, "one", "calm") == ("one", 1)
    assert sp._synth_q.get_nowait()[1] == "Pull up!"


# ------------------------------------------------------------------ the synth loop
def test_synth_loop_skips_old_and_stale_items(make):
    tts = _TTS()
    sp = make(tts=tts)
    sp._gen = 1
    sp._pending = 2
    sp._synth_q.put((0, "from before the stop", "calm", None, ""))
    sp._synth_q.put((1, "Enemy left.", "calm", time.monotonic() - 1, "info"))
    sp.alerts_muted = True
    sp._synth_q.put((1, "Fuel low.", "calm", time.monotonic() + 60, "info"))
    _run(sp._synth_loop)
    assert tts.calls == [] and sp._pending == 0


def test_synth_loop_reports_an_engine_error_and_finishes_the_sentence(make):
    sp = make(tts=_TTS(fail=RuntimeError("quota")))
    sp.say("Hello.")
    _run(sp._synth_loop)
    assert sp.errors == ["could not make the audio: quota"]
    assert sp._pending == 0 and sp._play_q.empty() and sp._making is None


def test_synth_loop_finishes_a_sentence_the_engine_had_no_audio_for(make):
    sp = make(tts=_TTS(none=True))
    sp.say("Hello.")
    _run(sp._synth_loop)
    assert sp._pending == 0 and sp._play_q.empty()


def test_synth_loop_drops_audio_made_for_a_stopped_turn(make):
    sp = make()

    class StopDuring(_TTS):
        def synth(self, text, emotion="calm"):
            sp._gen += 1  # the user interrupted while this was being made
            return super().synth(text, emotion)

    sp.tts = StopDuring()
    sp.say("Hello.")
    _run(sp._synth_loop)
    assert sp._play_q.empty()


# ------------------------------------------------------------------ the play loop
def test_play_loop_skips_old_stale_and_muted_audio(make):
    player = _Player()
    sp = make(player=player)
    sp._gen, sp._pending = 1, 2
    a = Audio(b"\x10\x00", 16000)
    sp._play_q.put((0, "old", a, None, 1, ""))
    sp._play_q.put((1, "late", a, time.monotonic() - 10, 1, "info"))
    sp.alerts_muted = True
    sp._play_q.put((1, "muted", a, time.monotonic() + 60, 1, "warn"))
    _run(sp._play_loop)
    assert player.played == [] and sp._pending == 0


def test_play_loop_survives_a_broken_first_sound_timer_and_player(make):
    sp = make(player=_Player(fail=OSError("no output device")))
    sp._pending = 1

    def broken(secs):
        raise ValueError("bad clock")

    sp.expect(time.monotonic(), broken)
    sp._play_q.put((0, "Hello.", Audio(b"\x10\x00", 16000), None, 1, ""))
    _run(sp._play_loop)
    assert sp.errors == ["could not play the audio: no output device"]
    assert sp._pending == 0 and not sp._playing and sp._expect is None


def test_play_loop_plays_an_alert_at_the_alert_volume(make):
    player = _Player()
    sp = make(player=player)
    sp._pending = 1
    sp._play_q.put((0, "Pull up!", Audio(b"\x10\x00", 16000), time.monotonic() + 30, 1, "critical"))
    _run(sp._play_loop)
    assert player.played[0].pcm == b"\x08\x00"  # alert_volume 0.5


def test_wait_returns_when_everything_was_said(make):
    sp = make()
    assert sp.wait(0.01) is True
    sp._pending = 1
    threading.Timer(0.05, lambda: sp._done_one(0)).start()
    assert sp.wait(2) is True
