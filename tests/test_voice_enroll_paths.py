"""Edge paths of ``alice.voice.enroll`` (the app's "Enroll my voice" wizard).

The microphone, VAD, embedder, pip and model download are fakes; the voice folder is a tmp_path, so nothing
records, installs or downloads for real.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import types

import pytest

from alice import i18n
from alice.voice import enroll
from alice.voice import speaker_id as sid
from alice.voice.enroll import EnrollSession


class FakeEmbedder:
    def embed(self, pcm, rate=16000):
        return [1.0, 0.0, 0.0] if b"\1\x40\1\x40" in pcm else [0.0, 1.0, 0.0]  # the user's frames anywhere


class Mic:
    """Frames in order (count, loud?); silence afterwards."""

    def __init__(self, script=()):
        self.frames = [b"\1\x40" * 480 if loud else b"\0\0" * 480 for n, loud in script for _ in range(n)]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        time.sleep(0.0005)
        return self.frames.pop(0) if self.frames else b"\0\0" * 480


class LoudVAD:
    def is_speech(self, frame, rate=16000):
        return frame[:1] == b"\1"


@pytest.fixture
def voice(tmp_path, monkeypatch):
    monkeypatch.setattr(sid, "voice_dir", lambda: tmp_path)
    monkeypatch.setattr(sid, "available", lambda: True)
    sid.model_path().parent.mkdir(parents=True, exist_ok=True)
    sid.model_path().write_bytes(b"x")
    return tmp_path


def _run(s: EnrollSession, result: dict) -> dict:
    assert result["ok"], result
    s._thread.join(10)
    assert not s.running()
    return s.view()


def _profile():
    return sid.save_profile([[1.0, 0.0, 0.0]] * 4)


# ---------------------------------------------------------------------------------------------------------------
# default factories


def test_default_mic_and_vad_come_from_audio_and_listen(monkeypatch):
    made = []
    monkeypatch.setitem(sys.modules, "alice.voice.audio",
                        types.SimpleNamespace(Microphone=lambda: made.append("mic") or "mic"))
    monkeypatch.setitem(sys.modules, "alice.voice.listen", types.SimpleNamespace(VAD=lambda: made.append("vad") or "vad"))
    assert enroll._make_mic() == "mic" and enroll._make_vad() == "vad"
    assert made == ["mic", "vad"]


def test_pip_install_runs_pip_quietly_in_the_current_python(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return types.SimpleNamespace(returncode=3)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    assert EnrollSession._pip_install() == 3
    cmd, kw = calls[0]
    assert cmd == [sys.executable, "-m", "pip", "install", "-q", "sherpa-onnx"]
    assert kw["creationflags"] == 0x08000000 and kw["timeout"] == 600 and kw["capture_output"]


# ---------------------------------------------------------------------------------------------------------------
# install


def test_install_reports_a_pip_failure(voice):
    s = EnrollSession(pip=lambda: 1)
    v = _run(s, s.install())
    assert v["state"] == "error" and "pip install sherpa-onnx" in v["message"]


def test_install_reports_a_package_that_does_not_load(voice, monkeypatch):
    monkeypatch.setattr(sid, "available", lambda: False)
    s = EnrollSession(pip=lambda: 0)
    v = _run(s, s.install())
    assert v["state"] == "error" and "restart the app" in v["message"]


def test_install_message_follows_the_interface_language(voice):
    i18n.set_language("tr")
    try:
        s = EnrollSession(pip=lambda: 0)
        assert _run(s, s.install())["message"] == "sherpa-onnx kuruldu"
    finally:
        i18n.set_language(None)


# ---------------------------------------------------------------------------------------------------------------
# start / prepare


def test_start_without_sherpa_onnx_says_so(voice, monkeypatch):
    monkeypatch.setattr(sid, "available", lambda: False)
    s = EnrollSession(mic=Mic, vad=LoudVAD, embedder=FakeEmbedder)
    v = _run(s, s.start())
    assert v["state"] == "error" and v["message"] == "sherpa-onnx is not installed"
    assert not sid.enrolling()


def test_cancel_during_the_model_download_stops_it(voice, monkeypatch):
    sid.model_path().unlink()
    started, release = threading.Event(), threading.Event()

    def download(emit=None, progress=lambda d, t: None):
        progress(0, 0)  # unknown size
        started.set()
        release.wait(5)
        progress(1, 10)  # the next chunk notices the cancel
        raise AssertionError("download should have stopped")

    monkeypatch.setattr(sid, "download_model", download)
    s = EnrollSession(mic=Mic, vad=LoudVAD, embedder=FakeEmbedder)
    s.start()
    assert started.wait(5)
    assert s.view()["state"] == "downloading" and s.view()["progress"] is None
    s.cancel()
    release.set()
    s._thread.join(10)
    v = s.view()
    assert v["state"] == "cancelled" and v["message"] == "cancelled"


def test_cancelled_message_is_translated(voice, monkeypatch):
    i18n.set_language("tr")
    try:
        sid.model_path().unlink()

        def download(emit=None, progress=lambda d, t: None):
            s.cancel()
            progress(1, 2)

        monkeypatch.setattr(sid, "download_model", download)
        s = EnrollSession(mic=Mic, vad=LoudVAD, embedder=FakeEmbedder)
        assert _run(s, s.start())["message"] == "iptal edildi"
    finally:
        i18n.set_language(None)


def test_an_error_without_text_shows_its_type(voice):
    class Broken:
        def __init__(self):
            raise KeyError

    s = EnrollSession(mic=Mic, vad=LoudVAD, embedder=Broken)
    v = _run(s, s.start())
    assert v["state"] == "error" and v["message"] == "KeyError"


# ---------------------------------------------------------------------------------------------------------------
# test only


def test_test_only_recognises_the_enrolled_voice(voice):
    _profile()
    mic = Mic([(5, False), (40, True), (40, False)])
    s = EnrollSession(mic=lambda: mic, vad=LoudVAD, embedder=FakeEmbedder, listen_seconds=5)
    v = _run(s, s.test())
    assert v["state"] == "done" and v["result"]["recognized"] is True
    assert v["message"] == "it recognised you" and v["profile"]["samples"] == 4


def test_test_only_says_when_it_did_not_recognise_you(voice):
    _profile()

    class OtherVoice(Mic):
        def read(self):
            frame = super().read()
            return b"\2\x40" * 480 if frame[:1] == b"\1" else frame

    mic = OtherVoice([(5, False), (40, True), (40, False)])

    class AnyVAD:
        def is_speech(self, frame, rate=16000):
            return frame[:1] == b"\2"

    s = EnrollSession(mic=lambda: mic, vad=AnyVAD, embedder=FakeEmbedder, listen_seconds=5)
    v = _run(s, s.test())
    assert v["result"]["recognized"] is False and "did not recognise you" in v["message"]


def test_test_only_with_a_silent_microphone_keeps_the_voice_print(voice):
    _profile()
    s = EnrollSession(mic=Mic, vad=LoudVAD, embedder=FakeEmbedder, listen_seconds=0.05)
    v = _run(s, s.test())
    assert v["state"] == "done" and "your voice was saved anyway" in v["message"]
    assert sid.load_profile() is not None


def test_test_only_fails_if_the_profile_disappears_before_it_runs(voice, monkeypatch):
    _profile()
    s = EnrollSession(mic=Mic, vad=LoudVAD, embedder=FakeEmbedder)
    real = sid.load_profile
    seen = []

    def load_once(path=None):  # test() sees the profile, the worker thread no longer does
        seen.append(1)
        return real(path) if len(seen) == 1 else None

    monkeypatch.setattr(sid, "load_profile", load_once)
    s.test()
    s._thread.join(10)
    monkeypatch.setattr(sid, "load_profile", real)
    v = s.view()
    assert v["state"] == "error" and v["message"] == "enroll your voice first"


# ---------------------------------------------------------------------------------------------------------------
# "Okudum" with nothing heard


def test_done_with_no_sound_asks_to_read_again(voice):
    s = EnrollSession(mic=Mic, vad=LoudVAD, embedder=FakeEmbedder, listen_seconds=1.0)

    class Pressing(Mic):
        def __init__(self):
            super().__init__()
            self.n = 0

        def read(self):
            self.n += 1
            if self.n == 10:
                s.done()
            return super().read()

    assert s._record(Pressing(), LoudVAD()) is None  # times out after the hint
    assert s.view()["message"] == "no sound came, read it again"


# ---------------------------------------------------------------------------------------------------------------
# remove


def test_remove_while_enrolling_is_refused(voice):
    gate = threading.Event()

    class Waiting(Mic):
        def read(self):
            gate.wait(5)
            return super().read()

    s = EnrollSession(mic=Waiting, vad=LoudVAD, embedder=FakeEmbedder, listen_seconds=0.05)
    s.start()
    try:
        got = s.remove()
        assert got == {"ok": False, "error": "enrollment is in progress"}
    finally:
        s.cancel()
        gate.set()
        s._thread.join(10)


def test_remove_without_a_profile_is_fine(voice):
    s = EnrollSession()
    got = s.remove()
    assert got == {"ok": True}
    assert "turned off" in s.view()["message"]


def test_remove_reports_a_voice_print_that_cannot_be_deleted(voice, monkeypatch):
    _profile()
    path = sid.profile_path()
    real = type(path).unlink

    def locked(self, *a, **kw):
        if self == path:
            raise PermissionError(13, "in use")
        return real(self, *a, **kw)

    monkeypatch.setattr(type(path), "unlink", locked)
    out = EnrollSession().remove()
    assert out["ok"] is False and out["error"].startswith("could not delete the voice print:")
    assert path.is_file()
