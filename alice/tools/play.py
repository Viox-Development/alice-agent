"""Keys and clicks in time: a tune on a piano, chords, a rhythm, words typed to a beat, a key at the moment a thing shows up.

`hands` sends steps one after another, and each is checked, sent and answered for itself: notes of different lengths, two
hands or a held chord come out late and uneven that way. Here the model writes the whole piece at once, everything that can
be checked is checked before the first note, and then nothing but the clock counts. All keys that are down at the same time
are known to the emergency stop, and "dur", Stop, double Esc and the user's own hand end it within a few hundredths of a second.

What was played leaves little on the screen, so it is listened to as well (alice/tools/heard.py): the answer says whether any
sound came, and which key gave which note.
"""

from __future__ import annotations

import re
import threading
import time
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from alice.reflex.close_up import Region
from alice.tools import going_on, hands, heard, mouse, stale, why
from alice.tools.base import COMPUTER, Tool, ToolContext, ToolError, ToolResult, obj

MOST = 240.0  # s of one call
MANY = 3000  # keys and clicks of one call
TEMPO = 100.0  # beats a minute
AGAIN = 0.035  # s a key is up before the same one goes down again: some apps look only once a picture
LEGATO = 0.012  # s a note ends before its time, so that it doesn't run into the next one
SHORTEST = 0.02  # s a key is down at least
CLICK = 0.012  # s the button is down for a note of a chord played with one pointer
ROLL = 0.02  # s from one note to the next of such a chord
FIRST = 0.12  # s before the first note
LOOKS = 0.1  # s between two looks whether the window is still in front
SPIN = 0.0015  # s before its time a note is waited for without sleeping
LATE = 0.03  # s: later than this is said
MODIFIERS = ("shift", "ctrl", "alt")
SILENCE = "-"
CHANGED = 60  # 0-255: a place has changed when a channel of its colour did by this much
SPOT = 4  # px each way of the place that is watched
GONE = 2  # looks in a row without it before a place counts as off again: one odd picture inside a lit lamp is no new lamp (#1824)
MOST_CATCH = 120.0  # s
AHEAD = 12.0  # s before a part ends the model is asked for the next one, so that it follows without a gap
WAITS = 10.0  # s the instrument waits for a next part that was announced and has not come
NAMES = "tune_names"  # what the last call called its keys and places: the next part needn't say it again


class Clock:
    """The time a tune is played by: the machine's own. Everything here asks this one, so that a test can put a clock of its own in
    `CLOCK` and check the beat itself, not how late a busy machine wakes up from a sleep. alice/tools/heard.py times the sound with
    time.perf_counter(), which is what this one says too."""

    def now(self) -> float:
        return time.perf_counter()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def spin(self, at: float) -> None:
        """Wait for this moment awake: the last millisecond or so before a note, which a sleep would overshoot."""
        while time.perf_counter() < at:
            pass

    def wait(self, event: threading.Event, seconds: float) -> bool:
        """Until the event is set, or at most this long."""
        return event.wait(seconds)


CLOCK = Clock()

_NOTE = re.compile(r"([A-Ga-g])([#♯b♭]?)(-?\d)$")
_WHITE = {"C": 0, "D": 1, "E": 2, "F": 3, "G": 4, "A": 5, "B": 6}
_SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def midi(name: str) -> int | None:
    """The number of a note: C4 is 60. None: it is no note's name."""
    m = _NOTE.match(name)
    if m is None:
        return None
    return 12 * (int(m[3]) + 1) + _SEMI[m[1].upper()] + {"#": 1, "♯": 1, "b": -1, "♭": -1}.get(m[2], 0)


def note_name(number: int) -> str:
    return f"{NAMES[number % 12]}{number // 12 - 1}"


# ------------------------------------------------------------------ what the model wrote
@dataclass(frozen=True)
class Thing:
    """What one name stands for: keys that go down together, or a place that is clicked."""

    name: str
    keys: tuple[str, ...] = ()
    at: tuple[int, int] | None = None


@dataclass
class Note:
    start: float  # beats, later seconds
    length: float
    things: list[Thing]


def _beats(text: str, where: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)(?:/(\d+(?:\.\d+)?))?", text)
    if m is None or (m[2] and float(m[2]) == 0) or not float(m[1]):
        raise ToolError(f"{where}: ':{text}' is no length; write beats, e.g. a:1 or a:0.5 or a:1/3")
    return float(m[1]) / float(m[2] or 1)


def named(raw: Any, what: str) -> list[tuple[str, Any]]:
    """'C4 = 700, 210' and the like, or the same as an object."""
    if isinstance(raw, dict):
        return list(raw.items())
    out = []
    for one in [raw] if isinstance(raw, str) else raw or []:
        m = re.fullmatch(r"\s*(\S+?)\s*(?:=|:|\s)\s*(\S.*?)\s*", str(one), re.S)
        if m is None:
            raise ToolError(f"{what}: '{one}' is not written as 'name = ...'")
        out.append((m[1], m[2]))
    return out


class Places:
    """The names the model gave to places and keys, and the keyboard's own."""

    def __init__(self, places: Any, keys: Any, screen: Region):
        self.at: dict[str, tuple[int, int]] = {}
        self.keys: dict[str, str] = {}
        for name, p in named(places, "places"):
            if isinstance(p, str):
                p = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", p)]
            points = hands.pairs(p if p and isinstance(p, (list, tuple)) and isinstance(p[0], (list, tuple)) else [p], "click")
            if len(points) != 1 or not isinstance(points[0], (list, tuple)) or len(points[0]) != 2:
                raise ToolError(f"places: {name} needs one point [y, x], each 0-1000 of the picture")
            y, x = (hands._number(v, f"places {name}", -1e9, 1e9) for v in points[0])
            if not (0 <= y <= 1000 and 0 <= x <= 1000):
                raise ToolError(f"places: {name} [{y:g}, {x:g}] is outside the picture")
            self.at[self._plain(str(name))] = hands._inside(screen, *screen.point(y, x))
        for name, key in named(keys, "keys"):
            self.keys[self._plain(str(name))] = str(key).strip()
        self._whites()

    @staticmethod
    def _plain(name: str) -> str:
        """Bb3 and A#3 are one key."""
        number = midi(name.strip())
        return note_name(number) if number is not None else name.strip()

    def _whites(self) -> None:
        """A piano's keys lie at equal distances: two white ones that were pointed at give all others in the row."""
        whites, blacks = {}, []
        for name, (x, y) in self.at.items():
            if (m := _NOTE.match(name)) is None:
                continue
            if m[2]:
                blacks.append(y)
            else:
                whites[7 * int(m[3]) + _WHITE[m[1].upper()]] = (x, y)
        self.row: tuple[int, float, float, float, float] | None = None
        self.high = sum(blacks) / len(blacks) if blacks else None
        if len(whites) >= 2:
            a, b = min(whites), max(whites)
            (x0, y0), (x1, y1) = whites[a], whites[b]
            if x1 > x0:
                self.row = a, x0, (x1 - x0) / (b - a), y0, (y1 - y0) / (b - a)

    def _on_the_row(self, name: str, where: str) -> tuple[int, int] | None:
        m = _NOTE.match(name)
        if m is None or self.row is None:
            return None
        first, x0, wide, y0, down = self.row
        n = 7 * int(m[3]) + _WHITE[m[1].upper()] - first
        if not m[2]:
            return round(x0 + n * wide), round(y0 + n * down)
        if self.high is None:
            raise ToolError(f"{where}: give the place of one black key too, e.g. 'C#4 = y, x'; then all others are known")
        return round(x0 + (n + 0.5) * wide), round(self.high)

    def find(self, word: str, where: str, screen: Region) -> Thing:
        from alice.tools.computer import KEY_NAMES, split_keys, unknown_keys

        name = self._plain(word)
        if name in self.at:
            return Thing(name, at=self.at[name])
        if name in self.keys:
            word = self.keys[name]
        elif self.at or self.keys:
            if (spot := self._on_the_row(name, where)) is not None:
                inside = hands._inside(screen, *spot)
                if inside != spot:
                    raise ToolError(f"{where}: {name} would be outside the screen; which octaves does the piano have?")
                return Thing(name, at=spot)
            if midi(word) is not None:
                raise ToolError(f"{where}: where is {word}? Give its place in `places`, or its key in `keys`")
        elif midi(word) is not None:
            raise ToolError(f"{where}: {word} is a note. Say how it is played here: places = where two white keys (and one black) are, "
                            "e.g. 'C4 = 700, 210', 'C5 = 700, 480', 'C#4 = 560, 230', or keys = the key of each note, 'C4 = a'")
        names = split_keys(word, KEY_NAMES)
        if not names or unknown_keys(names):
            raise ToolError(f"{where}: no key and no place is called '{word}'")
        if "escape" in names:
            raise ToolError(f"{where}: Esc can't be played; it stops ALICE")
        return Thing(name if name in self.keys else word, keys=tuple(names))


def read_part(text: str, n: int, places: Places, screen: Region) -> list[Note]:
    """One line of music: `what:beats` after each other, `-` for silence, `+` for together."""
    out, now = [], 0.0
    for word in str(text).replace("|", " ").replace(",", " ").split():
        where = f"part {n}, '{word}'"
        what, sep, long = word.rpartition(":")
        if not sep:
            what, long = word, "1"
        length = _beats(long, where)
        if what != SILENCE:
            if not what:
                raise ToolError(f"{where}: what is played?")
            words = [what] if places._plain(what) in places.at or places._plain(what) in places.keys else what.split("+")
            if not all(words):
                raise ToolError(f"{where}: write the plus key as 'add'")
            things = [places.find(w, where, screen) for w in words]
            if len(things) > 1 and (held := [t for t in things if set(t.keys) <= set(MODIFIERS) and t.keys]):
                rest = [t for t in things if t not in held]  # shift+2+4: shift belongs to each of them
                mods = tuple(k for t in held for k in t.keys)
                things = [Thing("+".join([*mods, t.name]), keys=(*mods, *t.keys)) if t.keys else t for t in rest] or held
            out.append(Note(now, length, things))
        now += length
    if not out:
        raise ToolError(f"part {n} has no note in it")
    return [*out, Note(now, 0.0, [])]  # silence at the end counts when it is played again or another part follows


# ------------------------------------------------------------------ from notes to what goes down and up when
@dataclass
class Event:
    at: float  # s from the first note
    down: bool
    key: str = ""
    spot: tuple[int, int] | None = None
    note: int = -1  # the note that begins with it


@dataclass
class Score:
    events: list[Event]
    seconds: float
    notes: list[tuple[float, float, tuple[str, ...]]]  # when, how long, what: for the ears
    spots: list[tuple[int, int]] = field(default_factory=list)
    combos: list[tuple[str, ...]] = field(default_factory=list)


def compose(parts: list[list[Note]], beat: float, times: int = 1) -> Score:
    """Every key's and click's time, in seconds."""
    long = max(max(n.start + n.length for n in p) for p in parts)
    notes = sorted((Note((n.start + long * k) * beat, n.length * beat, n.things) for k in range(times) for p in parts for n in p if n.things),
                   key=lambda n: n.start)
    seconds = long * times * beat
    if seconds > MOST:
        raise ToolError(f"this takes {seconds:.0f} s; at most {MOST:.0f} s in one call. Play the first part of it")
    if sum(len(n.things) for n in notes) > MANY:
        raise ToolError(f"at most {MANY} notes in one call")
    starts: dict[str, list[float]] = {}  # of each key
    clicks: list[tuple[float, float, tuple[int, int], int]] = []
    presses: list[tuple[float, float, tuple[str, ...], int]] = []
    for i, n in enumerate(notes):
        rolled = 0
        for t in n.things:
            if t.at is not None:
                clicks.append((n.start + rolled * ROLL, n.start + n.length - LEGATO, t.at, i))
                rolled += 1
            else:
                presses.append((n.start, n.start + n.length - LEGATO, t.keys, i))
                for k in t.keys:
                    if k not in MODIFIERS or len(t.keys) == 1:
                        starts.setdefault(k, []).append(n.start)
    events: list[Event] = []
    for start, end, keys, i in presses:
        own = [k for k in keys if k not in MODIFIERS] or list(keys)
        mods = [k for k in keys if k not in own]
        for k in own:
            after = [s for s in starts[k] if s > start + 1e-6]
            until = max(start + SHORTEST, min(end, after[0] - AGAIN) if after else end)
            events += [Event(start, True, key=k, note=i), Event(until, False, key=k)]
        if mods:
            # Shift goes up before a note that is played without it: held through that one it would be another note
            others = [s for s, _e, ks, _i in presses if s > start + 1e-6 and not set(mods) <= set(ks)]
            until = max(start + SHORTEST / 2, min([end, *(s - LEGATO / 2 for s in others[:1])]))
            for m in mods:
                events += [Event(start - 0.004, True, key=m), Event(until, False, key=m)]
    clicks.sort()
    for (start, end, spot, i), following in zip(clicks, [*clicks[1:], None]):
        until = max(start + CLICK / 2, min(end, following[0] - (ROLL - CLICK)) if following else end)
        events += [Event(start, True, spot=spot, note=i), Event(until, False, spot=spot)]
    events.sort(key=lambda e: (e.at, e.down))
    return Score(events, seconds, [(n.start, n.length, tuple(t.name for t in n.things)) for n in notes],
                 list(dict.fromkeys(c[2] for c in clicks)), list(dict.fromkeys(p[2] for p in presses)))


# ------------------------------------------------------------------ playing
class Down:
    """The keys and the button that are down, counted: two hands can hold the same shift."""

    def __init__(self, pg: Any):
        self.pg = pg
        self._keys: dict[str, tuple[Callable[[], None], int]] = {}
        self._button: Callable[[], None] | None = None

    def key(self, name: str, down: bool) -> None:
        from alice.tools import computer

        up, count = self._keys.get(name, (None, 0))
        if down:
            self._keys[name] = (up or computer.key_down(name), count + 1)
        elif up is not None and count > 1:
            self._keys[name] = (up, count - 1)
        elif up is not None:
            del self._keys[name]
            up()

    def button(self, spot: tuple[int, int], down: bool) -> None:
        from alice.safety.killswitch import held_tracker, lift

        if self._button is not None:
            self._button()
            self._button = None
        if not down:
            return
        self.pg.moveTo(*spot, _pause=False)
        held_tracker.track_mouse_down("left")
        mouse.press(self.pg, "left")

        def up() -> None:
            if "left" in held_tracker.held_mouse_buttons:
                held_tracker.track_mouse_up("left")
                lift(self.pg, "left", _pause=False)

        self._button = up

    def send(self, e: Event) -> None:
        if e.spot is not None:
            self.button(e.spot, e.down)
        else:
            self.key(e.key, e.down)

    def all_up(self) -> None:
        if self._button is not None:
            self._button()
            self._button = None
        while self._keys:
            up, _count = self._keys.popitem()[1]
            up()


class _Elsewhere(Exception):
    """Another window has come to the front."""


@dataclass
class Playing:
    """The clock of one call, and what ends it early."""

    ctx: ToolContext
    front: int = 0
    late: float = 0.0
    done: int = 0  # notes that have begun
    began: float = 0.0  # CLOCK.now() of the first note
    _look: float = 0.0

    def go_on(self) -> None:
        from alice.modes import drive

        hands._go_on(self.ctx)
        it = going_on.now(self.ctx)
        if it is not None and it.dropped:
            raise hands._Stopped
        now = CLOCK.now()
        if now < self._look:
            return
        self._look = now + LOOKS
        drive.monitor.arm()  # the user's hand is watched for as long as this goes on
        state = self.ctx.state
        said = getattr(state.get("agent") if isinstance(state, dict) else None, "interjection", None)
        if getattr(said, "halted", False) is True:
            raise hands._Stopped
        if isinstance(state, dict) and (over := state.get("talk_stop")) is not None and over():
            raise hands._Stopped
        if self.front and (there := stale.front_window()) and there != self.front:
            raise _Elsewhere((drive._window_at(None) or (0, ""))[1])

    def until(self, at: float) -> None:
        """Wait for this moment of the clock. Windows sleeps to a millisecond or so, and the rest is waited out awake."""
        while (left := at - CLOCK.now()) > SPIN:
            self.go_on()
            CLOCK.sleep(min(left - SPIN, 0.015))
        CLOCK.spin(at)

    def play(self, score: Score, down: Down, start: float) -> None:
        last = -1
        for e in score.events:
            self.until(start + e.at)
            down.send(e)
            if e.down and e.note >= 0:
                self.late = max(self.late, CLOCK.now() - start - e.at)
                if e.note != last:
                    last, self.done = e.note, self.done + 1
        self.until(start + score.seconds)


# ------------------------------------------------------------------ pressing when something shows up
@dataclass
class Trap:
    """A place that is watched, and what is pressed when it changes."""

    at: tuple[int, int]
    thing: Thing
    colour: tuple[int, int, int] | None = None
    hold: bool = False
    was: tuple[int, ...] = ()
    on: bool = False
    hits: int = 0
    gone: int = 0  # looks in a row it hasn't shown since it was on

    def shows(self, now: tuple[int, ...]) -> bool:
        if self.colour is not None:
            return max(abs(a - b) for a, b in zip(now, self.colour)) <= hands.ROUGHLY
        return max(abs(a - b) for a, b in zip(now, self.was)) > CHANGED


def read_traps(raw: Any, places: Places, screen: Region) -> list[Trap]:
    out = []
    for n, one in enumerate(raw if isinstance(raw, list) else [raw], 1):
        where = f"catch {n}"
        if not isinstance(one, dict) or not one.get("at"):
            raise ToolError(f"{where} needs `at`, the place that is watched, and `press`")
        points = hands.pairs(one["at"], "click")
        if len(points) != 1 or not isinstance(points[0], (list, tuple)) or len(points[0]) != 2:
            raise ToolError(f"{where}: at is one point [y, x]")
        y, x = (hands._number(v, "at", 0, 1000) for v in points[0])
        spot = hands._inside(screen, *screen.point(y, x))
        press = str(one.get("press") or "click").strip()
        thing = Thing("click", at=spot) if press == "click" else places.find(press, where, screen)
        colour = None
        if one.get("colour"):
            rgb = re.fullmatch(r"#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})", str(one["colour"]).strip().lower())
            if rgb is None:
                raise ToolError(f"{where}: colour is written #rrggbb")
            colour = (int(rgb[1], 16), int(rgb[2], 16), int(rgb[3], 16))
        out.append(Trap(spot, thing, colour, one.get("hold") is True))
    if len(out) > 12:
        raise ToolError("at most 12 places can be watched")
    return out


def _colours(traps: list[Trap], box: Region, img: Any) -> list[tuple[int, ...]]:
    out = []
    for t in traps:
        x, y = t.at[0] - box.left, t.at[1] - box.top
        part = img.crop((max(0, x - SPOT), max(0, y - SPOT), x + SPOT + 1, y + SPOT + 1)).convert("RGB")
        bands = [sorted(b.tobytes()) for b in part.split()]
        out.append(tuple(b[len(b) // 2] for b in bands))
    return out


def around(spots: Iterable[tuple[int, int]], screen: Region) -> Region:
    xs, ys = zip(*spots)
    left, top = max(screen.left, min(xs) - SPOT), max(screen.top, min(ys) - SPOT)
    return Region(left, top, min(screen.left + screen.width, max(xs) + SPOT + 1) - left,
                  min(screen.top + screen.height, max(ys) + SPOT + 1) - top)


def press_when_seen(clock: Playing, traps: list[Trap], down: Down, screen: Region, seconds: float, most: int) -> int:
    """Look at these places again and again, some sixty times a second, and press the moment one of them changes."""
    from alice.reflex.close_up import capture

    box = around([t.at for t in traps], screen)
    for t, now in zip(traps, _colours(traps, box, capture(box))):
        t.was = now
    clock.began = CLOCK.now()
    end, hits, ups = clock.began + seconds, 0, []
    while (now_at := CLOCK.now()) < end:
        clock.go_on()
        for when, key in [u for u in ups if u[0] <= now_at]:
            down.key(key, False)
            ups.remove((when, key))
        looked = CLOCK.now()
        for t, now in zip(traps, _colours(traps, box, capture(box))):
            shows = t.shows(now)
            if shows:
                t.gone = 0
            elif t.on:
                t.gone += 1
                if t.gone < GONE:
                    continue  # still on: one look in between that missed it doesn't end it
            if shows and not t.on:
                hits += 1
                t.hits += 1
                clock.done = hits
                if t.thing.at is not None:
                    down.button(t.thing.at, True)
                    CLOCK.sleep(CLICK)
                    down.button(t.thing.at, False)
                else:
                    for k in t.thing.keys:
                        down.key(k, True)
                        if not t.hold:
                            ups.append((CLOCK.now() + 0.04, k))
            elif t.on and not shows and t.hold and t.thing.at is None:
                for k in t.thing.keys:
                    down.key(k, False)
            t.on = shows
        if hits >= most > 0:
            break
        CLOCK.sleep(max(0.0, 0.004 - (CLOCK.now() - looked)))
    return hits


# ------------------------------------------------------------------ a tune, on a thread of its own
class Tune(going_on.Going):
    """What is being played. It goes on while the model writes the next part, which then follows on the same clock: a song of several
    calls stood still for two seconds between them otherwise."""

    def __init__(self, ctx: ToolContext, screen: Region, monitor: int):
        super().__init__(ctx, "alice-plays")
        self.screen, self.monitor = screen, monitor
        self.clock = Playing(ctx)
        self.parts: list[Score] = []
        self.starts: list[float] = []  # of each part, once it is known
        self.notes: list[tuple[float, float, tuple[str, ...]]] = []  # all of them, from the first note on
        self.gap = 0.0  # s it had to wait for one
        self.stopped = ""
        self.ears: heard.Listener | None = None
        self.ends = float("inf")  # CLOCK.now() at which all that is there has been played

    def add(self, score: Score, more: bool) -> None:
        with self.changed:
            self.parts.append(score)
            self.more = more
            if self.ends < float("inf"):
                self.ends = max(self.ends, CLOCK.now()) + score.seconds
            self.changed.notify_all()

    def left(self) -> float:
        return max(0.0, self.ends - CLOCK.now()) if self.ends < float("inf") else sum(p.seconds for p in self.parts)

    def wait(self) -> None:
        """Until it is over, or, when more of it is to come, until it is time to write that."""
        while not CLOCK.wait(self.over, 0.02):
            if self.more and self.ends - CLOCK.now() <= AHEAD:
                return

    def _next(self, n: int, down: Down) -> Score | None:
        """The part after those that were played."""
        since, end = CLOCK.now(), CLOCK.now() + WAITS
        while True:
            with self.changed:
                if len(self.parts) > n and not self.dropped:
                    break
                if not self.more or CLOCK.now() > end:
                    self.over.set()  # under the lock: a part that comes now begins a new tune
                    return None
            self.clock.go_on()
            CLOCK.sleep(0.005)
        if n:
            self.gap += CLOCK.now() - since
        return self.parts[n]

    def work(self) -> None:
        from alice.modes import drive, own
        from alice.telemetry import request
        from alice.tools import computer

        ctx, screen, first = self.ctx, self.screen, self.parts[0]
        pg = computer._pyautogui()
        hand, down = ctx.state.get(own.STATE_KEY), Down(pg)
        with ExitStack() as turns:
            turns.enter_context(hand.lent(bool(first.combos)) if hand is not None else nullcontext())  # her window has the keyboard meanwhile
            allowed(ctx, first.spots, first.combos)
            turns.enter_context(drive.clear_of_bar(*first.spots) if first.spots else nullcontext())
            computer.unpark_mouse(screen.left + screen.width // 2, screen.top + screen.height // 2)
            before = hands.picture(self.monitor)
            self.clock.front = stale.front_window()
            with heard.Listener(self.monitor, before) as self.ears, drive.driving(ctx):
                request.acted(ctx)
                if not first.spots:
                    drive.monitor.tolerance = float("inf")  # their mouse is not in the way of a tune on the keyboard
                    # (the next input sets it again, drive.before_input)
                try:
                    self._all(down)
                except hands._TakenOver:
                    self.stopped = "taken"
                except hands._Stopped:
                    self.stopped = "stopped"
                except _Elsewhere as e:
                    self.stopped = elsewhere(e)
                except pg.FailSafeException:
                    self.stopped = "corner"
                finally:
                    down.all_up()

    def _all(self, down: Down) -> None:
        n, start = 0, 0.0
        while (score := self._next(n, down)) is not None:
            now = CLOCK.now()
            if not n:
                start = self.clock.began = now + FIRST
            elif now > start + LEGATO:
                start = now + LEGATO
            with self.changed:
                self.notes += [(start - self.clock.began + at, long, what) for at, long, what in score.notes]
                self.ends = start + sum(p.seconds for p in self.parts[n:])
            self.clock.play(score, down, start)
            start += score.seconds
            n += 1


def elsewhere(e: Exception) -> str:
    return f"another window has come to the front ('{str(e)[:80]}') and has the keyboard now"


def allowed(ctx: ToolContext, spots: list[tuple[int, int]], combos: list[tuple[str, ...]]) -> None:
    """All that is asked before an input, once for each key and place, before the first note."""
    for spot in spots:
        step = hands.Step("click", [spot])
        hands._not_her_own(step)
        hands._off_limits(ctx, step)
        hands._gate(ctx, step)
    letters = [c for c in combos if len([k for k in c if k not in MODIFIERS]) == 1 and not {"ctrl", "alt"} & set(c) and len(c[-1]) == 1]
    for n, combo in enumerate([*letters[:1], *(c for c in combos if c not in letters)]):
        step = hands.Step("key", keys=["+".join(combo)])
        if not n:
            hands._not_her_own(step)
            hands._off_limits(ctx, step)
        hands._gate(ctx, step)


# ------------------------------------------------------------------ the tool
class Play(Tool):
    name = "play"
    description = (
        "Plays in time on what is on the screen: a tune on a piano or any instrument (keys or mouse), chords, drums, a rhythm game, words "
        "typed to a beat. Write the whole piece in one call; the beat is kept here.\n"
        "- Keyboard: parts = ['a:1 s:1 d+g:2 -:1 a:0.5 s:0.5']: what is pressed and for how many beats; + is together, - is silence.\n"
        "- By notes: say once how a note is played, then write the music. places = ['C4 = 700, 210', 'C5 = 700, 480', 'C#4 = 560, 230'] (two "
        "white keys and a black one give the whole piano), or keys = ['C4 = a', 'D4 = s']; parts = ['E4:1 E4:1 F4:1 G4:1', 'C3+G3:4'], "
        "one line for each hand.\n"
        "- Are letters written on the piano's keys? Use keys: chords are only exact there.\n"
        "- A long song: its first part with more = true. It plays on while you write the next part, which follows without a gap.\n"
        "- To press the moment something shows (a reaction test, falling notes): catch.\n"
        "The answer says whether sound came and which key gave which note."
    )
    parameters = obj({
        "parts": {"type": "array", "items": {"type": "string"}, "description":
                  "Lines of music that start together. In a line: what:beats, separated by spaces. What is a key ('a', 'space', "
                  "'shift+2'), a name from `places` or `keys`, several with + (together), or - (silence). Beats: 1, 0.5, 1/3, 4."},
        "tempo": {"type": "number", "description": "Beats a minute. Default 100."},
        "places": {"type": "array", "items": {"type": "string"}, "description":
                   "Names for things that are clicked, 'name = y, x', each 0-1000 of the newest picture, y first. Of a white key: its lower part."},
        "keys": {"type": "array", "items": {"type": "string"}, "description": "Names for keys of the keyboard, 'name = key'."},
        "times": {"type": "integer", "description": "Play it all this many times."},
        "more": {"type": "boolean", "description": "Another part follows in your next call: about 20 to 40 s of music a call. Keys, places "
                                                   "and tempo stay as they were unless you give others."},
        "catch": {"type": "array", "description": "Instead of parts: places to watch.", "items": {"type": "object", "properties": {
            "at": {"type": "array", "items": {"type": "number"}, "description": "[y, x] of the place, where nothing is now and something will show."},
            "press": {"type": "string", "description": "The key to press then, or 'click' to click there."},
            "colour": {"type": "string", "description": "#rrggbb, when only this colour counts. Without it: any change."},
            "hold": {"type": "boolean", "description": "Keep the key down for as long as it shows."}}, "required": ["at", "press"]}},
        "seconds": {"type": "number", "description": "For catch: how long to watch. Default 20."},
        "most": {"type": "integer", "description": "For catch: stop after this many. Without it: only when the time is over."},
    }, [])
    risk = COMPUTER

    def summary(self, args: dict[str, Any]) -> str:
        parts = args.get("parts")
        if isinstance(parts, str):
            parts = [parts]
        if isinstance(parts, list) and parts:
            return " / ".join(" ".join(str(p).split())[:60] for p in parts[:2])
        return f"{len(args['catch'])} places" if isinstance(args.get("catch"), list) else ""

    def run(self, ctx: ToolContext, parts: Any = None, tempo: Any = None, places: Any = None, keys: Any = None, times: Any = None,
            more: Any = None, catch: Any = None, seconds: Any = None, most: Any = None) -> ToolResult:
        from alice.modes import dry_run, own
        from alice.modes.policy import guard

        if bool(parts) == bool(catch):
            raise ToolError("give parts (what to play) or catch (places to watch), one of the two")
        guard(ctx, self.name, "play")
        screen, monitor = hands.pictured(ctx)
        tune = going_on.now(ctx)
        tune = tune if isinstance(tune, Tune) else None
        if tune is not None and not (places or keys):
            places, keys, before = ctx.state.get(NAMES) or (None, None, None)
            tempo = before if tempo is None else tempo
        known = Places(places, keys, screen)
        score, traps = None, []
        if parts:
            lines = [parts] if isinstance(parts, str) else list(parts)
            beat = 60.0 / hands._number(TEMPO if tempo is None else tempo, "tempo", 10, 600)
            score = compose([read_part(p, n, known, screen) for n, p in enumerate(lines, 1)], beat,
                            int(hands._number(times or 1, "times", 1, 100)))
        else:
            traps = read_traps(catch, known, screen)
        skipped = dry_run.intercept(ctx, self.name, "play", target=self.summary({"parts": parts, "catch": catch}))
        if skipped is not None:
            return ToolResult(skipped)
        ctx.state[NAMES] = (places, keys, tempo)
        if tune is not None and score is not None:
            allowed(ctx, score.spots, [c for c in score.combos if all(c not in p.combos for p in tune.parts)])
            with tune.changed:
                if joined := not tune.over.is_set():
                    tune.add(score, more is True)
            if joined:
                return self._played(ctx, tune, score)
        going_on.let_it_end(ctx)
        with own.real_only(ctx, "a tune is played on the real mouse and keyboard, so that every note comes in time"):
            ctx.state["last_outcome"] = None
            if score is not None:
                tune = Tune(ctx, screen, monitor)
                tune.add(score, more is True)
                tune.begin()
                return self._played(ctx, tune, score)
            return self._catch(ctx, traps, screen, hands._number(20 if seconds is None else seconds, "seconds", 0.5, MOST_CATCH),
                               int(hands._number(most or 0, "most", 0, 10000)))

    @staticmethod
    def _catch(ctx: ToolContext, traps: list[Trap], screen: Region, seconds: float, most: int) -> ToolResult:
        from alice.modes import drive, own
        from alice.reflex.verify import unverified, verified
        from alice.telemetry import request
        from alice.tools import computer

        spots, combos = [t.thing.at for t in traps if t.thing.at is not None], [t.thing.keys for t in traps if t.thing.keys]
        pg, clock, stopped, hits = computer._pyautogui(), Playing(ctx), "", 0
        hand, down = ctx.state.get(own.STATE_KEY), Down(pg)
        with ExitStack() as turns:
            turns.enter_context(hand.lent(bool(combos)) if hand is not None else nullcontext())
            allowed(ctx, spots, combos)
            turns.enter_context(drive.clear_of_bar(*spots, *(t.at for t in traps)))
            computer.unpark_mouse(screen.left + screen.width // 2, screen.top + screen.height // 2)
            clock.front = stale.front_window()
            with drive.driving(ctx):
                request.acted(ctx)
                if not spots:
                    drive.monitor.tolerance = float("inf")
                try:
                    hits = press_when_seen(clock, traps, down, screen, seconds, most)
                except hands._TakenOver:
                    stopped = "taken"
                except hands._Stopped:
                    stopped = "stopped"
                except _Elsewhere as e:
                    stopped = elsewhere(e)
                except pg.FailSafeException:
                    stopped = "corner"
                finally:
                    down.all_up()
        ended(ctx, stopped, f"{clock.done} were caught until then")
        ctx.state["last_outcome"] = verified("click", "something showed there") if hits else unverified("click", "nothing showed there")
        return ToolResult(f"done: watched for {CLOCK.now() - clock.began:.0f} s and pressed {hits} times" if hits else
                          f"{hands.NOT_SEEN}: nothing changed at these places in {seconds:.0f} s, so nothing was pressed. Look where it shows up.")

    @staticmethod
    def _played(ctx: ToolContext, tune: Tune, score: Score) -> ToolResult:
        from alice.reflex.verify import unverified, verified

        tune.wait()
        if tune.over.is_set():
            tune.thread.join(3.0)
        if tune.error is not None:
            raise tune.error
        of = sum(len(p.notes) for p in tune.parts)
        ended(ctx, tune.stopped, f"{tune.clock.done} of {of} notes were played")
        goes_on = not tune.over.is_set()
        late = f"; one came {tune.clock.late * 1000:.0f} ms late" if tune.clock.late > LATE else ", each in time"
        if goes_on:
            said = [f"done: this part is being played{late}. It ends in {max(0.0, tune.ends - CLOCK.now()):.0f} s: send the next part now, it "
                    "follows without a gap. The last one goes without more."]
        else:
            said = [f"done: played {of} notes in {sum(p.seconds for p in tune.parts):.1f} s{late}"]
        if tune.gap > 0.05:
            said.append(f"It stood still for {tune.gap:.1f} s, waiting for a part: send longer ones.")
        ears = tune.ears
        now = CLOCK.now() - tune.clock.began
        report = ears.report([n for n in tune.notes if n[0] + min(n[1], heard.WINDOW) + heard.AFTER < now], tune.clock.began) if ears is not None else heard.Report()
        if report.text:
            said.append(report.text)
        if report.sounded or ears is not None and ears.changed:
            ctx.state["last_outcome"] = verified("click", "it was heard" if report.sounded else "it was seen")
        else:
            ctx.state["last_outcome"] = unverified("click", "nothing was seen" + (" or heard" if report.listened else ""))
            said.append(f"{hands.NOT_SEEN}: " + ("no sound came and " if report.listened else "") + "nothing on the screen changed while it was "
                        "played. Click the instrument once, look which keys or places it takes, then play it again.")
        return ToolResult("\n".join(said))


def ended(ctx: ToolContext, stopped: str, far: str) -> None:
    """Why it ended before its end, as an error."""
    from alice.modes import drive

    if stopped == "stopped":
        raise why.Failed(f"the user stopped ALICE ({far})", why.STOPPED)
    if stopped == "corner":
        raise why.Failed(f"the mouse is in a corner of the screen, the emergency stop: nothing more was sent ({far})", why.CORNER)
    if stopped == "taken":
        drive.before_input(ctx)  # says which it is, and waits until they let go
        raise why.Failed(f"user_resumed: the user had the mouse or keyboard for a moment ({far}). Look at the screen, then go on.", why.USER)
    if stopped:
        raise why.Failed(f"STOPPED: {stopped}; {far}. Bring the instrument to the front, then play it again.", why.WRONG_WINDOW)


TOOLS = [Play()]
