"""The voice assistant's worker threads end when it stops (#1048: about 100 of them piled up in one py3.13 xdist
worker, and the hang dump stopped at 100 threads before the stuck test's own stack)."""

from __future__ import annotations

import threading

from alice.voice import assistant as A
from alice.voice.assistant import VoiceAssistant
from alice.voice.audio import Audio


class FakeSpeaker:
    def say(self, text, emotion=None, **kw):
        return True

    def stop(self):
        pass

    def wait(self, timeout=None):
        return True


class FakeAgent:
    ui = None


WORKERS = ("alice-voice-turns", "alice-voice-utter")


def workers_of(va):
    return [t for t in va._threads if t.name in WORKERS]


def test_stop_ends_both_worker_threads():
    va = VoiceAssistant(FakeAgent(), FakeSpeaker(), stt=None)
    threads = workers_of(va)
    assert sorted(t.name for t in threads) == sorted(WORKERS) and all(t.is_alive() for t in threads)
    va.stop()
    for t in threads:
        t.join(timeout=5)
    assert not any(t.is_alive() for t in threads)


def test_sentences_still_queued_at_stop_are_dropped(monkeypatch):
    """A sentence handled after stop would run once the test's fakes are gone (in the app: after Ctrl+C)."""
    monkeypatch.setattr(A, "voice_log", lambda line: None)
    va = VoiceAssistant(FakeAgent(), FakeSpeaker(), stt=None)
    first_started, release, handled = threading.Event(), threading.Event(), []

    def handle(audio, direct, started, ptt):
        handled.append(audio)
        first_started.set()
        release.wait(5)

    monkeypatch.setattr(va, "handle_audio", handle)
    a1, a2 = Audio.silence(0.1), Audio.silence(0.1)
    va._utter_q.put((a1, True, None, True, 0.0))
    assert first_started.wait(5)
    va._utter_q.put((a2, True, None, True, 0.0))
    va.stop()
    release.set()
    for t in workers_of(va):
        t.join(timeout=5)
    assert handled == [a1]


def test_an_assistant_a_test_leaves_running_is_tracked_for_teardown(stop_voice_assistants):
    va = VoiceAssistant(FakeAgent(), FakeSpeaker(), stt=None)
    assert va in stop_voice_assistants  # the autouse fixture stops it and joins its threads after this test
