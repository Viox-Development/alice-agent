"""What a guarding watch (the monitor tool, #1968) looks for in the output of a long job.

Most trouble of a job that runs for hours prints no line that says so: it hangs, it gets slow. So a guard knows four
things besides plain patterns: silence, a number that stays past a limit, what is a problem and what is progress, and
what the end of the job looks like.

Nothing here has a thread, a file or a clock of its own. Every call is given the time, so a test of ten silent hours takes
none, and the same rules run over sample lines (`monitor action=test`).
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable

PROBLEM, PROGRESS, SEEN, END = "problem", "progress", "seen", "end"
LINE = 500  # characters kept of a line: in a message, in the saved watch
SEARCHED = 4000  # and looked at by the patterns: one line of a megabyte would hold the watch up
REST = 20_000  # an unfinished line this long is taken as a line
LAST = 15  # lines of output kept for the message about the end
SETTLED = 5.0  # s an unfinished line has to stand still before it is looked at
AWAY = 300.0  # s between two looks: the computer slept, and the job with it


@dataclass(frozen=True)
class Event:
    level: str  # PROBLEM | PROGRESS | SEEN | END
    code: str  # line | number | quiet | moving | until, and what the watch itself adds: exit | limit | lost
    text: str = ""  # for the model, in English; "" for a line that speaks for itself
    line: str = ""

    @property
    def key(self) -> str:
        """What is paced and counted together: the lines of a level, one number rule, silence and its end."""
        if self.code == "number":
            return self.text.rsplit(": it is ", 1)[0]
        return self.level if self.code == "line" else "quiet" if self.code == "moving" else self.code

    def row(self) -> list[str]:
        return [self.level, self.code, self.text, self.line]


@dataclass
class NumberRule:
    """A number in the line past a limit, `times` matching lines in a row."""

    rx: re.Pattern[str]
    below: float | None = None
    above: float | None = None
    times: int = 1
    row: int = 0

    def name(self) -> str:
        limits = [f"{word} {limit:g}" for word, limit in (("below", self.below), ("above", self.above)) if limit is not None]
        return f"/{self.rx.pattern}/ {' or '.join(limits)}" + (f", {self.times} times in a row" if self.times > 1 else "")

    def number(self, line: str) -> float | None:
        m = self.rx.search(line)
        raw = next((g for g in m.groups() if g is not None), "") if m else ""
        # 1,250 is a thousand and more, 0,45 a decimal comma
        raw = raw.replace(",", "" if re.fullmatch(r"[+-]?[1-9]\d{0,2}(,\d{3})+(\.\d+)?", raw) else ".")
        try:
            return float(raw)
        except ValueError:
            return None

    def past(self, value: float) -> bool:
        # Written this way round, a loss of "nan" is past every limit.
        return (self.below is not None and not value >= self.below) or (self.above is not None and not value <= self.above)

    def hit(self, line: str) -> float | None:
        """The number, when this line completes the row. It reports once; a good number starts the count again."""
        value = self.number(line)
        if value is None:
            return None
        self.row = self.row + 1 if self.past(value) else 0
        return value if self.row == self.times else None


def compiled(pattern: str, name: str = "pattern") -> re.Pattern[str] | None:
    try:
        return re.compile(pattern, re.I | re.M) if pattern else None
    except re.error as e:
        raise ValueError(f"invalid {name}: {e}") from e


def number_rule(raw: Any) -> NumberRule:
    """A rule as the model writes it: {"pattern", "below" and/or "above", "times"}. ValueError says what is missing."""
    raw = raw if isinstance(raw, dict) else {}
    rx = compiled(str(raw.get("pattern") or ""), "number pattern")
    if rx is None or not rx.groups:
        raise ValueError(r'a number rule needs a pattern with the number in a group, e.g. "speed ([\d.]+)"')
    try:
        below, above = (None if raw.get(k) is None else float(raw[k]) for k in ("below", "above"))
        times = max(1, int(raw.get("times") or 1))
    except (TypeError, ValueError) as e:
        raise ValueError(f"number rule /{rx.pattern}/: {e}") from e
    if below is None and above is None:
        raise ValueError(f"number rule /{rx.pattern}/ needs a limit: below or above")
    return NumberRule(rx, below, above, times)


def span(seconds: float) -> str:
    return f"{seconds / 60:.0f} min" if seconds < 7200 else f"{seconds / 3600:.1f} h"


class Guard:
    def __init__(self, now: float, *, pattern: str = "", problem: str = "", progress: str = "", until: str = "",
                 quiet_minutes: float = 0, numbers: Iterable[Any] = ()):
        self.pattern, self.problem, self.progress, self.until = (
            compiled(p, n) for p, n in ((pattern, "pattern"), (problem, "problem"), (progress, "progress"), (until, "until")))
        self.quiet = max(0.0, float(quiet_minutes or 0)) * 60
        self.numbers = [number_rule(n) for n in numbers]
        self.last: deque[str] = deque(maxlen=LAST)
        self.rest = ""  # a line that isn't finished yet: "speed 1" may become "speed 160"
        self.before: set[str] = set()  # the lines of a command's last run
        self.last_new = now  # when there was output last
        self.looked = now
        self.silent = False  # the silence was reported
        self.done_at = 0.0  # when the end was seen

    def feed(self, text: str, now: float, whole: bool = False) -> list[Event]:
        """New output. whole: all that a command printed, which says much the same in every run."""
        if whole:
            lines = [ln for ln in text.splitlines() if ln.strip()]
            fresh = [ln for ln in lines if ln not in self.before]
            self.before = set(lines)
        else:
            *lines, self.rest = re.split(r"[\r\n]+", self.rest + text)
            if len(self.rest) > REST:
                lines, self.rest = [*lines, self.rest], ""
            fresh = lines
        out: list[Event] = []
        if fresh if whole else text:
            if self.silent:
                out.append(Event(PROGRESS, "moving", f"there is output again, after {span(now - self.last_new)} of silence"))
            self.last_new, self.silent = now, False
        new = set(fresh)
        for line in lines:
            found = self.line(line, not whole or line in new)
            if self.done_at:
                found = [e for e in found if e.code != "until"]  # the end is told once
            elif any(e.code == "until" for e in found):
                self.done_at = now
            out += found
        return out

    def flush(self, now: float) -> list[Event]:
        """The source has ended: its last line may have no line break."""
        return self.feed("\n", now) if self.rest else []

    def line(self, line: str, fresh: bool = True) -> list[Event]:
        """What one line says. Numbers count in every run of a command, words only when they are new."""
        if not line.strip():
            return []
        seen, kept = line[:SEARCHED], line.strip()[:LINE]
        out = []
        for rule in self.numbers:
            value = rule.hit(seen)
            if value is not None:
                out.append(Event(PROBLEM, "number", f"{rule.name()}: it is {value:g}", kept))
        if fresh:
            self.last.append(kept)
            for level, rx in ((PROBLEM, self.problem), (PROGRESS, self.progress), (SEEN, self.pattern)):
                if rx is not None and rx.search(seen):
                    out.append(Event(level, "line", "", kept))
                    break
        if self.until is not None and self.until.search(seen):
            out.append(Event(END, "until", f"the job has ended, /{self.until.pattern}/ was seen", kept))
        return out

    def tick(self, now: float) -> list[Event]:
        """Silence, looked at between two reads."""
        if now - self.looked > AWAY:
            self.last_new += now - self.looked
        self.looked = now
        # The last line of a job, or a question it asks, may come without a line break. A number in it waits: "speed 1" may
        # become "speed 160".
        if self.rest and not self.done_at and now - self.last_new >= SETTLED and any(
                rx is not None and rx.search(self.rest[:SEARCHED]) for rx in (self.until, self.pattern)):
            return self.feed("\n", now)
        if not self.quiet or self.silent or self.done_at or now - self.last_new < self.quiet:
            return []
        self.silent = True
        last = self.rest.strip()[:LINE] or (self.last[-1] if self.last else "")
        return [Event(PROBLEM, "quiet", f"no new output for {span(now - self.last_new)}" + ("; the last line was:" if last else ""), last)]

    def state(self) -> dict[str, Any]:
        """What a saved watch goes on with after a restart."""
        return {"last": list(self.last), "rest": self.rest[-REST:], "last_new": self.last_new, "silent": self.silent,
                "done_at": self.done_at, "rows": [n.row for n in self.numbers], "before": sorted(self.before)[:500]}

    def restore(self, state: dict[str, Any], now: float) -> None:
        self.last.extend(str(x)[:LINE] for x in state.get("last") or [])
        self.rest = str(state.get("rest") or "")
        self.last_new = min(now, float(state.get("last_new") or now))
        self.silent = bool(state.get("silent"))
        self.done_at = float(state.get("done_at") or 0)
        self.before = {str(x) for x in state.get("before") or []}
        for rule, row in zip(self.numbers, state.get("rows") or [], strict=False):
            rule.row = int(row)


class Pace:
    """How often one kind of news goes to the chat: the first at once, a flood ever more rarely. Every message costs a turn
    of the model, and a job that prints an error each second would cost one every half minute for a day."""

    FIRST, MOST = 30.0, 900.0

    def __init__(self) -> None:
        self.gap, self.sent = self.FIRST, 0.0

    def ready(self, now: float) -> bool:
        return not self.sent or now - self.sent >= self.gap

    def went(self, now: float) -> None:
        flood = self.sent and now - self.sent < self.gap * 2
        self.gap = min(self.gap * 2, self.MOST) if flood else self.FIRST
        self.sent = now


def try_out(guard: Guard, text: str) -> str:
    """What these rules would have reported over sample lines: a rule that never matches looks like a healthy job."""
    lines = [ln for ln in re.split(r"[\r\n]+", text) if ln.strip()]
    hits: dict[str, list[tuple[int, str]]] = {}
    values: dict[str, list[float]] = {n.name(): [] for n in guard.numbers}
    events = ended = 0
    for i, line in enumerate(lines, 1):
        for n in guard.numbers:
            if (value := n.number(line[:SEARCHED])) is not None:
                values[n.name()].append(value)
        for e in guard.line(line):
            name = e.key
            hits.setdefault(name, []).append((i, e.line))
            events += 1
            ended = ended or (i if e.code == "until" else 0)
        if ended:
            break
    asked = [(name, rx.pattern) for name, rx in ((PROBLEM, guard.problem), (PROGRESS, guard.progress), (SEEN, guard.pattern),
                                                 ("until", guard.until)) if rx is not None]
    out = [f"{len(lines)} sample lines, {events} would have been reported."]
    for name, pattern in asked:
        out.append(_tried(f"{'pattern' if name == SEEN else name} /{pattern}/", hits.get(name, [])))
    for n in guard.numbers:
        got = values[n.name()]
        found = f"{len(got)} numbers, {min(got):g} to {max(got):g}" if got else "no line has this number: check the pattern"
        out.append(_tried(f"number {n.name()} ({found})", hits.get(n.name(), [])))
    if ended and ended < len(lines):
        out.append(f"The watch would have ended at line {ended}; the {len(lines) - ended} lines after it were not looked at.")
    if guard.quiet:
        out.append(f"quiet_minutes={guard.quiet / 60:g} can't be tried on lines: they don't say when they were written.")
    return "\n".join(out)


def _tried(name: str, hits: list[tuple[int, str]]) -> str:
    if not hits:
        return f"- {name}: never"
    shown = hits if len(hits) <= 3 else [hits[0], hits[1], hits[-1]]
    return f"- {name}: {len(hits)} times\n" + "\n".join(f"    line {i}: {text[:200]}" for i, text in shown)
