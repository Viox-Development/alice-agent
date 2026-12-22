"""What the computer itself is playing: a video, a call, music, a game. Never the microphone.

Windows hands out a copy of what goes to the speakers ("loopback"), Linux has a monitor of the output. Nothing is saved
to disk, and nothing is recorded before somebody asks (`PCSound.take`, the `pc_sound` tool) or for long after.
"""

from __future__ import annotations

import array
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Protocol

RATE = 16000
STEP = RATE // 20
QUIET = 60  # of 32767, the average loudness of 50 ms: below it nothing is heard


class Source(Protocol):
    def read(self) -> bytes: ...  # int16 mono at RATE; b"" when there is nothing yet

    def close(self) -> None: ...


class NoSound(Exception):
    """What the computer plays can't be heard here; the text says why."""


# ---------------------------------------------------------------------------------------------- Windows
_LOOPBACK = 0x00020000
_CONVERT = 0x80000000 | 0x08000000  # AUTOCONVERTPCM and its better quality: Windows makes it mono at RATE
_SILENT = 0x2  # AUDCLNT_BUFFERFLAGS_SILENT
_BUFFER = 10_000_000  # 1 s in 100 ns


class WindowsSpeakers:
    """WASAPI loopback of the default speakers, by its COM interfaces (no package needed).

    Made, read and closed on one thread. Windows gives nothing at all while nothing is playing."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._c = ctypes
        self._ole = ctypes.windll.ole32  # type: ignore[attr-defined]
        self._ole.CoInitializeEx(None, 0)
        self._held: list[Any] = []
        try:
            devices = self._made()
            speakers = self._out(devices, 4, (ctypes.c_int, ctypes.c_int), 0, 1)  # GetDefaultAudioEndpoint(eRender, eMultimedia)
            client = self._out(speakers, 3, (ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p),  # Activate(IAudioClient)
                               self._guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"), 23, None)
            # WAVEFORMATEX: PCM, 1 channel, RATE, bytes a second, 2 bytes a sample, 16 bits
            wave = ctypes.create_string_buffer(b"".join(n.to_bytes(size, "little") for n, size in (
                (1, 2), (1, 2), (RATE, 4), (RATE * 2, 4), (2, 2), (16, 2), (0, 2))))
            self._call(client, 3, (ctypes.c_int, wintypes.DWORD, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_void_p, ctypes.c_void_p),
                       0, _LOOPBACK | _CONVERT, _BUFFER, 0, ctypes.addressof(wave), None)  # Initialize, shared
            self._capture = self._out(client, 14, (ctypes.c_void_p,), self._guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317"))  # GetService
            self._call(client, 10, ())  # Start
            self._client = client
        except OSError as e:
            self.close()
            code = (getattr(e, "winerror", None) or 0) & 0xFFFFFFFF
            if code == 0x80070490:
                raise NoSound("this PC has no speakers or headphones turned on, so nothing is being played") from e
            raise NoSound(f"Windows did not give the sound of the speakers ({code:#010x})") from e

    def _guid(self, text: str) -> Any:
        import uuid

        raw = self._c.create_string_buffer(uuid.UUID(text).bytes_le, 16)
        self._held.append(raw)
        return self._c.addressof(raw)

    def _made(self) -> int:
        got = self._c.c_void_p()
        make = self._ole.CoCreateInstance
        make.argtypes = [self._c.c_void_p, self._c.c_void_p, self._c.c_ulong, self._c.c_void_p, self._c.c_void_p]
        make.restype = self._c.HRESULT  # raises OSError
        make(self._guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 23, self._guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),
             self._c.addressof(got))
        self._held.append(got)
        return int(got.value or 0)

    def _call(self, it: int, slot: int, kinds: tuple[Any, ...], *args: Any) -> int:
        """Method number `slot` of a COM object; an OSError when it fails."""
        table = self._c.cast(it, self._c.POINTER(self._c.POINTER(self._c.c_void_p)))[0]
        method = self._c.WINFUNCTYPE(self._c.HRESULT, self._c.c_void_p, *kinds)(table[slot])  # type: ignore[attr-defined]
        return int(method(it, *args))

    def _out(self, it: int, slot: int, kinds: tuple[Any, ...], *args: Any) -> int:
        """The same for a method whose last argument gives an object back."""
        got = self._c.c_void_p()
        self._call(it, slot, (*kinds, self._c.c_void_p), *args, self._c.addressof(got))
        self._held.append(got)
        return int(got.value or 0)

    def read(self) -> bytes:
        c, out = self._c, []
        size = c.c_uint32()
        while True:
            self._call(self._capture, 5, (c.c_void_p,), c.addressof(size))  # GetNextPacketSize
            if not size.value:
                return b"".join(out)
            data, count, flags = c.c_void_p(), c.c_uint32(), c.c_uint32()
            self._call(self._capture, 3, (c.c_void_p,) * 5, c.addressof(data), c.addressof(count), c.addressof(flags), None, None)
            n = count.value * 2
            out.append(b"\0" * n if flags.value & _SILENT or not data.value else c.string_at(data.value, n))
            self._call(self._capture, 4, (c.c_uint32,), count.value)  # ReleaseBuffer

    def close(self) -> None:
        client, self._client = getattr(self, "_client", 0), 0
        if client:
            try:
                self._call(client, 11, ())  # Stop
            except OSError:
                pass  # the speakers were unplugged
        for got in reversed(self._held):
            if isinstance(got, self._c.c_void_p) and got.value:
                self._c.WINFUNCTYPE(self._c.c_ulong, self._c.c_void_p)(  # type: ignore[attr-defined]
                    self._c.cast(got.value, self._c.POINTER(self._c.POINTER(self._c.c_void_p)))[0][2])(got.value)  # Release
        self._held = []
        self._ole.CoUninitialize()


# ---------------------------------------------------------------------------------------------- Linux
class PulseMonitor:
    """PulseAudio or PipeWire: the monitor of the default output, by `parec`."""

    def __init__(self) -> None:
        import shutil

        exe = shutil.which("parec")
        if not exe:
            raise NoSound("hearing what the computer plays needs parec (package pulseaudio-utils)")
        self._p = subprocess.Popen([exe, "-d", "@DEFAULT_MONITOR@", "--format=s16le", f"--rate={RATE}", "--channels=1", "--latency-msec=50"],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

    def read(self) -> bytes:
        assert self._p.stdout is not None
        got = self._p.stdout.read(RATE // 10 * 2)  # waits for it
        if not got and self._p.poll() is not None:
            raise NoSound("the sound of the computer could not be opened (is PulseAudio or PipeWire running?)")
        return got

    def close(self) -> None:
        self._p.kill()
        self._p.wait()


def speakers() -> Source:
    if sys.platform == "win32":
        return WindowsSpeakers()
    if sys.platform.startswith("linux"):
        return PulseMonitor()
    raise NoSound("hearing what the computer plays works on Windows and Linux only")


# ---------------------------------------------------------------------------------------------- what is asked for
class PCSound:
    """Listens while somebody keeps asking. Each `take` goes on where the last one ended."""

    KEEP = 120.0  # s kept for who comes back late
    IDLE = 45.0  # s after the last take in which it stops listening
    OPEN = 6.0  # s for the sound to open

    def __init__(self, opener: Callable[[], Source] = speakers):
        self.opener = opener
        self._lock = threading.Condition()
        self._sound = bytearray()
        self._asked = 0.0
        self._takers = 0
        self._on: object | None = None  # the listening thread's own mark; another one or None ends it
        self._why = ""
        self.lost = 0.0  # s that came and went before anybody asked again

    def _listen(self, mark: object) -> None:
        source: Source | None = None
        try:
            source = self.opener()
            while True:
                pcm = source.read()
                with self._lock:
                    if self._on is not mark or (not self._takers and time.monotonic() - self._asked > self.IDLE):
                        return
                    self._ready = True
                    self._sound += pcm
                    over = len(self._sound) - int(self.KEEP * RATE) * 2
                    if over > 0:
                        del self._sound[:over]
                        self.lost += over / 2 / RATE
                    self._lock.notify_all()
                if not pcm:
                    time.sleep(0.03)
        except Exception as e:  # noqa: BLE001 - speakers unplugged, a driver: who asked is told
            with self._lock:
                if self._on is mark:
                    self._why = str(e) if isinstance(e, NoSound) else f"the sound of the computer stopped ({type(e).__name__})"
        finally:
            if source is not None:
                source.close()
            with self._lock:
                if self._on is mark:
                    self._on = None
                self._lock.notify_all()

    def take(self, seconds: float, cancelled: Callable[[], bool] = lambda: False) -> bytes:
        """The next `seconds` of sound: at once when they have passed already. Shorter when nothing was playing."""
        want = int(seconds * RATE) * 2
        with self._lock:
            self._takers += 1
            try:
                if self._on is None:
                    self._on, self._why, self._ready, self.lost = object(), "", False, 0.0
                    self._sound.clear()
                    threading.Thread(target=self._listen, args=(self._on,), daemon=True, name="alice-pc-sound").start()
                    end = time.monotonic() + self.OPEN
                    while not self._ready and self._on is not None and time.monotonic() < end and not cancelled():
                        self._lock.wait(0.1)
                    if not self._ready and self._on is not None and not cancelled():
                        self._on, self._why = None, "the sound of the computer did not open"
                end = time.monotonic() + (want - len(self._sound)) / 2 / RATE
                while len(self._sound) < want and self._on is not None and time.monotonic() < end and not cancelled():
                    self._lock.wait(0.1)
                if self._why and not self._sound:
                    raise NoSound(self._why)
                n = min(want, len(self._sound))
                n -= after_a_word(bytes(self._sound[n - min(RATE * 3, n // 6 * 2):n])) if n == want else 0  # not more than a third of it
                out = bytes(self._sound[:n])
                del self._sound[:n]
                return out
            finally:
                self._takers -= 1
                self._asked = time.monotonic()

    _ready = False

    def stop(self) -> None:
        with self._lock:
            self._on = None
            self._sound.clear()


def loudness(pcm: bytes) -> list[float]:
    """The average loudness of each 50 ms."""
    a, step = array.array("h", pcm[:len(pcm) // 2 * 2]), STEP
    return [sum(map(abs, a[i:i + step])) / step for i in range(0, len(a) - step + 1, step)]


def after_a_word(tail: bytes) -> int:
    """How many bytes at the end of this belong to the next piece, so that it is cut in the quietest place, not in a word."""
    rows = loudness(tail)
    if not rows:
        return 0
    quiet = min(reversed(range(len(rows))), key=rows.__getitem__)
    return len(tail) - (quiet * STEP + STEP // 2) * 2


def silent(pcm: bytes) -> bool:
    return not any(v > QUIET for v in loudness(pcm))


SOUND = PCSound()
