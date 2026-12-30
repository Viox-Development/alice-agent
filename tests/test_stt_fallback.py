"""#1550: when Groq's daily limit is reached, speech recognition goes to ElevenLabs Scribe before the local model,
keeps Groq off until its limit resets, and has the local model loaded before it is needed."""

from __future__ import annotations

import sys
import threading
import types

import httpx
import pytest

from alice.config import Config, default_config_dict
from alice.voice import stt
from alice.voice.audio import Audio
from alice.voice.stt import ElevenScribe, GroqWhisper, LocalWhisper, STTError, STTRouter, limit_wait, make_stt

GROQ_DAILY = ('{"error":{"message":"Rate limit reached for model `whisper-large-v3-turbo` in organization `org_x` '
              'service tier `on_demand` on requests per day (RPD): Limit 100, Used 100, Requested 1. Please try again '
              'in 14m2.5s.","type":"requests","code":"rate_limit_exceeded"}}')


def resp(status: int, text: str = "", headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, text=text, headers=headers or {})


# ------------------------------------------------------------------ how long a 429 asks to wait
def test_limit_wait_reads_header_body_or_daily_reset(monkeypatch):
    assert limit_wait(resp(429, GROQ_DAILY, {"retry-after": "842"})) == 842
    assert limit_wait(resp(429, GROQ_DAILY)) == pytest.approx(14 * 60 + 2.5)
    assert limit_wait(resp(429, "slow down. Please try again in 1h2m3s")) == 3723
    monkeypatch.setattr("alice.providers.router.seconds_until_reset", lambda provider, *a, **k: 5000.0)
    assert limit_wait(resp(429, '{"error":"daily quota exceeded"}')) == 5000.0
    assert limit_wait(resp(429, "too many requests")) is None
    assert limit_wait(resp(429, "", {"retry-after": "9999999"})) == stt.RETRY_MAX


def test_groq_429_raises_with_retry_after():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: resp(429, GROQ_DAILY)))
    g = GroqWhisper("sk-test-0000", client=client)
    with pytest.raises(STTError) as e:
        g.transcribe_file(b"webm", "speech.webm")
    assert e.value.retry_after == pytest.approx(842.5)
    other = httpx.Client(transport=httpx.MockTransport(lambda r: resp(500, "boom")))
    with pytest.raises(STTError) as e:
        GroqWhisper("sk-test-0000", client=other).transcribe_file(b"webm", "speech.webm")
    assert e.value.retry_after is None


# ------------------------------------------------------------------ the router
class Eng:
    def __init__(self, name, text="", error=None, metered=False):
        self.name, self.text, self.error, self.metered = name, text, error, metered
        self.calls = 0
        self.warmed = 0

    def transcribe(self, audio):
        return self.transcribe_file(b"", "speech.wav")

    def transcribe_file(self, data, filename):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.text

    def warm_up(self):
        self.warmed += 1


def test_router_keeps_a_limited_engine_off_until_its_reset(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(stt.time, "monotonic", lambda: now[0])
    groq = Eng("groq:w", error=STTError("groq 429", retry_after=3600))
    scribe = Eng("eleven:scribe_v2", "merhaba", metered=True)
    local = Eng("local-whisper", "yerel")
    r = STTRouter([groq, scribe, local])
    assert r.transcribe_file(b"x", "a.webm") == "merhaba" and r.last == "eleven:scribe_v2"
    assert local.warmed == 1  # loaded in the background for what comes after
    now[0] += 1000  # past the default five minutes, still inside the hour the 429 asked for
    assert r.transcribe_file(b"x", "a.webm") == "merhaba"
    assert groq.calls == 1
    now[0] += 2700
    groq.error, groq.text = None, "groq yine"
    assert r.transcribe_file(b"x", "a.webm") == "groq yine"


def test_router_plain_error_keeps_default_cooldown(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(stt.time, "monotonic", lambda: now[0])
    groq = Eng("groq:w", error=STTError("groq 500"))
    r = STTRouter([groq, Eng("local-whisper", "yerel")])
    r.transcribe_file(b"x", "a.webm")
    assert r.down["groq:w"] == r.cooldown


def test_voice_audio_skips_metered_engine_without_a_wake_gate():
    groq = Eng("groq:w", error=STTError("limit", retry_after=60))
    scribe = Eng("eleven:scribe_v2", "scribe", metered=True)
    local = Eng("local-whisper", "yerel")
    r = STTRouter([groq, scribe, local])
    # No local wake gate: every sentence in the room would reach Scribe, so it is left out
    assert r.transcribe(Audio.silence(0.2, 16000)) == "yerel" and scribe.calls == 0
    r.down.clear()
    r.wake_gate = types.SimpleNamespace(available=lambda: True)
    assert r.transcribe(Audio.silence(0.2, 16000)) == "scribe" and scribe.calls == 1


def test_router_warm_up_reaches_local_engines():
    cloud = types.SimpleNamespace(name="groq:w")  # cloud engines have no warm_up
    local = Eng("local-whisper", "y")
    STTRouter([cloud, local]).warm_up()
    assert local.warmed == 1


# ------------------------------------------------------------------ Scribe as an engine
def test_scribe_transcribes_browser_recordings():
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return resp(200, '{"text": "merhaba"}')

    s = ElevenScribe("sk-test-0000", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert s.transcribe_file(b"OggS-data", "speech.webm") == "merhaba"
    body = seen[-1].read()
    assert b"speech.webm" in body and b"OggS-data" in body and seen[-1].headers["xi-api-key"] == "sk-test-0000"
    assert s.metered is True


# ------------------------------------------------------------------ the chain make_stt builds
def cfg_with(voice: dict) -> Config:
    data = default_config_dict()
    data["voice"].update(voice)
    return Config(data)


def names(router):
    return [e.name for e in router.engines]


def test_make_stt_puts_scribe_between_groq_and_local(monkeypatch):
    monkeypatch.setattr("alice.voice.tts.core_policy", lambda: {})
    monkeypatch.setenv("GROQ_API_KEY", "sk-test-0000")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-test-0000")
    assert default_config_dict()["voice"]["stt_eleven_fallback"] is True
    r = make_stt(cfg_with({}))
    assert names(r) == ["groq:whisper-large-v3-turbo", "eleven:scribe_v2", "local-whisper"]
    assert r.engines[1] is r.second_ear
    assert names(make_stt(cfg_with({"stt_eleven_fallback": False}))) == ["groq:whisper-large-v3-turbo",
                                                                          "local-whisper"]


def test_make_stt_never_puts_scribe_first(monkeypatch):
    monkeypatch.setattr("alice.voice.tts.core_policy", lambda: {})
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-test-0000")
    assert names(make_stt(cfg_with({}))) == ["local-whisper"]
    monkeypatch.setenv("GROQ_API_KEY", "sk-test-0000")
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    assert names(make_stt(cfg_with({}))) == ["groq:whisper-large-v3-turbo", "local-whisper"]


# ------------------------------------------------------------------ local model warm-up
def test_local_whisper_warm_up_loads_once_in_background(monkeypatch):
    loads: list[str] = []
    done = threading.Event()

    class Model:
        def __init__(self, name, device="cpu", **kw):
            loads.append(device)
            done.set()

    mod = types.ModuleType("faster_whisper")
    mod.WhisperModel = Model
    monkeypatch.setitem(sys.modules, "faster_whisper", mod)
    ct2 = types.ModuleType("ctranslate2")
    ct2.get_cuda_device_count = lambda: 0
    monkeypatch.setitem(sys.modules, "ctranslate2", ct2)
    lw = LocalWhisper()
    lw.warm_up()
    assert done.wait(5)
    for _ in range(100):
        if not lw._warming:
            break
        threading.Event().wait(0.01)
    lw.warm_up()  # loaded: nothing more
    assert loads == ["cpu"] and lw.last_used > 0


def test_local_whisper_warm_up_survives_missing_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    lw = LocalWhisper()
    lw.warm_up()
    for _ in range(200):
        if not lw._warming:
            break
        threading.Event().wait(0.01)
    assert lw._warming is False and not lw._models


def test_a_wait_in_milliseconds_is_not_read_as_minutes():
    assert limit_wait(resp(429, "Please try again in 577ms.")) == pytest.approx(0.577)
    assert limit_wait(resp(429, "Please try again in 2m59.5s.")) == pytest.approx(179.5)


def test_the_only_engine_is_asked_again_after_one_failure():
    only = Eng("groq", text="merhaba", error=STTError("connection error"))
    router = STTRouter([only])
    with pytest.raises(STTError):
        router.transcribe_file(b"x", "speech.wav")
    only.error = None
    assert router.transcribe_file(b"x", "speech.wav") == "merhaba"


def test_engines_that_all_failed_are_asked_again_but_not_one_that_asked_to_wait():
    limited = Eng("groq", error=STTError("429", retry_after=900))
    broken = Eng("other", text="merhaba", error=STTError("connection error"))
    router = STTRouter([limited, broken])
    with pytest.raises(STTError):
        router.transcribe_file(b"x", "speech.wav")
    broken.error = None
    assert router.transcribe_file(b"x", "speech.wav") == "merhaba"
    assert limited.calls == 1


def test_an_engine_that_asked_to_wait_is_left_alone():
    only = Eng("groq", error=STTError("429", retry_after=900))
    router = STTRouter([only])
    for _ in range(2):
        with pytest.raises(STTError):
            router.transcribe_file(b"x", "speech.wav")
    assert only.calls == 1
