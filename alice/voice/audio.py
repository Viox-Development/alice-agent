"""Audio data: 16 bit mono PCM (bytes) + sample rate. Requires no numpy.

Playback: uses sounddevice if available (can be stopped instantly); otherwise winsound on Windows,
paplay/aplay on Linux, afplay on macOS, from a temporary WAV file.
"""

from __future__ import annotations

import array
import io
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator


@dataclass
class Audio:
    pcm: bytes          # int16 little-endian mono
    rate: int = 24000

    @property
    def seconds(self) -> float:
        return len(self.pcm) / 2 / self.rate

    def to_wav(self) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.rate)
            w.writeframes(self.pcm)
        return buf.getvalue()

    def save(self, path) -> None:
        with open(path, "wb") as f:
            f.write(self.to_wav())

    @classmethod
    def from_wav(cls, data: bytes) -> "Audio":
        with wave.open(io.BytesIO(data), "rb") as w:
            ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            frames = w.readframes(w.getnframes())
        if width != 2:
            raise ValueError("only 16-bit WAV is supported")
        if ch > 1:
            a = array.array("h", frames)
            frames = array.array("h", (sum(a[i:i + ch]) // ch for i in range(0, len(a), ch))).tobytes()
        return cls(frames, rate)

    @classmethod
    def load(cls, path) -> "Audio":
        with open(path, "rb") as f:
            return cls.from_wav(f.read())

    @classmethod
    def from_floats(cls, samples, rate: int) -> "Audio":
        # Clamp before int(): a TTS model's NaN or inf sample raised ValueError/OverflowError and lost the sentence.
        a = array.array("h", (_to_int16(s) for s in samples))
        return cls(a.tobytes(), rate)

    @classmethod
    def silence(cls, seconds: float, rate: int = 24000) -> "Audio":
        return cls(b"\x00\x00" * int(seconds * rate), rate)

    def frames(self, samples: int = 480) -> list[bytes]:
        """In pieces of 30 ms at 16 kHz, as the microphone gives them; the last one is filled up with silence."""
        n = samples * 2
        return [self.pcm[i:i + n].ljust(n, b"\0") for i in range(0, len(self.pcm), n)]

    def __add__(self, other: "Audio") -> "Audio":
        if other.rate != self.rate:
            other = other.resample(self.rate)
        return Audio(self.pcm + other.pcm, self.rate)

    def polish(self, fade_in: float = 0.005, fade_out: float = 0.05, pad: float = 0.15,
               rel_floor: float = 0.06, max_trim: float = 2.0) -> "Audio":
        """Smooth the start/end of the audio: cut the noise/click tail at the end, add a short fade and silence.
        PCM that stops abruptly makes a "click" or crackle on the speaker. The tail threshold is relative to the
        loudest part of the audio (anything below 6% of the speech peak counts as tail), so a faint but not silent
        crackle at the end is cut too."""
        a = array.array("h", self.pcm[: len(self.pcm) // 2 * 2])
        if not a:
            return self
        win = max(1, int(self.rate * 0.02))
        levels = [math.sqrt(sum(x * x for x in a[i:i + win]) / max(1, len(a[i:i + win])))
                  for i in range(0, len(a), win)]
        peak = max(levels) or 1.0
        thr = max(0.004 * 32768, peak * rel_floor)
        last = len(levels) - 1
        min_last = max(0, len(levels) - int(max_trim / 0.02))
        while last > min_last and levels[last] < thr:
            last -= 1
        end = min(len(a), (last + 1) * win + int(self.rate * 0.06))
        a = a[:end]
        n_in, n_out = min(len(a), int(self.rate * fade_in)), min(len(a), int(self.rate * fade_out))
        for i in range(n_in):
            a[i] = int(a[i] * i / n_in)
        for i in range(n_out):
            j = len(a) - n_out + i
            a[j] = int(a[j] * (1 - (i + 1) / n_out))
        return Audio(a.tobytes() + b"\x00\x00" * int(self.rate * pad), self.rate)

    def resample(self, rate: int) -> "Audio":
        """Linear interpolation; good enough for speech."""
        if rate == self.rate or not self.pcm:
            return Audio(self.pcm, rate)
        # An odd byte (a cut stream) made array() raise; the half sample is dropped as in polish() and rms().
        src = array.array("h", self.pcm[: len(self.pcm) // 2 * 2])
        if not src:
            return Audio(b"", rate)
        n = int(len(src) * rate / self.rate)
        ratio = self.rate / rate
        out = array.array("h", bytes(2 * n))
        last = len(src) - 1
        for i in range(n):
            x = i * ratio
            j = int(x)
            f = x - j
            out[i] = int(src[j] * (1 - f) + src[min(j + 1, last)] * f)
        return Audio(out.tobytes(), rate)


def _to_int16(sample) -> int:
    v = float(sample) * 32767
    return 0 if math.isnan(v) else int(max(-32768.0, min(32767.0, v)))


def rms(pcm: bytes) -> float:
    """Audio level, 0..1."""
    if len(pcm) < 2:
        return 0.0
    a = array.array("h", pcm[: len(pcm) // 2 * 2])
    return math.sqrt(sum(s * s for s in a) / len(a)) / 32768


# ----------------------------------------------------------------------- playback
_devices = threading.RLock()  # the list of sound devices is being read again, or a stream is being opened
_open_streams = 0


@contextmanager
def in_use() -> Iterator[None]:
    """A sound stream of ours is open: `refresh_devices` leaves it alone."""
    global _open_streams
    with _devices:
        _open_streams += 1
    try:
        yield
    finally:
        with _devices:
            _open_streams -= 1


def refresh_devices() -> bool:
    """PortAudio lists the sound devices once, when it starts, so a microphone plugged in later was not found until ALICE
    was restarted. Start it again; not while something plays or listens, as that would cut it off (False)."""
    with _devices:
        if _open_streams:
            return False
        try:
            import sounddevice as sd

            sd._terminate()
            sd._initialize()
            return True
        except Exception:  # noqa: BLE001 - no sound library, or it can't start: opening the device says why
            return False


def silence(out: Any, on_cut: Callable[[], None] | None = None, until: float = 0.0) -> float:
    """Make a sounddevice stream silent now: what it was given and has not played yet, up to a few tenths of a second, is
    dropped. `until`: when it would have run out (time.monotonic). Returns how many seconds of sound that was."""
    left = min(float(getattr(out, "latency", 0.0) or 0.0), max(0.0, until - time.monotonic()))
    try:
        out.abort()
        out.start()
    except Exception:  # noqa: BLE001 - it plays the rest, as it always did
        return 0.0
    if on_cut is not None:
        on_cut()
    return left


class Player:
    """Plays a single sound; stop() silences it immediately. play() blocks until it finishes. hold() makes it wait."""

    tap: Callable[[bytes, int], None] | None = None  # what goes to the device, for alice/voice/echo.py
    on_cut: Callable[[], None] | None = None  # what the device had not played yet was dropped
    _hold_until = 0.0

    def __init__(self):
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        try:
            import sounddevice  # noqa: F401
            self.backend = "sounddevice"
        except (ImportError, OSError):
            self.backend = "winsound" if sys.platform == "win32" else self._cli()

    @staticmethod
    def _cli() -> str:
        for name in ("paplay", "aplay", "afplay"):
            if shutil.which(name):
                return name
        return "none"

    @property
    def available(self) -> bool:
        return self.backend != "none"

    def stop(self) -> None:
        self._stop.set()
        self._hold_until = 0.0
        if self.backend == "sounddevice":
            try:
                import sounddevice as sd

                sd.stop()
            except Exception:
                pass  # playback may already have stopped
        elif self.backend == "winsound":
            import winsound

            winsound.PlaySound(None, winsound.SND_PURGE)
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def hold(self, seconds: float) -> bool:
        """Go quiet for this long, or until it is said again; 0 = go on where it stopped. False: this way of playing
        can't."""
        if self.backend != "sounddevice":
            return False
        self._hold_until = time.monotonic() + seconds if seconds > 0 else 0.0
        return True

    def play(self, audio: Audio) -> bool:
        """Play the sound. Returns True if it played to the end, False if it was stopped."""
        self._stop.clear()
        if self.backend == "sounddevice":
            import sounddevice as sd

            with in_use(), sd.RawOutputStream(samplerate=audio.rate, channels=1, dtype="int16") as out:
                chunk = audio.rate // 25 * 2  # 40 ms
                i, last = 0, 0.0  # last: when the device runs out of what it was given
                while i < len(audio.pcm):
                    if self._stop.is_set():
                        silence(out, self.on_cut)
                        return False
                    if time.monotonic() < self._hold_until:
                        if last:
                            i, last = max(0, i - int(silence(out, self.on_cut, last) * audio.rate) * 2), 0.0
                        time.sleep(0.01)
                        continue
                    piece = audio.pcm[i:i + chunk]
                    i += chunk
                    if self.tap is not None:
                        self.tap(piece, audio.rate)
                    out.write(piece)
                    last = max(last, time.monotonic()) + len(piece) / 2 / audio.rate
            return not self._stop.is_set()
        if self.backend == "none":
            return False
        fd, path = tempfile.mkstemp(suffix=".wav")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(audio.to_wav())
            if self.backend == "winsound":
                import winsound

                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                self._stop.wait(audio.seconds + 0.1)
            else:
                self._proc = subprocess.Popen([self.backend, path], stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL)
                while self._proc.poll() is None and not self._stop.wait(0.05):
                    pass
                # A stop that came before the process existed found nothing to kill (#1133).
                if self._stop.is_set() and self._proc.poll() is None:
                    self._proc.kill()
            return not self._stop.is_set()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass  # temporary file; leaving it behind is harmless


# -------------------------------------------------------------------- microphone
class Microphone:
    """Reads 30 ms PCM frames at 16 kHz from the microphone (requires sounddevice)."""

    RATE = 16000
    FRAME = 480  # 30 ms

    TARGET_PEAK = 0.35  # automatic gain: the speech peak level is brought up to about this value
    MAX_GAIN = 16.0
    # What counts as speech for the gain. It used to follow every sound, so in a quiet room it climbed to the maximum on the
    # noise, and came down over the first word of "Hey Alice".
    ABOVE = 3.0  # times the level of the room
    FAINT = 0.008  # the peak it takes while the room isn't known yet
    KNOWN = 33  # frames (1 s) after which it is
    STILL = 270  # frames (8 s) with nothing above the room, after which a level that is only the room's is forgotten
    LOUDEST = 0.9  # no gain takes a sample above this
    # Device buffer (sec). The default "low" is 0.06 sec: when the listening loop stalled longer than that (the game
    # hogging the CPU), audio was silently lost without an error. The "Ali" in "Alice naber" (what's up) went missing
    # and only "Ne hayır?" was left (Oct 30, measured: a 0.4 sec stall lost ~0.3 sec of audio). At 0.5 sec nothing
    # is lost, and the read wait is the same (30 ms), so it adds no latency.
    LATENCY = 0.5

    def __init__(self, device: int | str | None = None, auto_gain: bool = True):
        import sounddevice as sd

        self._sd = sd
        self.device = device
        self.auto_gain = auto_gain
        self.gain = 1.0
        self._peak = 0.0
        self._stream = None
        self.name = ""
        self.tell: Callable[[str, str], None] | None = None  # what is with this input (`MixedIn`), and a better one
        self._mixed: Any = None  # takes out what the computer plays, where this input has that in it too
        self._ready = b""
        self._due = 0.0  # when the next frame should be there

    def _open(self):
        sd = self._sd
        if self.device is None and sys.platform == "win32":
            # Windows' default is MME: the same mic is ~20x louder via WASAPI (measured on a Razer).
            wasapi = chosen_input(sd, wanted_input())
            if wasapi is None:
                wasapi = wasapi_twin(sd)
            if wasapi is not None:
                try:
                    st = sd.RawInputStream(samplerate=self.RATE, channels=1, dtype="int16", blocksize=self.FRAME,
                                           device=wasapi, extra_settings=sd.WasapiSettings(auto_convert=True),
                                           latency=self.LATENCY)
                    self.name = f"{sd.query_devices(wasapi)['name']} (WASAPI)"
                    return st
                except Exception:  # noqa: BLE001 - fall back to the default if it can't be opened
                    pass
        device = self.device if self.device is not None or sys.platform == "win32" else chosen_input(sd, wanted_input())
        st = sd.RawInputStream(samplerate=self.RATE, channels=1, dtype="int16", blocksize=self.FRAME,
                               device=device, latency=self.LATENCY)
        try:
            self.name = str(sd.query_devices(device, "input")["name"])
        except Exception:  # noqa: BLE001
            self.name = str(self.device or "default")
        return st

    def __enter__(self) -> "Microphone":
        used = in_use()
        used.__enter__()
        try:
            st = self._open()
            try:
                st.start()
            except Exception:
                st.close()
                raise
        except BaseException:
            used.__exit__(None, None, None)
            raise
        self._stream, self._used = st, used
        from alice.voice.mixed_in import MixedIn

        self._ready = b""
        self._mixed = MixedIn(self.name, True, self._says)
        return self

    def _says(self, what: str) -> None:
        if self.tell is not None:
            self.tell(what, self._mixed.better() if what == "unsure" else "")

    def __exit__(self, *exc) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None
        mixed, self._mixed = self._mixed, None
        if mixed is not None:
            mixed.close()
        used, self._used = getattr(self, "_used", None), None
        if used is not None:
            used.__exit__(None, None, None)

    def reopen(self) -> None:
        """When headphones sleep and wake up, the old stream keeps returning zeros: close it and reopen it."""
        self.__exit__()
        refresh_devices()
        self.__enter__()

    def read(self) -> bytes:
        if self._stream is None:  # reopen failed: the caller should try again
            raise OSError("microphone is closed")
        size = self.FRAME * 2
        while len(self._ready) < size:  # now and then a little waits in there, and comes with the next one
            data = self._frame()
            clean = data if self._mixed is None else self._mixed.clean(data)
            if clean and any(data) and not any(clean):
                clean = b"\x01\0" + clean[2:]  # only the computer was heard; but nothing at all means a microphone that is off
            self._ready += clean
        data, self._ready = self._ready[:size], self._ready[size:]
        return self._apply_gain(data) if self.auto_gain else data

    def _frame(self) -> bytes:
        """The next 30 ms. The wait for them is slept here and not left to PortAudio: once this loop has stalled for longer than
        `LATENCY`, Windows says for as long as the stream is open that sound is there when there is none, and PortAudio asks
        again and again without a pause. One late moment in a game cost a whole processor core until ALICE was restarted."""
        step = self.FRAME / self.RATE
        wait = self._due - time.perf_counter()
        if wait > 0:
            time.sleep(min(wait, step))
        began = time.perf_counter()
        data = bytes(self._stream.read(self.FRAME)[0])
        now = time.perf_counter()
        # It came later than thought: a little later next time. Else a hair sooner each time, as the two clocks drift apart
        self._due = now + step + 0.001 if now - began > 0.001 else self._due + step * 0.998
        return data

    _room: tuple[float, ...] = ()  # the peaks of the last 2 s
    _still = 0

    def _speech_level(self, peak: float) -> float:
        """How loud the user speaks on this microphone, 0 = not heard yet. The quiet between their words doesn't change it."""
        self._room = (*self._room[-59:], peak)
        known = len(self._room) >= self.KNOWN
        room = sorted(self._room)[len(self._room) // 5]  # speech has gaps, noise has none
        if peak > (max(0.003, self.ABOVE * room) if known else self.FAINT):
            self._peak, self._still = max(peak, self._peak * 0.995), 0
        else:
            self._still += 1
            if known and self._still > self.STILL and self._peak < self.ABOVE * room:
                self._peak = 0.0
        return self._peak

    def _apply_gain(self, data: bytes) -> bytes:
        a = array.array("h", data)
        if not a:
            return data
        peak = max(abs(min(a)), max(a)) / 32768
        if peak:  # zeros are a noise gate or a headset asleep, not a quiet room
            level = self._speech_level(peak)
            want = min(self.MAX_GAIN, max(1.0, self.TARGET_PEAK / level)) if level else 1.0
            self.gain += (want - self.gain) * 0.05
        if peak * self.gain > self.LOUDEST:
            # After a quiet spell the gain is at its highest, and it came down over 0.6 s: "Hey Alice" was cut square.
            self.gain = max(1.0, self.LOUDEST / peak)
        if self.gain <= 1.01:
            return data
        g = self.gain
        out = array.array("h", (max(-32768, min(32767, int(s * g))) for s in a))
        return out.tobytes()


def wanted_input() -> str:
    """[voice] input_device as it is now, "" for the system's own choice. Read from the file: a change counts the next time it opens."""
    import tomllib

    from alice.config import alice_home

    try:
        voice = tomllib.loads((alice_home() / "config.toml").read_text(encoding="utf-8-sig")).get("voice")
        return str((voice or {}).get("input_device") or "").strip()
    except (OSError, ValueError, AttributeError):
        return ""


def _inputs(sd) -> list[tuple[int, str]]:
    """The microphones, each once: Windows lists every one again for each of its sound systems, MME with the name cut off."""
    apis, rows = sd.query_hostapis(), []
    for i, d in enumerate(sd.query_devices()):
        api = apis[d["hostapi"]]["name"]
        if d.get("max_input_channels", 0) > 0 and (sys.platform != "win32" or "WASAPI" in api) and d["name"] not in [n for _i, n in rows]:
            rows.append((i, str(d["name"])))
    return rows


def input_names() -> list[str]:
    try:
        import sounddevice as sd

        return [name for _i, name in _inputs(sd)]
    except Exception:  # noqa: BLE001 - no sound library, or it lists nothing
        return []


def chosen_input(sd, name: str) -> int | None:
    """The microphone the user picked in Settings; None when there is none of that name now (then the system's own is used)."""
    if not name:
        return None
    try:
        return next((i for i, n in _inputs(sd) if n.strip().lower() == name.lower()), None)
    except Exception:  # noqa: BLE001
        return None


def wasapi_twin(sd) -> int | None:
    """The WASAPI counterpart of the default input device (MME names are cut off at 31 characters)."""
    try:
        default = sd.default.device[0]
        if default is None or default < 0:
            default = sd.query_devices(kind="input")["index"]
        info = sd.query_devices(default)
        apis = sd.query_hostapis()
        if "WASAPI" in apis[info["hostapi"]]["name"]:
            return None  # already WASAPI
        name = info["name"].strip()[:31].lower()
        for i, d in enumerate(sd.query_devices()):
            if (d.get("max_input_channels", 0) > 0 and "WASAPI" in apis[d["hostapi"]]["name"]
                    and d["name"].lower().startswith(name)):
                return i
    except Exception:  # noqa: BLE001
        return None
    return None


def mic_available() -> bool:
    try:
        import sounddevice as sd

        return any(d.get("max_input_channels", 0) > 0 for d in sd.query_devices())
    except Exception:
        return False
