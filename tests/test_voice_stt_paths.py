"""Edge paths of ``alice.voice.stt``: broken cloud answers, a failed move of the wake model, flight mode
errors and the router's trim. faster-whisper and ctranslate2 are faked; no model loads."""

from __future__ import annotations

import sys
import threading
import types

import httpx
import pytest

from alice.voice import stt
from alice.voice.audio import Audio
from alice.voice.stt import ElevenScribe, GroqWhisper, LocalWhisper, STTError, STTRouter, WakeGate
from tests.test_stt_logic import fake_fw  # noqa: F401


def _join(name: str) -> None:
    for t in [t for t in threading.enumerate() if t.name == name]:
        t.join(5)


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _silence() -> Audio:
    return Audio.silence(0.1, 16000)


ENGINES = {
    "eleven": lambda h: ElevenScribe("fake-key", client=_client(h)),
    "groq": lambda h: GroqWhisper("fake-key", client=_client(h)),
}


# ------------------------------------------------------------------------------------------------- cloud engines
def test_eleven_sends_keyterms_and_reads_the_text():
    seen = {}

    def handler(request):
        seen["key"] = request.headers["xi-api-key"]
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "  merhaba  "})

    assert ENGINES["eleven"](handler).transcribe(_silence()) == "merhaba"
    assert seen["key"] == "fake-key" and b"keyterms" in seen["body"] and b"scribe_v2" in seen["body"]


def test_eleven_errors_become_stterror():
    with pytest.raises(STTError, match="elevenlabs 401: no credits"):
        ENGINES["eleven"](lambda r: httpx.Response(401, text="no credits")).transcribe(_silence())

    def boom(request):
        raise httpx.ConnectError("no network")

    with pytest.raises(STTError, match="elevenlabs connection error"):
        ENGINES["eleven"](boom).transcribe(_silence())


@pytest.mark.parametrize("engine", ["eleven", "groq"])
@pytest.mark.parametrize("answer, message", [
    (httpx.Response(200, text="<html>bad gateway</html>"), "is not JSON"),
    (httpx.Response(200, json=["merhaba"]), "unexpected answer"),
    (httpx.Response(200, json="merhaba"), "unexpected answer"),
])
def test_a_broken_answer_is_an_stterror(engine, answer, message):
    # It used to escape as JSONDecodeError or AttributeError, past every `except STTError`.
    with pytest.raises(STTError, match=message):
        ENGINES[engine](lambda r: answer).transcribe(_silence())


@pytest.mark.parametrize("method", ["words", "transcribe_file"])
def test_groq_other_calls_turn_a_broken_answer_into_stterror(method):
    args = (_silence(),) if method == "words" else (b"d", "a.webm")
    with pytest.raises(STTError, match="is not JSON"):
        getattr(ENGINES["groq"](lambda r: httpx.Response(200, text="oops")), method)(*args)


@pytest.mark.parametrize("engine", ["eleven", "groq"])
def test_a_null_text_is_empty_not_the_word_none(engine):
    assert ENGINES[engine](lambda r: httpx.Response(200, json={"text": None})).transcribe(_silence()) == ""


def test_groq_words_skips_broken_entries():
    body = {"words": ["loose", None, {"word": None, "start": None, "end": "x"}, {"word": "ok", "start": 1, "end": 2}]}
    words = ENGINES["groq"](lambda r: httpx.Response(200, json=body)).words(_silence())
    assert words == [("", 0.0, 0.0), ("ok", 1.0, 2.0)]  # used to raise AttributeError and TypeError
    assert ENGINES["groq"](lambda r: httpx.Response(200, json={"words": "ok"})).words(_silence()) == []


# ------------------------------------------------------------------------------------------------- local whisper
def test_local_whisper_runs_on_the_cpu_when_ctranslate2_fails(fake_fw, monkeypatch):  # noqa: F811
    def broken():
        raise RuntimeError("driver")

    monkeypatch.setattr(sys.modules["ctranslate2"], "get_cuda_device_count", broken)
    w = LocalWhisper()
    assert w.transcribe(_silence()) == "merhaba dünya"
    assert fake_fw.created == [("small", "cpu", "int8")]


def test_local_whisper_runs_on_the_cpu_without_ctranslate2(fake_fw, monkeypatch):  # noqa: F811
    monkeypatch.setitem(sys.modules, "ctranslate2", None)
    assert LocalWhisper().transcribe(_silence()) == "merhaba dünya"
    assert [d for _, d, _ in fake_fw.created] == ["cpu"]


# ------------------------------------------------------------------------------------------------- wake gate
def test_warm_up_logs_when_the_model_is_ready(fake_fw):  # noqa: F811
    logs = []
    WakeGate().warm_up(log=logs.append)
    _join("alice-wake-warm")
    assert len(logs) == 1 and logs[0].startswith("wake model ready: base (cpu)")


def test_warm_up_does_nothing_without_the_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    g = WakeGate()
    assert g.warm_up() is None and g._model is None


def test_a_failed_move_keeps_the_model_and_its_device(fake_fw):  # noqa: F811
    allowed = {"gpu": True}
    g = WakeGate(gpu_model="small", allow_gpu=lambda: allowed["gpu"])
    assert g.heard(_silence()) == "merhaba dünya" and g.device == "cuda"
    old = g._model
    fake_fw.fail_devices = {"cpu"}
    allowed["gpu"] = False
    g.sync(False)  # DCS started: move to the CPU, but the CPU model cannot load
    _join("alice-wake-move")
    assert g._model is old and not g._moving
    # The device used to switch to "cpu" before the load failed, so the gate thought it had moved and never retried.
    assert g.device == "cuda" and g.model_name == "small"
    fake_fw.fail_devices = set()
    g.sync(False)
    _join("alice-wake-move")
    assert g._model is not old and g.device == "cpu" and g.model_name == "base"


def test_sync_moves_back_to_the_gpu(fake_fw):  # noqa: F811
    allowed = {"gpu": False}
    g = WakeGate(gpu_model="small", allow_gpu=lambda: allowed["gpu"])
    g.heard(_silence())
    assert g.device == "cpu"
    g.sync(False)  # already there
    assert not getattr(g, "_moving", False)
    allowed["gpu"] = True
    g.sync(True)
    _join("alice-wake-move")
    assert g.device == "cuda" and [d for _, d, _ in fake_fw.created] == ["cpu", "cuda"]


def test_flying_is_false_when_the_gpu_check_fails(fake_fw):  # noqa: F811
    def broken():
        raise RuntimeError("config")

    assert WakeGate(gpu_model="small", allow_gpu=broken).flying() is False
    assert WakeGate(gpu_model="small", allow_gpu=lambda: False).flying() is True
    assert WakeGate(allow_gpu=lambda: False).flying() is False  # no graphics card model


# ------------------------------------------------------------------------------------------------- router
def test_router_trim_moves_the_gate_and_trims_the_engines():
    calls = []
    gate = types.SimpleNamespace(sync=lambda ok: calls.append(("gate", ok)))
    local = types.SimpleNamespace(name="local", trim=lambda ok: calls.append(("local", ok)))
    cloud = types.SimpleNamespace(name="cloud")  # no trim: skipped
    router = STTRouter([cloud, local])
    router.trim(True)
    assert calls == [("local", True)]
    router.wake_gate = gate
    router.trim(False)
    assert calls[1:] == [("gate", False), ("local", False)]


def test_router_names_a_broken_cloud_answer_cleanly():
    router = STTRouter([ENGINES["groq"](lambda r: httpx.Response(200, text="<html>"))])
    with pytest.raises(STTError) as e:
        router.transcribe(_silence())
    assert str(e.value).startswith("groq:whisper-large-v3-turbo: groq: the answer is not JSON")


def test_seconds_reads_numbers_and_defaults_to_zero():
    assert stt._seconds("1.5") == 1.5 and stt._seconds(None) == 0.0 and stt._seconds("x") == 0.0


def test_local_whisper_trim_waits_while_it_is_transcribing(fake_fw):  # noqa: F811
    w = LocalWhisper(allow_gpu=lambda: True)
    w.transcribe(_silence())
    assert "cuda" in w._models
    with w._lock:  # a transcription is running: trim leaves the model alone
        w.trim(False)
    assert "cuda" in w._models
    w.trim(False)  # flight mode, free: the graphics card model goes
    assert "cuda" not in w._models
