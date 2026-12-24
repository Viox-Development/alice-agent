"""Edge paths in alice/voice/listen.py: the optional engines (webrtcvad, Silero, openWakeWord, pynput) are faked
through sys.modules, so nothing here needs them installed or touches a microphone or the keyboard."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import numpy as np
import pytest

from alice.voice import listen
from alice.voice.audio import Audio


def _frame(level: int = 0, n: int = 480) -> bytes:
    return np.full(n, level, dtype="<i2").tobytes()


# ------------------------------------------------------------------ VAD with webrtcvad
class _WebRtc:
    def __init__(self, answer):
        self.answer = answer
        self.levels: list[int] = []

    def Vad(self, aggressiveness):  # noqa: N802 - webrtcvad's own name
        self.levels.append(aggressiveness)
        return self

    def is_speech(self, frame, rate):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_vad_uses_webrtcvad_when_it_is_installed(monkeypatch):
    fake = _WebRtc(True)
    monkeypatch.setitem(sys.modules, "webrtcvad", fake)
    v = listen.VAD(3)
    assert fake.levels == [3]
    fake.answer = False
    assert v.is_speech(_frame(0)) is False  # a quiet frame sets the noise floor
    fake.answer = True
    assert v.is_speech(_frame(8000)) is True
    fake.answer = False
    assert v.is_speech(_frame(8000)) is False


def test_vad_falls_back_to_loudness_when_webrtcvad_rejects_the_frame(monkeypatch):
    # webrtcvad raises on a frame of the wrong length; the frame still counts by its level.
    monkeypatch.setitem(sys.modules, "webrtcvad", _WebRtc(ValueError("bad frame length")))
    v = listen.VAD()
    assert v.is_speech(_frame(0, 100)) is False
    assert v.is_speech(_frame(9000, 100)) is True


# ------------------------------------------------------------------ Silero
class _Session:
    def __init__(self, path, providers=None, sess_options=None):
        self.path, self.providers, self.opts = path, providers, sess_options

    def run(self, outputs, feeds):
        return np.array([[0.9]], dtype="float32"), feeds["h"], feeds["c"]


def _fake_onnx(monkeypatch):
    opts = types.SimpleNamespace
    fake = types.SimpleNamespace(SessionOptions=lambda: opts(), InferenceSession=_Session)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake)
    return fake


def test_silero_finds_its_model_inside_faster_whisper(monkeypatch, tmp_path):
    _fake_onnx(monkeypatch)
    fw = types.ModuleType("faster_whisper")
    fw.__file__ = str(tmp_path / "faster_whisper" / "__init__.py")
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    v = listen.SileroVAD()
    assert Path(v._s.path) == tmp_path / "faster_whisper" / "assets" / "silero_vad_v6.onnx"
    assert v._s.providers == ["CPUExecutionProvider"]
    assert v._s.opts.inter_op_num_threads == v._s.opts.intra_op_num_threads == 1
    assert v._s.opts.log_severity_level == 4
    assert v.is_speech(_frame(100, listen.SileroVAD.CHUNK)) is True


def test_silero_takes_a_model_path_without_faster_whisper(monkeypatch):
    _fake_onnx(monkeypatch)
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # importing it would fail
    v = listen.SileroVAD(threshold=0.3, path="own.onnx")
    assert v._s.path == "own.onnx" and v.threshold == 0.3


def test_make_vad_uses_silero_when_it_can_load(monkeypatch):
    _fake_onnx(monkeypatch)
    fw = types.ModuleType("faster_whisper")
    fw.__file__ = "/x/faster_whisper/__init__.py"
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    assert isinstance(listen.make_vad(), listen.SileroVAD)


# ------------------------------------------------------------------ SpeechGate verification
class _Always:
    boost = 1.0

    def __init__(self, speech=True):
        self.speech = speech

    def is_speech(self, frame, rate=16000):
        return self.speech


def test_speech_gate_lets_speech_through_when_the_voice_check_crashes():
    gate = listen.SpeechGate(_Always(), preroll=2, hangover=3, start_frames=1)

    def broken(audio):
        raise RuntimeError("voice print model missing")

    gate.verify = broken
    f = _frame(1)
    assert gate.feed(f) == []  # held for verification
    out: list[bytes] = []
    for _ in range(listen.SpeechGate.VERIFY_FRAMES - 1):
        out = gate.feed(f)
    assert len(out) == listen.SpeechGate.VERIFY_FRAMES and all(x == f for x in out)
    assert gate.open_left == 3


# ------------------------------------------------------------------ hush detection
def test_ends_with_hush_is_false_for_an_empty_transcript():
    assert listen.ends_with_hush("") is False
    assert listen.ends_with_hush("   ") is False


# ------------------------------------------------------------------ openWakeWord
class _OwwModel:
    instances: list = []

    def __init__(self, wakeword_models, inference_framework):
        self.models, self.framework = wakeword_models, inference_framework
        self.scores = [{"hey_alice": 0.1}]
        self.resets = 0
        _OwwModel.instances.append(self)

    def predict(self, chunk):
        assert len(chunk) == 1280
        return self.scores.pop(0) if self.scores else {"hey_alice": 0.0}

    def reset(self):
        self.resets += 1


def _fake_oww(monkeypatch):
    model_mod = types.ModuleType("openwakeword.model")
    model_mod.Model = _OwwModel
    pkg = types.ModuleType("openwakeword")
    pkg.model = model_mod
    monkeypatch.setitem(sys.modules, "openwakeword", pkg)
    monkeypatch.setitem(sys.modules, "openwakeword.model", model_mod)


def test_wake_word_loads_the_model_and_resets_it_after_a_hit(monkeypatch):
    _fake_oww(monkeypatch)
    w = listen.WakeWord("hey_alice.onnx", threshold=0.6)
    m = w.model
    assert m.models == ["hey_alice.onnx"] and m.framework == "onnx" and w.threshold == 0.6
    assert w.detect(_frame(0, 1280)) is False  # 80 ms chunk, low score
    m.scores = [{"hey_alice": 0.2}, {"hey_alice": 0.7}]
    assert w.detect(_frame(0, 2560)) is True  # two chunks, the second one hits
    assert m.resets == 1 and w._buf == b""
    assert w.detect(_frame(0, 100)) is False and len(w._buf) == 200  # less than a chunk waits for more


# ------------------------------------------------------------------ push-to-talk
class _Key:
    scroll_lock = "SCROLL"


class _KeyCode:
    @staticmethod
    def from_char(c):
        return f"char:{c}"


class _Listener:
    def __init__(self, on_press, on_release):
        self.on_press, self.on_release = on_press, on_release
        self.daemon = False
        self.started = self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def _fake_pynput(monkeypatch):
    kb = types.SimpleNamespace(Key=_Key, KeyCode=_KeyCode, Listener=_Listener)
    pkg = types.ModuleType("pynput")
    pkg.keyboard = kb
    monkeypatch.setitem(sys.modules, "pynput", pkg)
    monkeypatch.setitem(sys.modules, "pynput.keyboard", kb)


def test_push_to_talk_follows_the_key_through_pynput(monkeypatch):
    from alice import hotkeys

    monkeypatch.setattr(hotkeys, "IS_WIN", False)
    _fake_pynput(monkeypatch)
    ptt = listen.PushToTalk("<scroll_lock>")
    lis = ptt._listener
    assert lis.daemon and lis.started and ptt._target == "SCROLL"
    lis.on_press("other")
    assert not ptt.pressed.is_set()
    lis.on_press("SCROLL")
    assert ptt.pressed.is_set() and not ptt.released.is_set()
    lis.on_release("other")
    assert ptt.pressed.is_set()
    lis.on_release("SCROLL")
    assert not ptt.pressed.is_set() and ptt.released.is_set()
    ptt.stop()
    assert lis.stopped


def test_push_to_talk_takes_a_letter_key(monkeypatch):
    from alice import hotkeys

    monkeypatch.setattr(hotkeys, "IS_WIN", False)
    _fake_pynput(monkeypatch)
    assert listen.PushToTalk("<V>")._target == "char:v"
    assert listen.PushToTalk(" v ")._target == "char:v"


@pytest.mark.parametrize("key", ["<scrolllock>", "<ctrl+x>", "<>", "f99"])
def test_push_to_talk_rejects_a_key_name_pynput_does_not_know(monkeypatch, key):
    """A typo such as "<scrolllock>" used to bind its first letter ("s"): every "s" typed anywhere opened the
    microphone. Like the Windows key poller, an unknown name is an error now."""
    from alice import hotkeys

    monkeypatch.setattr(hotkeys, "IS_WIN", False)
    _fake_pynput(monkeypatch)
    with pytest.raises(ValueError, match="could not understand the key"):
        listen.PushToTalk(key)


# pynput's names on macOS (pynput/keyboard/_darwin.py)
MAC_KEYS = ("alt alt_l alt_r alt_gr backspace caps_lock cmd cmd_l cmd_r ctrl ctrl_l ctrl_r delete down end enter esc home left "
            "page_down page_up right shift shift_l shift_r space tab up media_play_pause").split() + [
    f"f{i}" for i in range(1, 21)]


def test_the_default_push_to_talk_key_is_off_on_a_mac(monkeypatch):
    """#1830: a Mac has no Scroll Lock, so the untouched setting must not name a key pynput will refuse there."""
    from alice import hotkeys
    from alice.config import default_config_dict

    default = default_config_dict()["voice"]["ptt_key"]
    assert listen.key_here(default, "darwin") == ""
    assert listen.key_here(default, "win32") == listen.key_here(default, "linux") == default
    monkeypatch.setattr(hotkeys, "IS_WIN", False)
    _fake_pynput(monkeypatch)
    monkeypatch.setattr(sys.modules["pynput"].keyboard, "Key", types.SimpleNamespace(**{k: k for k in MAC_KEYS}))
    assert listen.PushToTalk(listen.key_here("<alt_r>", "darwin"))._target == "alt_r"
    with pytest.raises(ValueError):
        listen.PushToTalk(listen.key_here("<pause>", "darwin"))  # chosen by hand: the user is told, see the assistant


def test_push_to_talk_polls_the_key_on_windows(monkeypatch):
    from alice import hotkeys

    made: list = []

    class Poller:
        def __init__(self, key, down, up):
            self.key, self.down, self.up = key, down, up
            self.started = self.stopped = False
            made.append(self)

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

    monkeypatch.setattr(hotkeys, "IS_WIN", True)
    monkeypatch.setattr(hotkeys, "KeyPoller", Poller)
    monkeypatch.setitem(sys.modules, "pynput", None)  # never imported on Windows
    ptt = listen.PushToTalk("<f13>")
    p = made[0]
    assert p.key == "<f13>" and p.started
    p.down()
    assert ptt.pressed.is_set() and not ptt.released.is_set()
    p.up()
    assert not ptt.pressed.is_set() and ptt.released.is_set()
    ptt.stop()
    assert p.stopped


def test_push_to_talk_records_until_the_key_is_released():
    ptt = listen.PushToTalk.__new__(listen.PushToTalk)
    import threading

    ptt.pressed = threading.Event()
    ptt.pressed.set()
    frames = [_frame(1), _frame(2), _frame(3)]

    class Mic:
        RATE = 16000

        def read(self):
            f = frames.pop(0)
            if not frames:
                ptt.pressed.clear()
            return f

    audio = ptt.record(Mic())
    assert isinstance(audio, Audio) and audio.rate == 16000
    assert audio.pcm == _frame(1) + _frame(2) + _frame(3)


def test_utterances_stop_when_asked():
    frames = iter([_frame(9000)] * 10)
    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return calls["n"] > 2

    assert list(listen.utterances(frames, _Always(), start_frames=1, stop=stop)) == []


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
