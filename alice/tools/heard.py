"""What came of a tune: did any sound come, and which key gave which note?

A key of an instrument changes little on the screen, and a piano with other keys than the model thought plays a wrong tune
that looks like the right one. So the computer's own output is listened to while ALICE plays (alice/voice/pc_sound.py: what goes to
the speakers, never the microphone; nothing is kept). The notes are read from it only where one is played at a time.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable

from alice.voice import pc_sound

OPENS = 0.8  # s for the sound to open; without it a tune is played all the same
AFTER = 0.05  # s from the key to the sound, about: the app, the mixer
WINDOW = 0.25  # s of a note that are looked at...
ENOUGH = 0.09  # ...and the least
LOWEST, HIGHEST = 45, 96  # A2 to C7: below, two neighbours can't be told apart in so short a time
SEEN = 3.0  # s after the start in which the screen is looked at for keys that light up

# Told what the speakers give while something is played (16-bit mono, its rate): an open microphone hears it too, and it is not the user.
taps: set[Callable[[bytes, int], None]] = set()


@dataclass
class Report:
    listened: bool = False  # there was something to hear with, and it was quiet before
    sounded: bool = False
    text: str = ""


class Listener:
    """Hears and sees what happens while something is played; both on threads of their own, so that the beat isn't touched."""

    def __init__(self, monitor: int | None = None, before: Any = None, opener: Any = None):
        self.monitor, self.before = monitor, before
        self.opener = opener or (lambda: pc_sound.speakers())
        self.changed = False  # something on the screen did
        self.pieces: list[tuple[float, bytes]] = []  # (time.perf_counter() at its end, sound)
        self._open, self._over = threading.Event(), threading.Event()
        self.ok = False

    def __enter__(self) -> Listener:
        self._ears = threading.Thread(target=self._listen, daemon=True, name="alice-hears-the-tune")
        self._ears.start()
        self._open.wait(OPENS)
        if self.before is not None:
            threading.Thread(target=self._look, daemon=True, name="alice-sees-the-keys").start()
        return self

    def __exit__(self, *_why: Any) -> None:
        if self.ok:
            time.sleep(0.1)  # the end of the last note is on its way
        self._over.set()
        self._ears.join(1.0)

    def _listen(self) -> None:
        source = None
        try:
            source = self.opener()
            self.ok = True
            self._open.set()
            while not self._over.is_set():
                pcm = source.read()
                if pcm:
                    self.pieces.append((time.perf_counter(), pcm))
                    for tap in tuple(taps):
                        tap(pcm, pc_sound.RATE)
                else:
                    time.sleep(0.01)
        except Exception:  # noqa: BLE001 - no speakers, no such interface: it is played without being heard
            self.ok = False
        finally:
            self._open.set()
            if source is not None:
                try:
                    source.close()
                except Exception:  # noqa: BLE001
                    pass

    def _look(self) -> None:
        from alice.tools import hands

        end = time.perf_counter() + SEEN
        try:
            while not self.changed and time.perf_counter() < end and not self._over.wait(0.25):
                now = hands.picture(self.monitor or 1)
                self.changed = now is not None and now.size == self.before.size and bool(hands.differences(self.before, now))
        except Exception:  # noqa: BLE001 - no picture: then it isn't known
            pass

    # ------------------------------------------------------------------ afterwards
    def report(self, notes: list[tuple[float, float, tuple[str, ...]]], began: float) -> Report:
        """What was heard of these notes (when, how long, what), the first one at `began`."""
        try:
            import numpy as np
        except ImportError:
            np = None  # type: ignore[assignment]
        if not self.ok or np is None or not notes or not began:
            return Report()
        sound = self._track(np, began)
        quiet = _loud(np, sound(began - 0.6, began))
        if quiet > 4 * pc_sound.QUIET:
            return Report()  # music was on already
        end = max(s + d for s, d, _w in notes)
        level = max((_loud(np, sound(began + s + AFTER, began + s + AFTER + 0.2)) for s, _d, _w in notes), default=0.0)
        if level < max(pc_sound.QUIET, 2 * quiet):
            return Report(listened=True)
        return Report(True, True, _named(np, sound, notes, began, end))

    def _track(self, np: Any, began: float) -> Any:
        """The sound on one time line, silence where Windows gave none."""
        pieces = list(self.pieces)
        if not pieces:
            return lambda a, b: np.zeros(0, dtype="float32")
        start = min(began - 1.0, pieces[0][0] - 1.0)
        line = np.zeros(int((pieces[-1][0] - start + 0.5) * pc_sound.RATE), dtype="float32")
        put = 0
        for at, pcm in pieces:
            x = np.frombuffer(pcm, dtype="<i2").astype("float32")
            i = max(put, int((at - start) * pc_sound.RATE) - len(x))
            # A piece that follows the last one belongs right behind it: its own time is when it was fetched
            if put and i - put < pc_sound.RATE // 25:
                i = put
            n = min(len(x), len(line) - i)
            if n > 0:
                line[i:i + n] = x[:n]
                put = i + n

        def cut(a: float, b: float) -> Any:
            i, j = (max(0, int((t - start) * pc_sound.RATE)) for t in (a, b))
            return line[i:j]

        return cut


def _loud(np: Any, x: Any) -> float:
    return float(np.sqrt(np.mean(x * x))) if len(x) else 0.0


def pitch(np: Any, now: Any, before: Any) -> int | None:
    """The one note (midi number) that is new in `now`; None when it can't be told."""
    if len(now) < ENOUGH * pc_sound.RATE:
        return None
    size = 16384

    def spectrum(x: Any) -> Any:
        return np.abs(np.fft.rfft(x * np.hanning(len(x)), size)) / max(1, len(x)) if len(x) > 64 else np.zeros(size // 2 + 1)

    new = np.maximum(spectrum(now) - spectrum(before), 0.0)  # what still rings from the last note is no news
    top = float(new.max())
    if top <= 0:
        return None
    k = size / pc_sound.RATE

    def at(freq: float) -> float:
        lo, hi = int(freq * 2 ** (-1 / 30) * k), int(freq * 2 ** (1 / 30) * k) + 2
        return float(new[lo:hi].max()) if hi < len(new) else 0.0

    score = {}
    for m in range(LOWEST, HIGHEST + 1):
        f = 440.0 * 2 ** ((m - 69) / 12)
        first = at(f)
        if first < 0.12 * top:
            continue
        # Its overtones speak for it; a strong tone an octave or a twelfth below, whose overtone it would be, against it
        score[m] = first + sum(0.7 ** h * at(f * (h + 1)) for h in range(1, 5)) - 0.9 * max(at(f / 2), at(f / 3))
    if not score:
        return None
    best = sorted(score, key=lambda m: score[m], reverse=True)
    return best[0] if len(best) < 2 or score[best[0]] > 1.1 * score[best[1]] else None


def _named(np: Any, sound: Any, notes: list[tuple[float, float, tuple[str, ...]]], began: float, _end: float) -> str:
    from alice.tools.play import midi, note_name

    heard: dict[str, Counter[int]] = {}
    for i, (start, long, what) in enumerate(notes):
        others = [n for j, n in enumerate(notes) if j != i and abs(n[0] - start) < WINDOW]
        room = min([WINDOW, long, *(n[0] - start for n in others if n[0] > start)])
        if len(what) != 1 or any(abs(n[0] - start) < 1e-3 for n in others):
            continue
        a = began + start + AFTER
        got = pitch(np, sound(a, a + room), sound(began + start - 0.1, began + start))
        if got is not None:
            heard.setdefault(what[0], Counter())[got] += 1
    sure = {name: c.most_common(1)[0][0] for name, c in heard.items() if c.most_common(1)[0][1] * 5 >= 3 * sum(c.values())}
    if not sure:
        return "SOUND: it was heard."
    written = {name: midi(name) for name in sure}
    if all(m is None for m in written.values()):  # keys of the keyboard: what they are on this instrument
        rows = sorted(sure.items(), key=lambda kv: kv[1])
        return "SOUND: it was heard. These keys gave these notes: " + ", ".join(f"{n} = {note_name(m)}" for n, m in rows[:40]) + "."
    wrong = {n: m for n, m in sure.items() if written[n] is not None and written[n] != m}
    if not wrong:
        return "SOUND: it was heard, and the notes were the ones you wrote."
    steps = {m - int(written[n] or 0) for n, m in wrong.items()}
    if len(steps) == 1 and len(wrong) == len(sure):
        by = steps.pop()
        if by % 12 == 0:
            return f"SOUND: it was heard, the right tune, {abs(by) // 12} octave{'s' if abs(by) > 12 else ''} {'higher' if by > 0 else 'lower'} than written."
        return f"SOUND: it was heard, every note {abs(by)} semitones {'higher' if by > 0 else 'lower'} than written: your places or keys are off by that much."
    return "SOUND: it was heard, but some were other notes: " + ", ".join(
        f"{n} sounded as {note_name(m)}" for n, m in sorted(wrong.items(), key=lambda kv: kv[1])[:20]) + ". Correct their places or keys."
