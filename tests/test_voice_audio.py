"""alice/voice/audio.py: WAV and float conversion, resampling, every playback backend, the microphone's WASAPI and
gain paths, and device discovery. Fake sounddevice and winsound modules stand in for real audio hardware."""

from __future__ import annotations

import array
import io
import random
import sys
import threading
import wave
from types import ModuleType
from types import SimpleNamespace as NS

import pytest

from alice.voice import audio
from alice.voice.audio import Audio, Microphone, Player, wasapi_twin


def _wav(pcm: bytes, rate=16000, channels=1, width=2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


# ------------------------------------------------------------------ Audio
def test_wav_round_trip_through_a_file(tmp_path):
    a = Audio(b"\x01\x00\xff\x7f" * 10, 16000)
    a.save(tmp_path / "a.wav")
    b = Audio.load(tmp_path / "a.wav")
    assert b == a and abs(b.seconds - 20 / 16000) < 1e-9


def test_from_wav_mixes_stereo_to_mono_and_refuses_8_bit():
    stereo = array.array("h", [100, 300, -200, -400]).tobytes()
    got = Audio.from_wav(_wav(stereo, rate=8000, channels=2))
    assert array.array("h", got.pcm).tolist() == [200, -300] and got.rate == 8000
    with pytest.raises(ValueError, match="only 16-bit WAV"):
        Audio.from_wav(_wav(b"\x80" * 10, width=1))


def test_from_floats_clamps_and_survives_nan_and_inf():
    got = Audio.from_floats([0.0, 0.5, 2.0, -2.0], 16000)
    assert array.array("h", got.pcm).tolist() == [0, 16383, 32767, -32768]
    # Bug: int(nan) / int(inf) raised before the clamp, so one bad sample from a TTS model lost the whole sentence.
    bad = Audio.from_floats([float("nan"), float("inf"), float("-inf")], 16000)
    assert array.array("h", bad.pcm).tolist() == [0, 32767, -32768]


def test_adding_audio_of_another_rate_resamples_it():
    a = Audio(b"\x00\x00" * 160, 16000) + Audio(b"\x00\x00" * 240, 24000)
    assert a.rate == 16000 and len(a.pcm) == 320 * 2


def test_resample_empty_same_rate_and_odd_byte():
    assert Audio(b"", 16000).resample(24000) == Audio(b"", 24000)
    same = Audio(b"\x01\x00", 16000)
    assert same.resample(16000).pcm == same.pcm
    # Bug: a stray byte made array.array raise "bytes length not a multiple of item size".
    up = Audio(b"\x10\x00\x20\x00\x7f", 16000).resample(24000)
    assert array.array("h", up.pcm).tolist() == [16, 26, 32]
    assert Audio(b"\x7f", 16000).resample(24000).pcm == b""


def test_polish_of_empty_audio_is_unchanged():
    empty = Audio(b"", 24000)
    assert empty.polish() is empty


def test_rms_levels():
    assert audio.rms(b"\x01") == 0.0
    assert audio.rms(b"\x00\x40" * 4 + b"\x01") == pytest.approx(0.5)


# ------------------------------------------------------------------ Player
def _fake_sounddevice(monkeypatch, stop_raises=False):
    sd = ModuleType("sounddevice")
    sd.written = []
    sd.stopped = 0

    class Stream:
        def __init__(self, **k):
            sd.opened = k

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def write(self, chunk):
            sd.written.append(chunk)
            if getattr(sd, "on_write", None):
                sd.on_write()

    def stop():
        sd.stopped += 1
        if stop_raises:
            raise RuntimeError("PortAudio not initialized")

    sd.RawOutputStream = Stream
    sd.stop = stop
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    return sd


def _fake_winsound(monkeypatch):
    ws = ModuleType("winsound")
    ws.SND_PURGE, ws.SND_FILENAME, ws.SND_ASYNC = 64, 0x20000, 1
    ws.calls = []
    ws.PlaySound = lambda sound, flags: ws.calls.append((sound, flags))
    monkeypatch.setitem(sys.modules, "winsound", ws)
    return ws


def test_player_backend_choice(monkeypatch):
    _fake_sounddevice(monkeypatch)
    assert Player().backend == "sounddevice"
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import fails
    monkeypatch.setattr(sys, "platform", "win32")
    assert Player().backend == "winsound"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(audio.shutil, "which", lambda n: "/usr/bin/aplay" if n == "aplay" else None)
    assert Player().backend == "aplay"
    monkeypatch.setattr(audio.shutil, "which", lambda n: None)
    p = Player()
    assert p.backend == "none" and not p.available


def test_sounddevice_player_plays_in_chunks_and_stops(monkeypatch):
    sd = _fake_sounddevice(monkeypatch, stop_raises=True)
    p = Player()
    sound = Audio(b"\x01\x00" * 4000, 16000)  # 0.25 s in 40 ms chunks: a stop or a pause takes effect at the next one
    assert p.play(sound) is True
    assert [len(c) for c in sd.written] == [1280] * 6 + [320] and sd.opened["samplerate"] == 16000
    sd.written.clear()
    sd.on_write = p.stop  # stop during the first chunk; sd.stop() raising is ignored
    assert p.play(sound) is False
    assert len(sd.written) == 1 and sd.stopped == 1


def test_winsound_player_plays_the_file_and_stop_purges(monkeypatch):
    ws = _fake_winsound(monkeypatch)
    p = Player.__new__(Player)
    p._stop, p._proc, p.backend = threading.Event(), None, "winsound"
    assert p.play(Audio(b"\x00\x00" * 160, 16000)) is True  # waits for the sound's length (10 ms + 0.1 s)
    path, flags = ws.calls[0]
    assert path.endswith(".wav") and flags == ws.SND_FILENAME | ws.SND_ASYNC
    import os

    assert not os.path.exists(path)  # the temporary file is removed
    p.stop()
    assert ws.calls[-1] == (None, ws.SND_PURGE)


def test_cli_player_plays_to_the_end_and_a_stuck_temp_file_is_harmless(monkeypatch):
    class Proc:
        def __init__(self, args, **k):
            self.args = args

        def poll(self):
            return 0

    monkeypatch.setattr(audio.subprocess, "Popen", Proc)

    def locked(path):
        raise PermissionError("in use")

    monkeypatch.setattr(audio.os, "unlink", locked)
    p = Player.__new__(Player)
    p._stop, p._proc, p.backend = threading.Event(), None, "afplay"
    assert p.play(Audio(b"\x00\x00" * 16, 16000)) is True
    assert p._proc.args[0] == "afplay"
    p.stop()  # the process has ended: nothing to kill


# ------------------------------------------------------------------ Microphone
def _fake_input_sd(monkeypatch, devices, apis, default=(0, 0), fail_wasapi=False, start_fails=False,
                   stop_fails=False, query_fails=False):
    sd = ModuleType("sounddevice")
    sd.opened, sd.closed = [], 0

    class Stream:
        def __init__(self, **k):
            if fail_wasapi and k.get("extra_settings") is not None:
                raise OSError("WASAPI exclusive mode")
            sd.opened.append(k)

        def start(self):
            if start_fails:
                raise OSError("device busy")

        def stop(self):
            if stop_fails:
                raise OSError("device vanished")

        def close(self):
            sd.closed += 1

        def read(self, n):
            return b"\x00\x01" * n, False

    def query_devices(device=None, kind=None):
        if query_fails and kind == "input":
            raise ValueError("no such device")
        if device is None and kind is None:
            return devices
        if device is None:
            return {**devices[0], "index": 0}
        return devices[device]

    sd.RawInputStream = Stream
    sd.WasapiSettings = lambda auto_convert: ("wasapi", auto_convert)
    sd.query_devices = query_devices
    sd.query_hostapis = lambda: apis
    sd.default = NS(device=list(default))
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    return sd


MME = {"name": "MME"}
WASAPI = {"name": "Windows WASAPI"}
DEVICES = [{"name": "Mikrofon (Razer Seiren Mini - Ch", "hostapi": 0, "max_input_channels": 1},
           {"name": "Speakers", "hostapi": 1, "max_input_channels": 0},
           {"name": "Mikrofon (Razer Seiren Mini - Chat)", "hostapi": 1, "max_input_channels": 1}]


def test_windows_default_mic_opens_its_wasapi_twin(monkeypatch):
    sd = _fake_input_sd(monkeypatch, DEVICES, [MME, WASAPI])
    monkeypatch.setattr(sys, "platform", "win32")
    with Microphone() as mic:
        assert mic.name == "Mikrofon (Razer Seiren Mini - Chat) (WASAPI)"
        assert sd.opened[0]["device"] == 2 and sd.opened[0]["extra_settings"] == ("wasapi", True)


def test_wasapi_open_failure_falls_back_to_the_default_device(monkeypatch):
    sd = _fake_input_sd(monkeypatch, DEVICES, [MME, WASAPI], fail_wasapi=True, query_fails=True)
    monkeypatch.setattr(sys, "platform", "win32")
    with Microphone() as mic:
        assert sd.opened[0]["device"] is None
        assert mic.name == "default"  # the device name could not be read


def test_mic_start_failure_closes_the_stream_and_exit_ignores_errors(monkeypatch):
    sd = _fake_input_sd(monkeypatch, DEVICES, [MME], start_fails=True)
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(OSError, match="device busy"):
        Microphone(device=0).__enter__()
    assert sd.closed == 1
    _fake_input_sd(monkeypatch, DEVICES, [MME], stop_fails=True)
    mic = Microphone(device=0).__enter__()
    mic.__exit__(None, None, None)  # stop() raising must not escape
    assert mic._stream is None


def test_auto_gain_raises_a_quiet_mic_and_leaves_loud_or_empty_frames(monkeypatch):
    _fake_input_sd(monkeypatch, DEVICES, [MME])
    monkeypatch.setattr(sys, "platform", "linux")
    mic = Microphone(device=0)
    assert mic._apply_gain(b"") == b""
    loud = array.array("h", [20000, -20000] * 10).tobytes()
    assert mic._apply_gain(loud) == loud and mic.gain == 1.0  # already above the target: no gain
    mic = Microphone(device=0)
    quiet = array.array("h", [300, -300] * 10).tobytes()
    for _ in range(40):
        got = mic._apply_gain(quiet)
    assert mic.gain > 5 and array.array("h", got)[0] > 300 * 5
    with mic:
        assert mic.read() != b"\x00\x01" * Microphone.FRAME  # read() goes through the gain


def _sound(peak, frames, seed=1):
    """Noise whose frames reach about this peak."""
    rng = random.Random(seed)
    return [array.array("h", (int(max(-1, min(1, rng.gauss(0, 1 / 3))) * peak * 32767) for _ in range(480))).tobytes() for _ in range(frames)]


def test_the_noise_of_a_quiet_room_is_not_turned_up(monkeypatch):
    """The gain stood at 16 after half a minute without speech, and came down over the "Hey Alice" that followed."""
    _fake_input_sd(monkeypatch, DEVICES, [MME])
    mic = Microphone(device=0)
    gains = []
    for peak, frames in ((0.004, 1000), (0.3, 40), (0.004, 2000), (0.02, 600)):
        for frame in _sound(peak, frames):
            mic._apply_gain(frame)
        gains.append(mic.gain)
    assert all(g < 1.7 for g in gains), gains
    mic = Microphone(device=0)
    for frame in _sound(0.02, 600):  # a fan, from the start: nobody has spoken yet
        mic._apply_gain(frame)
    assert mic.gain < 1.2


def test_a_quiet_microphone_stays_turned_up_between_two_sentences(monkeypatch):
    _fake_input_sd(monkeypatch, DEVICES, [MME])
    mic = Microphone(device=0)
    for frame in _sound(0.0003, 200) + _sound(0.02, 100):
        mic._apply_gain(frame)
    assert mic.gain > 12
    for frame in _sound(0.0003, 2000):
        mic._apply_gain(frame)
    assert mic.gain > 12


def test_a_huge_gain_comes_down_before_it_clips(monkeypatch):
    _fake_input_sd(monkeypatch, DEVICES, [MME])
    mic = Microphone(device=0)
    mic.gain, mic._peak = 16.0, 0.0
    out = array.array("h", mic._apply_gain(array.array("h", [10, 30000, -30000]).tobytes()))
    assert out[1] == 30000 and out[2] == -30000 and mic.gain == 1.0
    mic.gain, mic._peak = 16.0, 0.0
    first = array.array("h", mic._apply_gain(array.array("h", [0, 8000, -8000]).tobytes()))
    assert 8000 < first[1] < 32767 * 0.95  # louder still, and not cut square


# ------------------------------------------------------------------ device discovery
def test_wasapi_twin_cases():
    sd = NS(default=NS(device=[-1, 0]), query_devices=lambda device=None, kind=None: (
        {**DEVICES[0], "index": 0} if kind == "input" else DEVICES if device is None else DEVICES[device]),
        query_hostapis=lambda: [MME, WASAPI])
    assert wasapi_twin(sd) == 2  # no default set: asks for the input device
    sd.query_hostapis = lambda: [WASAPI, WASAPI]
    assert wasapi_twin(sd) is None  # the default is already WASAPI
    sd.query_hostapis = lambda: [MME, MME]
    assert wasapi_twin(sd) is None  # no twin

    def broken(*a, **k):
        raise OSError("PortAudio")

    sd.query_devices = broken
    assert wasapi_twin(sd) is None


def test_mic_available(monkeypatch):
    _fake_input_sd(monkeypatch, DEVICES, [MME])
    assert audio.mic_available()
    _fake_input_sd(monkeypatch, [DEVICES[1]], [MME])
    assert not audio.mic_available()
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    assert not audio.mic_available()


def test_the_wait_for_the_microphone_is_slept_here(monkeypatch):
    """After one stall PortAudio asks Windows without a pause for as long as it waits: that kept a processor core busy for hours."""
    from types import SimpleNamespace

    from alice.voice import audio

    now, busy, slept = [100.0], [0.0], []
    step = audio.Microphone.FRAME / audio.Microphone.RATE

    class Stream:
        """A frame every 30 ms by a clock of its own. What is waited for in `read` is busy waiting."""

        n = 0

        def read(self, frames):
            self.n += 1
            there = 100.0 + self.n * step * 1.0001
            busy[0] += max(0.0, there - now[0])
            now[0] = max(now[0], there)
            return b"\1\0" * frames, False

    monkeypatch.setattr(audio, "time", SimpleNamespace(perf_counter=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s))))
    mic = object.__new__(audio.Microphone)
    mic._stream, mic._due = Stream(), 0.0
    for _ in range(2000):
        assert len(mic._frame()) == 2 * mic.FRAME
    assert busy[0] < 0.05 * 2000 * step and max(slept) <= step
    assert now[0] - (100.0 + 2000 * step * 1.0001) < 0.005  # and hardly later than it came
    now[0] += 1.0  # this loop stood still for a second: what came meanwhile is read at once
    slept.clear()
    for _ in range(30):
        mic._frame()
    assert not slept
