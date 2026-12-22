"""One sentence, one listener; and "dur" is for all of them (#1640).

ALICE can be spoken to in three ways at once: "Hey Alice" (the core's microphone, always on), the ALICE Live bar and a phone
call. The one the user opened has the floor, the bar before a call, and "Hey Alice" hears nothing meanwhile, so a request
is done once. A stop, whoever heard it, reaches the others: it is the user's voice, not one window's button.

The app and the core may be two processes, so both are small files in ~/.alice/voice, like the one of the voice enrolment:
`floor` holds who listens and runs out by itself (its time stamp is when), `stopped` changes with every stop. No words are
written to either.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Callable

BAR, CALL, WAKE = "bar", "call", "wake"
RANK = {BAR: 2, CALL: 1}
LASTS = 4.0  # s after which a listener that says nothing more has lost the floor


def _dir() -> Path:
    from alice.voice.speaker_id import voice_dir

    return voice_dir()


def _write(path: Path, text: str, at: float | None = None) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if at is not None:
            os.utime(path, (at, at))
    except OSError:
        pass  # without it each listens for itself, as before


def _until() -> float:
    try:
        return (_dir() / "floor").stat().st_mtime
    except OSError:
        return 0.0


def taken() -> bool:
    """Does the bar or a call listen now? Cheap enough for every microphone frame."""
    left = _until() - time.time()
    return 0 < left < 60  # further ahead: the clock was changed


def holder() -> str:
    if not taken():
        return ""
    try:
        return (_dir() / "floor").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def take(who: str, seconds: float = LASTS) -> bool:
    """`who` listens, for this long or until it says so again. False: one that comes before it does."""
    if RANK.get(holder(), 0) > RANK[who]:
        return False
    _write(_dir() / "floor", who, time.time() + seconds)
    return True


def free(who: str) -> None:
    if holder() == who:
        try:
            (_dir() / "floor").unlink()
        except OSError:
            pass  # it runs out


def stop_all(who: str) -> None:
    """The user said stop to `who`."""
    _write(_dir() / "stopped", f"{who} {time.time_ns()}")


class Stops:
    """What the others were told since the last look."""

    def __init__(self, who: str):
        self.who = who
        self._seen = self._stamp()

    @staticmethod
    def _stamp() -> int:
        try:
            return (_dir() / "stopped").stat().st_mtime_ns
        except OSError:
            return 0

    def new(self) -> bool:
        """Did the user stop one of the others?"""
        stamp = self._stamp()
        if stamp == self._seen:
            return False
        try:
            by = (_dir() / "stopped").read_text(encoding="utf-8").split(" ", 1)[0]
        except OSError:
            return False
        if not by:
            return False  # being written: the next look
        self._seen = stamp
        return by != self.who


def watch(who: str, during: Callable[[], bool], stop: Callable[[], None], every: float = 0.1) -> threading.Thread:
    """While `during()`, call `stop()` when the user stops one of the others."""
    stops = Stops(who)

    def run() -> None:
        while during():
            if stops.new():
                stop()
            time.sleep(every)

    t = threading.Thread(target=run, daemon=True, name=f"alice-floor-{who}")
    t.start()
    return t
