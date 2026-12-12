"""Focused tests for the small helpers around the TTS engines (alice/voice/tts.py).

The heavy engines (XTTS/Chatterbox models, edge-tts) need optional packages, so these tests
exercise the pure helpers and the HTTP paths with fake clients instead.
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import pytest

from alice.voice.audio import Audio
from alice.voice.tts import (
    Chatterbox,
    EmotionLibrary,
    GeminiTTS,
    QuotaError,
    TTSError,
    gemini_quota_error,
    leaked,
    too_long,
)


def test_gemini_quota_error_reads_retry_and_daily_details():
    body = json.dumps({"error": {"details": [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"},
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaId": "GeminiPerDay", "quotaValue": "50"},
        ]},
    ]}})
    err = gemini_quota_error(body)
    assert isinstance(err, QuotaError)
    assert err.daily is True and err.retry_after == 12.0
    assert "daily" in str(err) and "50" in str(err)


def test_gemini_quota_error_falls_back_to_message():
    err = gemini_quota_error(json.dumps({"error": {"message": "resource exhausted, retry in 7s"}}))
    assert err.daily is False and err.retry_after == 7.0
    assert "per-minute" in str(err)


def test_formats_for_skips_bad_formats_and_falls_back_to_plain(tmp_path):
    path = tmp_path / "formats.json"
    path.write_text(json.dumps({"m1": ["notes", "tag", "plain"]}), encoding="utf-8")
    tts = GeminiTTS("key", models=["m1"], client=SimpleNamespace(), formats_file=path)
    assert tts.formats_for("m1") == ["plain"]
    assert tts.formats_for("m2") == ["notes", "tag", "plain"]


def test_prompt_formats_are_distinct():
    assert GeminiTTS.prompt("merhaba", "calm", "plain") == "merhaba"
    assert GeminiTTS.prompt("merhaba", "calm", "tag").startswith("[calm, warm] ")
    notes = GeminiTTS.prompt("merhaba", "urgent", "notes")
    assert "#### TRANSCRIPT\nmerhaba" in notes and "urgent" in notes


def test_leaked_and_too_long_without_stt():
    assert leaked("Synthesize speech for the performance merhaba", "merhaba") is True
    assert leaked("merhaba", "merhaba") is False
    assert too_long(Audio.silence(20), "kisa") is True
    assert too_long(Audio.silence(1), "kisa") is False


def test_emotion_library_clip_and_source(tmp_path):
    lib = EmotionLibrary(tmp_path)
    assert lib.clip("calm") is None
    (tmp_path / "calm.wav").write_bytes(Audio.silence(0.1).to_wav())
    assert lib.clip("happy") == tmp_path / "calm.wav"  # falls back to calm
    assert lib.exists() is True
    (tmp_path / "meta.json").write_text(json.dumps({"source": "xtts"}), encoding="utf-8")
    assert lib.source == "xtts"


class FakeResponse:
    def __init__(self, status=200, payload=None, content=b"", headers=None):
        self.status_code = status
        self._payload = payload
        self.content = content
        self.headers = headers or {}
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers, timeout))
        return self.response

    def get(self, url, timeout=None):
        return self.response


def test_gemini_request_decodes_audio_and_samplerate(tmp_path):
    wav = Audio.silence(0.2).to_wav()
    # The API returns raw PCM with a rate= hint in the MIME type.
    pcm = wav[44:]
    resp = FakeResponse(200, {"candidates": [{"content": {"parts": [{"inlineData": {
        "data": base64.b64encode(pcm).decode(), "mimeType": "audio/pcm;rate=16000",
    }}]}}]})
    tts = GeminiTTS("key", models=["m1"], client=FakeClient(resp), formats_file=tmp_path / "f.json")
    kind, audio = tts._request("m1", "hello")
    assert kind == "ok" and audio.rate == 16000
    assert tts.client.calls[0][2]["x-goog-api-key"] == "key"


def test_gemini_request_maps_quota_and_missing(tmp_path):
    quota = GeminiTTS("k", models=["m1"], client=FakeClient(FakeResponse(429, {"error": {"message": "retry in 2s"}})),
                      formats_file=tmp_path / "f.json")
    kind, err = quota._request("m1", "x")
    assert kind == "quota" and isinstance(err, QuotaError)
    missing = GeminiTTS("k", models=["m1"], client=FakeClient(FakeResponse(404)), formats_file=tmp_path / "f.json")
    assert missing._request("m1", "x")[0] == "missing"


def test_chatterbox_synth_builds_body_and_reads_quality_headers(monkeypatch, tmp_path):
    wav = Audio.silence(0.1).to_wav()
    resp = FakeResponse(200, content=wav, headers={"X-Alice-Quality": "good", "X-Alice-Verified": "1"})
    client = FakeClient(resp)
    engine = Chatterbox(client=client, library=EmotionLibrary(tmp_path), trim=lambda a, t: a)
    monkeypatch.setattr(engine, "ensure_server", lambda: None)
    out = engine.synth("hello", "happy")
    assert isinstance(out, Audio)
    assert engine.last_quality == "good"
    body = client.calls[0][1]
    assert body["text"] == "hello" and body["language"] == "tr"
    assert "exaggeration" in body and "cfg_weight" in body
    assert body["ref"] == ""  # no library clip present


def test_chatterbox_synth_raises_on_error_status(monkeypatch, tmp_path):
    engine = Chatterbox(client=FakeClient(FakeResponse(500)), library=EmotionLibrary(tmp_path))
    monkeypatch.setattr(engine, "ensure_server", lambda: None)
    with pytest.raises(TTSError):
        engine.synth("hello")


# ---------------------------------------------------------------------------------------------------- ensure_server
# No real process starts: subprocess.Popen and the clock are faked.
import subprocess  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402

import httpx  # noqa: E402

from alice.config import alice_home  # noqa: E402
from alice.voice import tts  # noqa: E402
from tests.conftest import make_config  # noqa: E402


class FakeProc:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


@pytest.fixture
def popen(monkeypatch):
    """Records Popen calls; the process it returns is set with popen.proc."""
    calls, owner, real = [], threading.get_ident(), subprocess.Popen

    def fake(argv, **kw):
        # Only the test's own calls count: a thread left over from another test can start a process meanwhile.
        if threading.get_ident() != owner:
            return real(argv, **kw)
        calls.append((argv, kw))
        assert not kw["stdout"].closed  # the log is open while the child starts
        return fake.proc

    fake.calls, fake.proc = calls, FakeProc()
    monkeypatch.setattr(subprocess, "Popen", fake)
    return fake


@pytest.fixture
def clock(monkeypatch):
    """A fake clock for the 30 s start wait: each sleep moves it forward."""
    state = {"now": 0.0, "sleeps": 0}

    def sleep(s):
        state["now"] += s
        state["sleeps"] += 1

    monkeypatch.setattr(tts, "time", SimpleNamespace(monotonic=lambda: state["now"], sleep=sleep))
    return state


def _server(tmp_path, monkeypatch, health, **kw):
    """A Chatterbox whose python exists and whose health checks answer from the list (last one repeats)."""
    py = tmp_path / "venv-python"
    py.write_text("", encoding="utf-8")
    engine = Chatterbox(str(py), port=8899, library=EmotionLibrary(tmp_path), **kw)
    answers = list(health)
    monkeypatch.setattr(engine, "healthy", lambda: answers.pop(0) if len(answers) > 1 else answers[0])
    return engine


def test_healthy_reads_status_and_treats_errors_as_down():
    def handler(request):
        assert request.url.path == "/health"
        return httpx.Response(200 if request.url.port == 8771 else 503)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert Chatterbox(client=client).healthy() is True
    assert Chatterbox(client=client, port=8772).healthy() is False

    def down(request):
        raise httpx.ConnectError("refused")

    assert Chatterbox(client=httpx.Client(transport=httpx.MockTransport(down))).healthy() is False


def test_ensure_server_does_nothing_when_already_healthy(tmp_path, monkeypatch, popen):
    engine = _server(tmp_path, monkeypatch, [True])
    engine.ensure_server()
    assert popen.calls == [] and engine._proc is None


@pytest.mark.parametrize("python", ["", "missing-python"])
def test_ensure_server_without_local_voice_installed(tmp_path, monkeypatch, popen, python):
    engine = Chatterbox(str(tmp_path / python) if python else "", library=EmotionLibrary(tmp_path))
    monkeypatch.setattr(engine, "healthy", lambda: False)
    with pytest.raises(TTSError, match="not installed: alice voice install-local"):
        engine.ensure_server()
    assert popen.calls == []


def test_ensure_server_reports_a_process_that_exits_at_once(tmp_path, monkeypatch, popen, clock):
    popen.proc = FakeProc(code=1)
    engine = _server(tmp_path, monkeypatch, [False], allow_gpu=lambda: False)
    with pytest.raises(TTSError, match="could not start the local voice server") as e:
        engine.ensure_server()
    log = alice_home() / "voice" / "tts-server.log"
    assert str(log) in str(e.value) and log.is_file()
    argv, kw = popen.calls[0]
    assert argv[0] == engine.python and argv[1].endswith("tts_server.py")
    assert argv[2:] == ["--port", "8899", "--device", "cpu", "--preload"]  # no GPU allowed: cpu
    assert kw["stderr"] == subprocess.STDOUT and kw["stdout"].closed  # our copy of the log is closed
    if sys.platform != "win32":
        assert kw["creationflags"] == 0


def test_ensure_server_waits_until_the_server_answers(tmp_path, monkeypatch, popen, clock):
    engine = _server(tmp_path, monkeypatch, [False, False, False, True])
    engine.ensure_server()
    assert len(popen.calls) == 1 and popen.calls[0][0][4:6] == ["--device", "cuda"]
    assert clock["sleeps"] == 2 and engine._proc is popen.proc


def test_ensure_server_gives_up_when_the_server_never_answers(tmp_path, monkeypatch, popen, clock):
    engine = _server(tmp_path, monkeypatch, [False])
    with pytest.raises(TTSError, match="does not answer"):
        engine.ensure_server()
    assert clock["now"] >= 30 and clock["sleeps"] == 60


# ---------------------------------------------------------------------------------------------------- EdgeTTS
class FakeCommunicate:
    made: list = []
    chunks: list = [{"type": "WordBoundary"}, {"type": "audio", "data": b"ab"}, {"type": "audio", "data": b"cd"}]
    error: Exception | None = None

    def __init__(self, text, voice, rate, pitch):
        FakeCommunicate.made.append((text, voice, rate, pitch))

    async def stream(self):
        if FakeCommunicate.error:
            raise FakeCommunicate.error
        for c in FakeCommunicate.chunks:
            yield c


@pytest.fixture
def edge(monkeypatch):
    monkeypatch.setattr(FakeCommunicate, "made", [])
    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=FakeCommunicate))
    return FakeCommunicate


@pytest.mark.parametrize(("emotion", "rate", "pitch"), [("excited", "+10%", "+4Hz"), ("sad", "-10%", "-4Hz"),
                                                        ("calm", "+0%", "+0Hz")])
def test_edge_uses_prosody_for_the_emotion(edge, emotion, rate, pitch):
    engine = tts.EdgeTTS("en-US-AriaNeural")
    assert engine.name == "edge:en-US-AriaNeural"
    assert engine._mp3("Hello there", emotion) == b"abcd"  # only audio chunks
    assert edge.made == [("Hello there", "en-US-AriaNeural", rate, pitch)]


def test_edge_synth_decodes_mp3_at_24k(edge, monkeypatch):
    seen = []

    def decode(data, rate):
        seen.append((data, rate))
        return Audio.silence(0.05, 24000).pcm

    monkeypatch.setattr(tts, "decode_mp3", decode)
    out = tts.EdgeTTS().synth("Merhaba", "happy")
    assert isinstance(out, Audio) and out.rate == 24000 and seen == [(b"abcd", 24000)]


def test_edge_synth_rejects_empty_audio(edge, monkeypatch):
    monkeypatch.setattr(FakeCommunicate, "chunks", [{"type": "WordBoundary"}])
    with pytest.raises(TTSError, match="came back empty"):
        tts.EdgeTTS().synth("x")


def test_edge_wraps_service_errors(edge, monkeypatch):
    monkeypatch.setattr(FakeCommunicate, "error", ConnectionError("offline"))
    with pytest.raises(TTSError, match="could not get the edge voice: ConnectionError: offline"):
        tts.EdgeTTS().synth("x")


def test_edge_without_the_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "edge_tts", None)  # import raises ImportError
    with pytest.raises(TTSError, match="edge-tts is not installed: pip install edge-tts"):
        tts.EdgeTTS().synth("x")


# ---------------------------------------------------------------------------------------------------- make_local
def _cfg(**voice):
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["voice"].update(voice)
    return cfg


@pytest.mark.parametrize("name", ["", "none", "piper"])
def test_make_local_returns_nothing_for_other_values(name):
    assert tts.make_local(_cfg(tts_local=name)) is None


def test_make_local_xtts_follows_core_gpu_policy(monkeypatch):
    engine = tts.make_local(_cfg(tts_local="xtts", language="en"))
    assert isinstance(engine, tts.XTTS) and engine.language == "en" and engine._model is None
    assert engine.allow_gpu() is True  # core not running: no policy
    monkeypatch.setattr(tts, "core_policy", lambda: {"local_gpu": False})
    assert engine.allow_gpu() is False


@pytest.fixture
def trimmer(monkeypatch):
    import alice.voice.stt as stt_mod
    import alice.voice.trim as trim_mod

    made = []
    monkeypatch.setattr(stt_mod, "make_stt", lambda cfg: "fake-stt")

    def make_trimmer(stt=None):
        made.append(stt)
        return lambda audio, text: audio

    monkeypatch.setattr(trim_mod, "make_trimmer", make_trimmer)
    return made


def test_make_local_chatterbox_reads_voice_settings(trimmer):
    cfg = _cfg(tts_local="chatterbox", local_python="/venv/bin/python", local_port="9001", local_temperature="0.8",
               local_verify=False, local_whisper_model="base", language="en")
    engine = tts.make_local(cfg)
    assert isinstance(engine, Chatterbox) and engine._proc is None  # nothing started yet
    assert (engine.python, engine.port, engine.temperature, engine.verify, engine.whisper_model, engine.language) \
        == ("/venv/bin/python", 9001, 0.8, False, "base", "en")
    assert trimmer == ["fake-stt"]  # Whisper trimming on by default
    assert tts.make_local(cfg, name="") is None  # an explicit name wins over the config


def test_make_local_chatterbox_without_whisper_trim(trimmer):
    engine = tts.make_local(_cfg(local_trim_whisper=False), name="chatterbox")
    assert isinstance(engine, Chatterbox) and engine.port == 8771 and trimmer == [None]
