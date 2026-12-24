"""Where the time of one ALICE Live request goes, from the user's last word to the answer (issue #1584).

Every request of the Live bar, typed or spoken, gets one `RequestClock`. The places that do the work mark it (the app
when the message arrives and when words or a tool step reach the bar, the agent when it asks a model and hears back, the
input layer when the mouse or the keyboard is used), and the turn's end writes one line to ``logs/voice-timing.log`` and
one row to ``voice/latency.jsonl``, which ``alice voice latency`` sums up.

Two kinds of numbers, all in milliseconds:

- ``*_at``: how long after the user's last word (for typed text: after it was sent) something first happened;
- ``*_ms``: how long one step took by itself.

What did not happen is left out, never written as 0. Only lengths, times and model names: never the user's words, a
window's title or what is on the screen.
"""

from __future__ import annotations

import math
import re
import secrets
import statistics
import threading
import time
from typing import Any, Callable

STATE_KEY = "request_clock"  # ctx.state: the clock of the request this turn works on
MAX_MS = 3_600_000
VIAS = ("typed", "voice", "stt", "one-model")  # how it came in: typed, the live voice model, speech-to-text, one live model
GIVEN = ("since_ms", "upload_ms", "stt_ms", "decided_ms", "ready_ms")  # lengths the bar measured before the message
# The order of the line; anything else a caller adds comes after these.
ORDER = ("received_at", "upload_ms", "stt_ms", "decided_ms", "ready_ms", "route_ms", "model_at", "token_at", "tool_at",
         "input_at", "words_at", "asked_at", "end_at", "warm", "calls", "read_ahead", "read_ms", "see_act_ms", "inputs")


def millis(value: Any) -> int | None:
    """A length someone sent, as whole milliseconds in a sane range; None when it isn't one."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return round(min(number, MAX_MS))


class RequestClock:
    def __init__(self, timing: dict[str, Any] | None = None, clock: Callable[[], float] = time.monotonic):
        timing = timing if isinstance(timing, dict) else {}
        self.id = secrets.token_hex(4)
        self.clock = clock
        via = str(timing.get("via") or "")
        self.via = via if via in VIAS else "typed"
        self.values: dict[str, int] = {}
        self.names: dict[str, str] = {}
        given = {k: ms for k in GIVEN if (ms := millis(timing.get(k))) is not None}
        since = given.pop("since_ms", 0)
        self.t0 = clock() - since / 1000
        if since:
            self.values["received_at"] = since
        self.values.update(given)
        self._gaps: list[int] = []  # each look at the screen to the input it led to
        self._saw = 0.0
        self._inputs = 0
        self._done = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ marks (any thread)
    def mark(self, name: str, at: float | None = None) -> None:
        """`name` happened now, or at the monotonic time `at`. Only the first time counts."""
        with self._lock:
            if not self._done:
                ms = round(((self.clock() if at is None else at) - self.t0) * 1000)
                self.values.setdefault(f"{name}_at", max(0, min(ms, MAX_MS)))

    def took(self, name: str, seconds: float) -> None:
        """One step took `seconds`; a step made twice adds up."""
        ms = millis(seconds * 1000)
        with self._lock:
            if ms is not None and not self._done:
                self.values[f"{name}_ms"] = self.values.get(f"{name}_ms", 0) + ms

    def count(self, name: str, n: int = 1) -> None:
        with self._lock:
            if n and not self._done:
                self.values[name] = self.values.get(name, 0) + n

    def note(self, name: str, text: str) -> None:
        """A name that explains the numbers (the model). The first one counts."""
        text = re.sub(r"\s+", "_", str(text or "").strip())[:80]
        with self._lock:
            if text and not self._done:
                self.names.setdefault(name, text)

    # ------------------------------------------------------------------ seeing and acting
    def saw(self, at: float | None = None) -> None:
        """ALICE looks at the screen now: the next input is chosen on what she sees."""
        with self._lock:
            self._saw = self.clock() if at is None else at

    def acted(self, at: float | None = None) -> None:
        """An input (a click, a key, a scroll) goes out now."""
        now = self.clock() if at is None else at
        self.mark("input", now)
        with self._lock:
            self._inputs += 1
            if self._saw:
                self._gaps.append(max(0, round((now - self._saw) * 1000)))
                self._saw = 0.0

    def asked(self) -> None:
        """A question waits for the user: how long they think is not ALICE's time to act."""
        self.mark("asked")
        with self._lock:
            self._saw = 0.0

    # ------------------------------------------------------------------ the end
    def finish(self, how: str = "done") -> dict[str, Any]:
        """The request is over: its row, once ({} the second time)."""
        self.mark("end")
        with self._lock:
            if self._done:
                return {}
            self._done = True
            if self._gaps:
                self.values["see_act_ms"] = round(statistics.median(self._gaps))
            if self._inputs:
                self.values["inputs"] = self._inputs
            row: dict[str, Any] = {"id": self.id, "via": self.via, "end": how or "done", **self.names}
            row.update({k: self.values[k] for k in ORDER if k in self.values})
            row.update({k: v for k, v in self.values.items() if k not in row})
        return row


def visible_at(row: dict[str, Any]) -> int | None:
    """When the user first saw ALICE do something about it: a step, a word, or a question."""
    seen = [row[k] for k in ("tool_at", "words_at", "asked_at") if isinstance(row.get(k), int)]
    return min(seen) if seen else None


def of(ctx: Any) -> RequestClock | None:
    """The clock of the request `ctx` works on; None outside ALICE Live."""
    state = getattr(ctx, "state", None)
    clock = state.get(STATE_KEY) if isinstance(state, dict) else None
    return clock if isinstance(clock, RequestClock) else None


def saw(ctx: Any, at: float | None = None) -> None:
    clock = of(ctx)
    if clock is not None:
        clock.saw(at)


def acted(ctx: Any, at: float | None = None) -> None:
    clock = of(ctx)
    if clock is not None:
        clock.acted(at)


def acting(ctx: Any) -> None:
    """`acted`, for a tool that checks the mode later than here: Guide and Preview send nothing."""
    from alice.modes.policy import current_mode

    if of(ctx) is not None and current_mode(ctx) in ("drive", "background"):
        acted(ctx)


def write(row: dict[str, Any]) -> None:
    """One line in logs/voice-timing.log and one row for `alice voice latency`. A log never costs the user anything."""
    if not row:
        return
    from alice.config import alice_home
    from alice.voice import latency

    try:
        folder = alice_home() / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "voice-timing.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} source=live "
                    + " ".join(f"{k}={v}" for k, v in row.items()) + "\n")
    except OSError:
        pass  # a log line must not stop the answer
    seen = visible_at(row)
    if seen is not None:  # nothing was shown (stopped at once): there is no wait to measure
        latency.record("bar", seen / 1000, **row)
