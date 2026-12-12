"""Edge paths of ``alice.voice.trim``: word matching corner cases, empty audio, and the Whisper-backed trimmer.

The word-timing engine is a fake; no network call is made.
"""

from __future__ import annotations

import array
import math

import pytest

from alice.voice import trim
from alice.voice.audio import Audio


def tone(seconds: float, rate: int = 16000) -> Audio:
    n = int(seconds * rate)
    return Audio(array.array("h", (int(8000 * math.sin(i / 8)) for i in range(n))).tobytes(), rate)


LATE = tone(1.0) + Audio.silence(2.0, 16000) + tone(1.0)  # by_length cuts this to ~1.1 s


def test_fold_drops_turkish_dots_and_accents():
    assert trim.fold("İstanbul'da IŞIK, çok güzel!") == ["istanbul", "da", "isik", "cok", "guzel"]


def test_by_words_needs_words_and_text():
    audio = tone(1.0)
    assert trim.by_words(audio, [], "Merhaba") is None
    assert trim.by_words(audio, [("Merhaba", 0.0, 0.5)], "...") is None


def test_by_words_skips_punctuation_only_words():
    audio = tone(3.0)
    words = [("—", 0.0, 0.1), ("Merhaba", 0.1, 0.5), ("...", 0.5, 0.6), ("dünya.", 0.6, 1.0), ("ek", 1.5, 2.0)]
    assert abs(trim.by_words(audio, words, "Merhaba dünya.").seconds - 1.15) < 0.01


def test_by_words_keeps_audio_that_ends_right_after_the_last_word():
    audio = tone(1.0)
    assert trim.by_words(audio, [("Merhaba", 0.0, 0.5), ("dünya", 0.5, 0.95)], "Merhaba dünya") is audio


def test_by_words_waits_until_most_of_the_sentence_was_spoken():
    audio = tone(4.0)
    # "az" at 0.2 s comes before most of the sentence; the real end is the second "az"
    words = [("az", 0.0, 0.2), ("yakıt", 0.3, 0.7), ("kaldı", 0.8, 1.2), ("çok", 1.3, 1.5), ("az", 1.6, 1.9)]
    assert abs(trim.by_words(audio, words, "Az yakıt kaldı, çok az.").seconds - 2.05) < 0.01


def test_segments_of_empty_audio():
    assert trim._segments(Audio(b"", 16000)) == []
    assert trim.by_length(Audio(b"", 16000), "Merhaba").pcm == b""


def test_by_length_keeps_the_first_segment_when_all_start_late():
    audio = Audio.silence(3.0, 16000) + tone(0.5) + Audio.silence(1.0, 16000) + tone(0.5)
    out = trim.by_length(audio, "Ok", chars_per_sec=11.0, slack=0.1)
    assert 3.4 < out.seconds < 3.7


class Engine:
    name = "groq"

    def __init__(self, words=None, error=None):
        self.calls = 0
        self._words, self._error = words, error

    def words(self, audio):
        self.calls += 1
        if self._error:
            raise self._error
        return self._words


class Router:
    def __init__(self, *engines, cooldown=300):
        self.engines = list(engines)
        self.down: dict[str, float] = {}
        self.cooldown = cooldown


def test_trimmer_uses_word_timings_when_they_match():
    audio = tone(3.0)
    eng = Engine([("Merhaba.", 0.0, 0.6), ("şey", 1.0, 1.5)])
    out = trim.make_trimmer(Router(eng))(audio, "Merhaba.")
    assert abs(out.seconds - 0.75) < 0.01 and eng.calls == 1


def test_trimmer_falls_back_to_length_when_no_word_matches():
    eng = Engine([("alakasız", 0.0, 0.5)])
    assert trim.make_trimmer(Router(eng))(LATE, "Merhaba.").seconds < 1.2


def test_trimmer_skips_engines_without_word_timings():
    plain = type("Local", (), {"name": "local"})()
    assert trim.make_trimmer(Router(plain))(LATE, "Merhaba.").seconds < 1.2
    assert trim.make_trimmer(type("NoEngines", (), {"engines": None})())(LATE, "Merhaba.").seconds < 1.2


def test_a_failing_word_engine_rests_instead_of_slowing_every_sentence(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(trim.time, "monotonic", lambda: clock[0])
    eng = Engine(error=TimeoutError("groq read timeout"))
    t = trim.make_trimmer(Router(eng, cooldown=60))
    for _ in range(3):
        assert t(LATE, "Merhaba.").seconds < 1.2
    assert eng.calls == 1  # used to be called (and wait) for every sentence
    clock[0] += 61
    eng._error, eng._words = None, [("Merhaba.", 0.0, 0.6)]
    assert abs(t(tone(3.0), "Merhaba.").seconds - 0.75) < 0.01 and eng.calls == 2


def test_trimmer_respects_the_routers_cooldown(monkeypatch):
    monkeypatch.setattr(trim.time, "monotonic", lambda: 1000.0)
    eng = Engine([("Merhaba.", 0.0, 0.6)])
    router = Router(eng)
    router.down["groq"] = 1200.0  # the router already saw Groq fail
    assert trim.make_trimmer(router)(LATE, "Merhaba.").seconds < 1.2
    assert eng.calls == 0


@pytest.mark.parametrize("cooldown", [None, 0])
def test_trimmer_rest_defaults_when_the_router_has_no_cooldown(monkeypatch, cooldown):
    clock = [0.0]
    monkeypatch.setattr(trim.time, "monotonic", lambda: clock[0])
    eng = Engine(error=RuntimeError("bad json"))
    router = Router(eng)
    router.cooldown = cooldown
    t = trim.make_trimmer(router)
    t(LATE, "Merhaba.")
    clock[0] = 299.0
    t(LATE, "Merhaba.")
    assert eng.calls == 1
    clock[0] = 301.0
    t(LATE, "Merhaba.")
    assert eng.calls == 2
