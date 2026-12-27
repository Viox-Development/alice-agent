"""#1175, round 2: voice models that sit in memory while ALICE is idle.

* The voiceprint model (TitaNet via sherpa-onnx, ~125 MB once used) stayed loaded for good after the first
  "Hey Alice"; it is now dropped after [resources] wake_idle_unload seconds without speech and loads again as
  soon as speech starts.
* Silero VAD imported faster_whisper (ctranslate2, tokenizers, av: ~49 MB) only to find its model file.
* A dropped model's memory is handed back to the OS (glibc keeps freed heap otherwise).
"""

from __future__ import annotations

import sys
import threading
import types

import pytest

from alice import resources
from alice.voice import listen, speaker_id
from alice.voice.speaker_id import SpeakerGate

PROFILE = {"vector": [1.0, 0.0, 0.0], "threshold": 0.5}


class FakeEmbedder:
    made = 0

    def __init__(self):
        FakeEmbedder.made += 1

    def embed(self, pcm: bytes, rate: int = 16000) -> list[float]:
        return [1.0, 0.0, 0.0]


@pytest.fixture
def factory(monkeypatch, tmp_path):
    """The model file and the package are 'there', so _ensure_embedder calls the factory."""
    model = tmp_path / "titanet.onnx"
    model.write_bytes(b"x")
    monkeypatch.setattr(speaker_id, "available", lambda: True)
    monkeypatch.setattr(speaker_id, "model_path", lambda: model)
    FakeEmbedder.made = 0
    return FakeEmbedder


def two_seconds() -> bytes:
    return b"\1\0" * 32000


# ------------------------------------------------------------------------------------------------ voiceprint
def test_voiceprint_model_is_dropped_after_the_idle_time(factory):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    assert gate.check(two_seconds()) is True
    assert gate.embedder is not None
    used = gate.last_used
    assert gate.unload_if_idle(now=used + 30) is False  # still in use
    assert gate.embedder is not None
    assert gate.unload_if_idle(now=used + 61) is True
    assert gate.embedder is None
    assert gate.unload_if_idle(now=used + 120) is False  # nothing left to drop


def test_voiceprint_model_loads_again_after_being_dropped(factory):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    gate.check(two_seconds())
    gate.unload_if_idle(now=gate.last_used + 61)
    assert gate.check(two_seconds()) is True
    assert gate.last_score == pytest.approx(1.0)
    assert FakeEmbedder.made == 2


def test_zero_keeps_the_voiceprint_model(factory):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=0)
    gate.check(two_seconds())
    assert gate.unload_if_idle(now=gate.last_used + 10_000) is False
    assert gate.embedder is not None


def test_a_given_embedder_is_never_dropped():
    # Without a factory nothing could load it again: it stays.
    gate = SpeakerGate(PROFILE, embedder=FakeEmbedder(), idle_unload=60)
    gate.check(two_seconds())
    assert gate.unload_if_idle(now=gate.last_used + 1000) is False
    assert gate.embedder is not None


def test_unload_hands_the_memory_back(factory, monkeypatch):
    released = []
    monkeypatch.setattr(resources, "release_memory", lambda: released.append(1))
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    gate.check(two_seconds())
    gate.unload_if_idle(now=gate.last_used + 61)
    assert released == [1]


def test_warm_up_loads_the_voiceprint_model_in_the_background(factory):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    assert gate.embedder is None  # nothing is loaded before it is needed
    t = gate.warm_up()
    assert isinstance(t, threading.Thread)
    t.join(5)
    assert gate.embedder is not None
    assert gate.warm_up() is None  # already loaded: nothing to do


def test_a_check_right_after_an_unload_is_not_counted_against_the_user(factory, monkeypatch):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    gate.check(two_seconds())
    # The core's thread drops the model between "is it loaded" and "use it".
    monkeypatch.setattr(gate, "_ensure_embedder", lambda: setattr(gate, "embedder", None) or True)
    assert gate.check(two_seconds()) is True
    assert gate.last_score == 1.0 and "unloaded" in gate.last_note


def test_no_unload_while_loading(factory):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    gate.check(two_seconds())
    gate._warming = True
    assert gate.unload_if_idle(now=gate.last_used + 61) is False
    gate._warming = False
    with gate._load_lock:  # a load or check holds the lock
        assert gate.unload_if_idle(now=gate.last_used + 61) is False
    assert gate.embedder is not None


def test_a_load_that_waited_for_another_one_does_not_load_twice(factory):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    gate.embedder = FakeEmbedder()  # the warm-up finished while this check waited for the lock
    assert gate._load_embedder() is True
    assert FakeEmbedder.made == 1


def test_warm_up_does_nothing_without_a_profile(factory):
    gate = SpeakerGate(None, make_embedder=factory, idle_unload=60)
    assert gate.warm_up() is None
    assert gate.embedder is None
    assert FakeEmbedder.made == 0


def test_warm_up_counts_as_use(factory):
    gate = SpeakerGate(PROFILE, make_embedder=factory, idle_unload=60)
    gate.check(two_seconds())
    gate.last_used -= 1000  # a long quiet spell
    gate.warm_up()
    assert gate.unload_if_idle() is False  # speech just started: keep it for the sentence that is coming


def test_load_takes_the_idle_setting(monkeypatch):
    from tests.conftest import make_config

    cfg = make_config({"brain": ["a:m"]})
    cfg.data["resources"] = {"wake_idle_unload": 120}
    assert SpeakerGate.load(cfg).idle_unload == 120
    cfg.data["resources"] = {}
    assert SpeakerGate.load(cfg).idle_unload == resources.IDLE_DEFAULTS["wake_idle_unload"]


def test_speech_start_warms_the_voiceprint():
    from alice.voice.assistant import VoiceAssistant
    from alice.voice.stt import STTRouter
    from tests.test_voice import FakeAgent, FakeSpeaker

    warmed = []
    gate = types.SimpleNamespace(active=False, warm_up=lambda: warmed.append(1))
    va = VoiceAssistant(FakeAgent(), FakeSpeaker(), stt=STTRouter([]), speaker_gate=gate)
    va._on_speech_start()
    assert warmed == [1]


# ------------------------------------------------------------------------------------------------ Silero VAD
def test_silero_finds_its_model_without_importing_faster_whisper(monkeypatch, tmp_path):
    pkg = tmp_path / "faster_whisper"
    (pkg / "assets").mkdir(parents=True)
    (pkg / "__init__.py").write_text("raise RuntimeError('faster_whisper must not be imported')\n")
    (pkg / "assets" / "silero_vad_v6.onnx").write_bytes(b"onnx")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)
    opened = []

    class Session:
        def __init__(self, path, providers=None, sess_options=None):
            opened.append(path)

    fake_ort = types.SimpleNamespace(SessionOptions=types.SimpleNamespace, InferenceSession=Session)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    listen.SileroVAD()
    assert opened == [str(pkg / "assets" / "silero_vad_v6.onnx")]
    assert "faster_whisper" not in sys.modules


def test_silero_without_faster_whisper_falls_back(monkeypatch):
    import importlib.util

    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "faster_whisper"
                        else real(name, *a))
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace())
    with pytest.raises(ImportError):
        listen.SileroVAD()
    assert isinstance(listen.make_vad(), listen.VAD)


def test_silero_uses_an_already_imported_faster_whisper(monkeypatch, tmp_path):
    fw = types.ModuleType("faster_whisper")
    fw.__file__ = str(tmp_path / "fw" / "__init__.py")
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    assert listen._package_file("faster_whisper") == fw.__file__


def test_silero_with_a_blocked_or_fileless_faster_whisper(monkeypatch):
    import importlib.util

    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    with pytest.raises(ImportError):
        listen._package_file("faster_whisper")
    monkeypatch.setitem(sys.modules, "faster_whisper", types.ModuleType("faster_whisper"))  # no __file__, no spec
    with pytest.raises(ImportError):
        listen._package_file("faster_whisper")

    def broken(name, *a):
        raise ValueError("no spec")

    monkeypatch.delitem(sys.modules, "faster_whisper")
    monkeypatch.setattr(importlib.util, "find_spec", broken)
    with pytest.raises(ImportError):
        listen._package_file("faster_whisper")


# ------------------------------------------------------------------------------------------------ release_memory
def test_release_memory_trims_the_heap_on_linux(monkeypatch):
    trimmed = []
    libc = types.SimpleNamespace(malloc_trim=lambda pad: trimmed.append(pad))
    monkeypatch.setattr(resources.sys, "platform", "linux")
    monkeypatch.setattr("ctypes.CDLL", lambda name: libc)
    resources.release_memory()
    assert trimmed == [0]


def test_release_memory_without_glibc(monkeypatch):
    def no_libc(name):
        raise OSError("not glibc")

    monkeypatch.setattr(resources.sys, "platform", "linux")
    monkeypatch.setattr("ctypes.CDLL", no_libc)
    resources.release_memory()  # musl etc.: nothing to trim, no error


def test_release_memory_elsewhere_only_collects(monkeypatch):
    def boom(name):
        raise AssertionError("no libc call outside Linux")

    monkeypatch.setattr(resources.sys, "platform", "win32")
    monkeypatch.setattr("ctypes.CDLL", boom)
    resources.release_memory()


def test_dropping_a_whisper_model_hands_the_memory_back(monkeypatch):
    from alice.voice import stt

    released = []
    monkeypatch.setattr(resources, "release_memory", lambda: released.append(1))
    stt._free_cuda()
    assert released == [1]


# ------------------------------------------------------------------------------------- without FFmpeg's libraries
def test_the_wake_model_does_not_bring_in_the_sound_file_libraries():
    """PyAV was 70 MB in memory for as long as ALICE ran, and only a recording from the app needs it (#1175)."""
    pytest.importorskip("faster_whisper")
    pytest.importorskip("av")
    import subprocess

    code = ("import sys\nfrom alice.voice.stt import whisper_model\nwhisper_model()\n"
            "assert 'av._core' not in sys.modules and 'av' not in sys.modules\n"
            "import io\nfrom faster_whisper.audio import decode_audio\nfrom alice.voice.audio import Audio\n"
            "assert len(decode_audio(io.BytesIO(Audio.silence(0.5, 16000).to_wav()))) == 8000\n"
            "assert 'av._core' in sys.modules\nimport av\nassert av.open\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]


def test_the_microphone_reaches_whisper_as_the_same_sound_as_a_file():
    pytest.importorskip("numpy")
    from alice.voice import stt
    from alice.voice.audio import Audio

    pcm = b"".join(int(v).to_bytes(2, "little", signed=True) for v in (0, 16384, -32768, 32767))
    got = stt._samples(Audio(pcm, 16000))
    assert str(got.dtype) == "float32" and list(got) == [0.0, 0.5, -1.0, 32767 / 32768]
    assert len(stt._samples(Audio.silence(1.0, 48000))) == 16000
