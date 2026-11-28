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
