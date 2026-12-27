"""The microphone that also carries what the computer plays: a streaming mixer's mix, "Stereo Mix", a virtual cable.

Over such an input ALICE hears music, a video and the voices of a call as well as the user, and takes them for the user.
A gate by loudness would take the user's words away with them. But inside the computer the sound isn't changed by a room:
it is the same wave, a little later and louder or quieter. So it is taken out of the wave itself, and what is left is
the user, whole, also while something plays:

* `Outputs` listens to everything the computer plays, each output by itself (alice/voice/pc_sound.py; nothing is kept).
* For each output `MixedIn` looks for a copy in the microphone's sound. It finds how much later it comes, follows the clocks
  of the two devices (they drift apart by a sample or two a second), and learns a short filter that turns the output into
  its copy. The copy is subtracted. No sound waits for this, except for a moment when an output begins to play.
* An ordinary microphone hears the speakers through a room. No short filter explains that, so nothing is found there and its
  sound goes on as it came.

**An output can carry the user's own voice**: a mixer plays its mix to the headphones too. Taken out, it would take their
words away. So an output is only used once it is known to be free of them (`_free`): the sound of the input had something loud
that it had not, or another output has all of it and more besides. While the microphones that are really there are quiet it can
be used too, but only until somebody speaks (`_maybe`): their first words show whether they are in it. As long as it isn't
known the sound goes on as it is, and the user is told once (`tell("unsure")`).

Needs numpy, which the voice packages bring; without it, and where the computer's sound can't be heard (macOS), nothing changes.
"""

from __future__ import annotations

import copy
import threading
import time
from collections import deque
from typing import Any, Callable, Iterable

from alice.voice import pc_sound

try:
    import numpy as np
except ImportError:  # pragma: no cover - the voice packages bring it
    np = None  # type: ignore[assignment]

RATE = pc_sound.RATE
BEFORE, TAPS = 16, 64  # the filter: 1 ms before the copy to 3 ms after it, room for a mixer's equaliser
HALF = 12  # samples on each side from which one between two samples is made
LOUD = 1e-6  # power of a sound that counts (-60 dB)
WHITE = 0.95  # highs count as much as lows: speech is understood by them


def _white(x: Any) -> Any:
    """...of a stretch that has one sample more in front."""
    return x[1:] - WHITE * x[:-1]


def _power(x: Any) -> float:
    return float(x @ x) / max(1, len(x))


# ---------------------------------------------------------------------------------------------- what the computer plays
class Line:
    """The last seconds of one output, by a count of its samples. Where nothing was played there is silence."""

    KEEP = 8 * RATE
    LATE = 0.05  # s: what was played longer ago than this has arrived here

    def __init__(self, key: str):
        self.key = key
        self._ring = np.zeros(self.KEEP, dtype="float32")
        self._lock = threading.Lock()
        self.end = 0  # the count of the next sample
        self._skew = 0.0  # what the count is behind the clock, in samples
        self._looked = -1e9
        self._until = -1e9  # when the last piece ended
        self.began = 0  # the count at which it went on after the last gap
        self.sounded = -1e9  # when it was last more than silence

    def put(self, pieces: Iterable[tuple[float, bytes]], now: float) -> None:
        """[(when it was played, 16-bit mono sound)], all that there is up to `now`."""
        with self._lock:
            for at, pcm in pieces:
                x = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype("float32") / 32768
                if not len(x):
                    continue
                # Only a real gap moves the count: the device's clock is its own, and following it here would tear the wave
                if abs(at - self._until) > 0.03:
                    self._to(max(self.end, round(at * RATE)))
                    self.began = self.end
                self._skew = at * RATE - self.end
                self._until = at + len(x) / RATE
                self._write(x)
                if float(np.abs(x).max()) > 0.001:
                    self.sounded = self._until
            self._looked = now

    def _to(self, at: int) -> None:
        gap = min(at - self.end, self.KEEP)
        self.end = at - gap
        self._write(np.zeros(gap, dtype="float32"))

    def _write(self, x: Any) -> None:
        x = x[-self.KEEP:]
        i = self.end % self.KEEP
        first = min(len(x), self.KEEP - i)
        self._ring[i:i + first] = x[:first]
        self._ring[:len(x) - first] = x[first:]
        self.end += len(x)

    def known(self) -> int:
        """Up to which count it is known what was played."""
        with self._lock:
            return max(self.end, int((self._looked - self.LATE) * RATE - self._skew))

    def count(self, when: float) -> int:
        return int(when * RATE - self._skew)

    def get(self, start: int, n: int) -> Any:
        out = np.zeros(n)
        with self._lock:
            lo, hi = max(start, self.end - self.KEEP), min(start + n, self.end)
            if hi > lo:
                out[lo - start:hi - start] = self._ring[np.arange(lo, hi) % self.KEEP]
        return out


class Outputs:
    """Listens to every output of the computer while somebody uses it. One for all (`OUTPUTS`)."""

    EVERY = 0.02  # s between two looks
    AGAIN = 3.0  # s between two looks for outputs that were plugged in or turned on
    LEVELS = 0.05  # s between two looks at how loud the microphones are

    def __init__(self, opener: Callable[[], Any] = pc_sound.every_output, clock: Callable[[], float] = time.perf_counter):
        self._opener, self.clock = opener, clock
        self._lock = threading.Lock()
        self._users: set[Any] = set()
        self._lines: dict[str, Line] = {}
        self._thread: threading.Thread | None = None
        self._nothing = False
        self.levels: deque[tuple[float, dict[str, float]]] = deque(maxlen=200)  # 10 s: how loud each real microphone is, by its name

    def use(self, who: Any) -> None:
        with self._lock:
            self._users.add(who)
            if self._thread is None and np is not None and not self._nothing:
                self._thread = threading.Thread(target=self._run, daemon=True, name="alice-outputs")
                self._thread.start()

    def leave(self, who: Any) -> None:
        with self._lock:
            self._users.discard(who)

    def lines(self) -> list[Line]:
        with self._lock:
            return list(self._lines.values())

    def _run(self) -> None:
        while True:
            try:
                self._listen()
            except pc_sound.NoSound:
                self._nothing = True  # not on this computer: nobody needs to try again
            except Exception:  # noqa: BLE001 - a driver, a device that went away: the microphone's sound goes on as it is
                pass
            with self._lock:
                self._lines = {}
                if self._nothing or not self._users:
                    self._thread = None
                    return
            time.sleep(self.AGAIN)

    def _listen(self) -> None:
        source, looked, levels = self._opener(), -1e9, 0.0
        try:
            while self._users:
                now = self.clock()
                if now - looked > getattr(source, "AGAIN", self.AGAIN):
                    looked = now
                    names = source.look()
                    with self._lock:
                        self._lines = {k: self._lines.get(k) or Line(k) for k in names}
                for line in self.lines():
                    line.put(source.pieces(line.key), self.clock())
                if now - levels > self.LEVELS:
                    levels = now
                    self.levels.append((now, source.levels()))
                time.sleep(self.EVERY)
        finally:
            source.close()


OUTPUTS = Outputs()


# ---------------------------------------------------------------------------------------------- one output in the microphone
class Copy:
    """Where in the microphone's sound the sound of one output is, sample by sample."""

    def __init__(self, line: Line, offset: float):
        self.line = line
        self.at = offset  # the count of the output's sample for the next one of the microphone, less the microphone's count
        self.ppm = 0.0  # how much that grows with each sample
        self._p = np.diag([0.25, 4e-8])  # how unsure both are
        self.share = 0.0  # of the microphone's sound, when it was found
        self.found = 0
        self.again: list[float] = []  # where else what is left of the sound was found in this output, in samples
        self.asked = 0  # how often it was compared with the other outputs
        self.apart = 0  # how often what else there was turned out to be this too, only elsewhere: the echo of a room
        self.looked = 0.0
        self.began = line.began
        self.whole = 0.0  # s in which the microphone had nothing but this
        self.moved = 0  # samples from its place to where it seemed to jump, with no gap in the output
        self.lost = 0.0  # s in which nothing was left while a real microphone heard somebody
        self.little = 0.0  # ...or next to nothing, now and then
        self.more = 0.0  # s in which it had something else too
        self.enough = 0.0  # when that was enough
        self.idle = 0.0  # s in which it explained nothing
        self.says = 0  # how often what else there was had nothing to do with this, against how often it had
        self.asking = 0.0  # s that somebody has spoken without an answer to that
        self.own = 0.0  # s in which somebody spoke into a real microphone, and it had all of it
        self.voice = 0.0  # how loud that was, as a power
        self.plays = 0.0  # s without a break in which it had something else than silence while nobody spoke
        self.waits = False  # for the user's first words, to see whether they are in this output too
        self.x = np.zeros(0)
        self.part = 0.0  # its power in the last stretch

    def sound(self, a: int, n: int) -> Any:
        """The output's sound at the microphone's samples a - TAPS + BEFORE ... a + n + BEFORE - 1."""
        t = np.arange(-(TAPS - BEFORE), n + BEFORE)
        p = a + t + self.at + self.ppm * t
        first = int(p[0]) - HALF
        have = self.line.get(first, int(p[-1]) - first + HALF + 2)
        i = np.floor(p).astype("int64")
        d = np.arange(1 - HALF, HALF + 1)
        between = d - (p - i)[:, None]
        take = np.sinc(between) * np.cos(np.pi * between / (2 * HALF + 1)) ** 2
        return (have[(i - first)[:, None] + d] * take).sum(axis=1)

    def follow(self, error: Any, copy: Any) -> None:
        """Did it come a little earlier or later than thought? Both clocks are steady, so this is learned once and kept."""
        n = len(error)
        slope = np.gradient(copy)
        power = float(slope @ slope)
        if power < 1e-7 * n:
            return
        late, unsure = float(error @ slope) / power, max(3 * _power(error) / power, 1e-8)
        step = np.array([[1.0, n], [0.0, 1.0]])
        p = step @ self._p @ step.T + np.diag([1e-6, 4e-12 * n / RATE])
        gain = p[:, 0] / (p[0, 0] + unsure)
        self._p = p - np.outer(gain, p[0])
        self.at += float(gain[0]) * late
        self.ppm = min(5e-4, max(-5e-4, self.ppm + float(gain[1]) * late))


def _products(a: Any, b: Any, n: int) -> Any:
    """What `rows(a).T @ rows(b)` is, for the `n` stretches of TAPS samples that begin one after the other. By running sums: the
    threads that numpy would start for that product would take the processor from a game."""
    size = n + TAPS - 1
    beside = np.lib.stride_tricks.sliding_window_view(np.concatenate([np.zeros(TAPS - 1), b, np.zeros(TAPS - 1)]), size)
    sums = np.zeros((2 * TAPS - 1, size + 1))
    np.cumsum(a * beside, axis=1, out=sums[:, 1:])
    i, j = np.indices((TAPS, TAPS))
    return sums[j - i + TAPS - 1, i + n] - sums[j - i + TAPS - 1, i]


def _solve(r: Any, b: Any) -> Any:
    """`np.linalg.solve(r, b)`, one output after the other: a larger piece than TAPS starts those threads as well."""
    n = len(b) // TAPS
    part = [slice(i * TAPS, (i + 1) * TAPS) for i in range(n)]
    r, b, done = r.copy(), b.copy(), {}
    for i in range(n):
        for j in range(i + 1, n):
            done[i, j] = np.linalg.solve(r[part[i], part[i]], r[part[i], part[j]])
        for k in range(i + 1, n):
            b[part[k]] -= done[i, k].T @ b[part[i]]
            for j in range(i + 1, n):
                r[part[k], part[j]] -= r[part[k], part[i]] @ done[i, j]
    h = np.zeros(len(b))
    for i in reversed(range(n)):
        h[part[i]] = np.linalg.solve(r[part[i], part[i]], b[part[i]]) - sum(done[i, j] @ h[part[j]] for j in range(i + 1, n))
    return h


class Filter:
    """Turns the outputs into their copies: least squares over the last seconds, all outputs together.

    A stretch in which the user speaks says little about the copy and counts little. Beside it a quick one looks at the last
    third of a second only; it takes over when somebody moved a volume slider."""

    LONG, QUICK = 3.0, 0.3  # s

    def __init__(self, copies: list[Copy]):
        self.copies = copies
        self.n = 0
        size = TAPS * len(copies)
        self._long = (np.zeros((size, size)), np.zeros(size), np.zeros(size))
        self._quick = (np.zeros((size, size)), np.zeros(size), np.zeros(size))
        self._wrong = np.zeros(2)  # how wrong each was of late, before it had seen the sound
        self.turned = False  # the quick one has just taken over
        # Of the last stretch, as powers: the sound, what of it was no copy, and that as it was foreseen; the copies in it
        self.loud = self.rest = self.foreseen = self.copied = 0.0

    @staticmethod
    def _learn(was: Any, xx: Any, xy: Any, keep: float, weight: float) -> Any:
        r, b = keep * was[0] + weight * xx, keep * was[1] + weight * xy
        flat = np.diag(r).reshape(-1, TAPS).mean(axis=1)
        ridge = np.repeat(1e-5 * flat + 1e-6 * flat.max() + 1e-12, TAPS)
        # What the sound says nothing about stays as it was: an output that is silent for a minute is still known after it
        return r, b, _solve(r + np.diag(ridge), b + ridge * was[2])

    def take_out(self, mic: Any, a: int) -> Any:
        """`mic`: the microphone's sound from its sample a - 1 on. What of it from `a` on is no copy."""
        n = len(mic) - 1
        for c in self.copies:
            c.x = c.sound(a, n)
        x = [_white(c.x) for c in self.copies]
        y = _white(mic)
        self.loud = loud = _power(y) + 1e-12
        each = [self._copy(v, self._long[2], i) for i, v in enumerate(x)]
        for c, copy in zip(self.copies, each):
            c.part = _power(copy)
        self.copied = max((c.part for c in self.copies), default=0.0)
        e, quick = y - sum(each), y - self._all(x, self._quick[2])
        wrong = np.array([_power(e), _power(quick)])
        self.foreseen = float(wrong.min())
        self._wrong = 0.7 * self._wrong + 0.3 * wrong
        self.turned = self.n > RATE // 4 and bool(self._wrong[1] < 0.4 * self._wrong[0])
        if self.n > RATE // 4:
            if self.turned:
                self._long = self._quick
                self._wrong[0] = self._wrong[1]
                e, each = quick, [self._copy(v, self._long[2], i) for i, v in enumerate(x)]
            for c, copy in zip(self.copies, each):
                c.follow(e, copy)
        size = TAPS * len(x)
        xx = np.zeros((size, size))
        for i, j in [(i, j) for i in range(len(x)) for j in range(len(x)) if i <= j]:
            part = _products(x[i], x[j], n)
            xx[i * TAPS:(i + 1) * TAPS, j * TAPS:(j + 1) * TAPS] = part
            xx[j * TAPS:(j + 1) * TAPS, i * TAPS:(i + 1) * TAPS] = part.T
        xy = np.concatenate([np.correlate(v, y, "valid") for v in x])
        h = self._long[2]
        for _ in range(2):
            weight = 1 / (1e-5 * loud + 1e-9 + _power(e))
            new = self._learn(self._long, xx, xy, float(np.exp(-n / RATE / self.LONG)), weight)
            h = new[2]
            e = y - self._all(x, h)
        self._long = new
        self._quick = self._learn(self._quick, xx, xy, float(np.exp(-n / RATE / self.QUICK)), 1.0)
        self.n += n
        for c in self.copies:
            c.at += c.ppm * n
        self.rest = _power(e)
        # Never more sound than came in: while a slider moves the last filter is wrong for a moment
        return mic[1:] - self._all([c.x[1:] for c in self.copies], h) if self.rest < loud else mic[1:].copy()

    @staticmethod
    def _copy(x: Any, h: Any, i: int) -> Any:
        return np.correlate(x, h[i * TAPS:(i + 1) * TAPS], "valid")

    def _all(self, x: list[Any], h: Any) -> Any:
        return sum(self._copy(v, h, i) for i, v in enumerate(x))

    def known(self) -> Any:
        return self._long[2]

    def without(self, mic: Any, h: Any) -> Any:
        """The last stretch without the copies as the filter `h` makes them."""
        return mic[1:] - self._all([c.x[1:] for c in self.copies], h)

    def state(self) -> Any:
        return (self._long, self._quick, self._wrong.copy(), self.n, [(c.at, c.ppm, c._p) for c in self.copies])

    def back(self, state: Any) -> None:
        self._long, self._quick, self._wrong, self.n, each = state
        for c, was in zip(self.copies, each):
            c.at, c.ppm, c._p = was

    def only(self, *copies: Copy) -> Filter:
        """What it knows about these alone."""
        f = Filter(list(copies))
        at = np.array([TAPS * i + k for i, c in enumerate(self.copies) if c in copies for k in range(TAPS)], dtype="int64")
        f._long, f._quick = [(r[np.ix_(at, at)], b[at], h[at]) for r, b, h in (self._long, self._quick)]
        f.n, f._wrong = self.n, self._wrong.copy()
        return f

    def also(self, other: Filter) -> Filter:
        """Both together."""
        f, n = Filter([*self.copies, *other.copies]), TAPS * len(self.copies)
        for (r, b, h), mine, others in ((f._long, self._long, other._long), (f._quick, self._quick, other._quick)):
            r[:n, :n], r[n:, n:] = mine[0], others[0]
            b[:n], b[n:], h[:n], h[n:] = mine[1], others[1], mine[2], others[2]
        f.n, f._wrong = max(self.n, other.n), np.maximum(self._wrong, other._wrong)
        return f

    def lost(self) -> bool:
        """The copy isn't where it was: taking it out would add it a second time."""
        return self.n > RATE // 4 and self.copied > max(0.2 * self.loud, LOUD / 10) and self.foreseen > self.loud


def find(heard: Any, played: Any) -> tuple[int, float, float]:
    """At which sample of `played` (the longer one) does `heard` fit best? (where, how well 0..1, how well it fits anywhere)"""
    n = 1 << (len(heard) + len(played) - 1).bit_length()
    m, x = _white(heard), _white(played)
    fits = np.fft.irfft(np.fft.rfft(x, n) * np.conj(np.fft.rfft(m, n)), n)[:len(x) - len(m) + 1]
    total = np.concatenate([[0.0], np.cumsum(x * x)])
    power = total[len(m):] - total[:-len(m)]
    fits = np.abs(fits) / np.sqrt(np.maximum(power, 1e-7 * len(m)) * max(float(m @ m), 1e-12))
    k = int(fits.argmax())
    return k, float(fits[k]), float(np.median(fits))


# ---------------------------------------------------------------------------------------------- the microphone
# (microphone, output), learned once for as long as ALICE runs:
_free: dict[tuple[str, str], bool] = {}  # is the output free of the user's voice?
_doubt: set[tuple[str, str]] = set()  # it seemed to be, and then took their words away: only something it hasn't proves it now
_there: set[tuple[str, str]] = set()  # its sound is in the microphone's as a true copy
_mine: set[tuple[str, str]] = set()  # it plays the user's own microphone: what it has while nobody speaks is mostly their room or keyboard
_maybe: set[tuple[str, str]] = set()  # free as far as one can tell while nobody has spoken: taken out only until somebody does
_own: dict[str, float] = {}  # microphones that hear nothing of it, and until when nobody needs to look again


def _together(a: Any, b: Any) -> float:
    """Do two sounds go up and down together? By their loudness, up to 0.2 s apart; 1 = always."""
    a, b = np.log10(a + 1e-3), np.log10(b + 1e-3)
    if min(a.std(), b.std()) < 1e-6:
        return 0.0
    return max(float(np.corrcoef(a[4:-4], np.roll(b, s)[4:-4])[0, 1]) for s in range(-4, 5))


class MixedIn:
    """One microphone's sound without what the computer plays. `clean` takes 16-bit mono at 16 kHz, piece by piece.

    `plain`: the sound comes as it is. The browser's cleaning bends a copy, so nothing can be taken out behind it.
    `tell`: "plain" (it seems to be such an input: open it again without that cleaning), "room" (it wasn't, it is a microphone
    that hears the speakers: the cleaning is better), "mixed" (there is a copy, and it is taken out from now on), "unsure" (there
    is one, and it may be the user's own voice as well; or they speak, and nothing of it is in here)."""

    PAST = 3 * RATE // 2  # of the microphone's sound that is kept
    PIECE = 1024  # samples taken at a time
    SEEN, KNOWN = RATE // 2, RATE // 5  # samples in which an output is looked for; one that was found before, over this microphone
    REACH = 2 * RATE  # ...and how much earlier it may have been played
    AGAIN = 0.2  # s between two looks for an output, more after many that found nothing
    ENOUGH, REST = 24, 600.0  # looks that found nothing while something played: an ordinary microphone, left alone for so many s
    HOLD = 0.3  # s that the sound may wait here while a copy is looked for, and only when there is a reason to
    COMES = 0.08  # s that it waits for what was played to arrive here
    FITS = 0.12  # how well it must fit to be tried
    SHARE = 0.05  # how much of the sound it must explain, in a part that it has not seen
    BENT = 0.7  # ...to take it for a copy that the browser's cleaning bent; a microphone close to the speakers has less, mostly
    ALONE = 0.03  # with less than this left there was nothing but the copy
    TRUE = 0.1  # s of that after which it is a true copy
    ELSE = 0.12  # ...which goes along with the output less than this, sooner or later as well: two sounds that have nothing in common
    ROOM = 8  # times that it did go along, and there never was a true copy: a microphone in a room
    # ...and so it is when more than this was always left, and that goes along with the output again and again: walls. With a
    # noisy microphone in the mixer, or something that isn't the computer's, as much is left and it doesn't
    AIR, ECHOES = 0.12, 0.2
    ASIDE = 5.0  # s after which a copy that seemed to jump is given up
    LOST = 0.4  # s of the user's voice in a real microphone, and nothing of it left here: then it was taken out
    PROOF = 0.15  # s of something else beside a loud copy: then the user's voice isn't in it
    IDLE = 1.5  # s in which a copy that isn't sure yet explained nothing of the sound
    LATER = 0.3  # ...and so much later, for the user's voice may come into the output only then
    ANSWER = 2.0  # s of speech after which it should be known whether it is in the output too; if not, the user is told
    OWN = 0.6  # s of the user's words, all of them in the output as well: it plays their microphone (a mixer's monitor)
    PLAYS = 5.0  # ...and so many s of something else in it, without a break: music
    SURE = 3.0  # s with nothing but the copy after which the user is told that it can't be told apart
    SOFTER = 0.2  # what is left where nobody speaks is made this much quieter: a limiter leaves a trace of the copy
    FIRST = 0.002  # s: an output that has the sound of another one this much later got it from there

    def __init__(self, name: str = "", plain: bool = True, tell: Callable[[str], None] = lambda what: None,
                 log: Callable[[str], None] = lambda s: None, outputs: Any = None):
        self.name, self.plain, self._tell, self._log = name, plain, tell, log
        self.outputs = outputs if outputs is not None else OUTPUTS
        self.took = 0.0  # s of sound that something was taken out of
        self.waited = 0.0  # s, the longest that any of it waited here
        self._told: set[str] = set()
        self._over = False
        if np is None:
            return
        self._mic = np.zeros(1)
        self._rest = np.zeros(1)  # the same without the copies, up to `_out`
        self._from = 0  # the count of the first sample of both
        self._out = 1  # up to where it has gone on
        self._given = 1  # ...and had when the last piece came
        self._since = 0.0  # when the first of the samples that wait came
        self._main = Filter([])
        self._trial = Filter([])  # copies of outputs that may carry the user's voice
        self._asides: list[tuple[Filter, Filter, float]] = []  # copies that seemed to jump: from here, to there, since when
        self._left = np.zeros(1)  # what that leaves of `_rest`
        self._kept: Any = None  # the trial's filter as it was while nothing but the copies was there...
        self._stuck = 0.0  # s for which the trial's copies haven't been where they were
        self._off = 0.0  # ...and for how many s another one has explained all of it since then
        self._agree: dict[tuple[str, str], tuple[float, int]] = {}  # two outputs: how much later the one is, how often it was so
        self._tries: dict[str, tuple[int, float]] = {}  # (how often it was looked for, when again)
        self._compared = 0.0
        self._bent = 0
        self._leaves: deque[float] = deque(maxlen=150)  # how much was left of late, while something played
        self._soft = 1.0
        self._still = LOUD  # what is left, as a power, while nobody speaks: the noise of the microphone
        self._echoes: list[float] = []  # how much what was left went along with the output, twice a second
        self._echo_at = self._guarded = 0.0
        self._walls: dict[str, int] = {}  # how often an output that never was a true copy was found at two places
        self._resting = True
        self._rest_over()

    def _rest_over(self) -> None:
        if self._resting and self.outputs.clock() >= _own.get(self.name, 0.0):
            self._resting = False
            self.outputs.use(self)

    def _alone(self, now: float) -> None:
        """Nothing of the computer is in it: nobody listens to the outputs for that, for a while."""
        _own[self.name] = now + self.REST
        self._resting = True
        self._tries.clear()
        self.outputs.leave(self)

    def close(self) -> None:
        self._over = True
        if np is not None:
            self.outputs.leave(self)

    def _say(self, what: str) -> None:
        if what not in self._told:
            self._told.add(what)
            self._log({
                "plain": "the computer's own sound is in it, bent by the browser's cleaning; it is opened again without that",
                "mixed": "the computer's own sound is in it and is taken out",
                "unsure": "nothing but the computer's own sound is in it so far, and that may have the user's voice in it too: "
                          "nothing is taken out",
                "room": "it hears the computer through the air; it is opened again with the browser's cleaning",
            }[what])
            self._tell(what)

    def better(self) -> str:
        """The name of a real microphone that is in use, by the mixer mostly. "" = none is known."""
        levels = tuple(self.outputs.levels) if np is not None else ()
        loudest: dict[str, float] = {}
        for _, each in levels:
            for name, v in each.items():
                loudest[name] = max(v, loudest.get(name, 0.0))
        good = [(v, name) for name, v in loudest.items() if not self._is_me(name) and v > 1e-4]
        return max(good)[1] if good else ""

    # ------------------------------------------------------------------ piece by piece
    @property
    def _end(self) -> int:
        return self._from + len(self._mic)

    def clean(self, pcm: bytes, last: bool = False) -> bytes:
        """The sound that can go on now: mostly this piece, now and then nothing yet and then more. `last`: all there is."""
        if np is None or self._over:
            return pcm
        try:
            return self._clean(pcm, last)
        except Exception as e:  # noqa: BLE001 - the microphone goes on as it is, and nothing that waited here is lost
            self._log(f"the computer's own sound can't be taken out ({type(e).__name__}: {e})")
            waits = self._mic[self._given - self._from:]
            self.close()
            return (waits * 32768).astype("<i2").tobytes()

    def _clean(self, pcm: bytes, last: bool) -> bytes:
        if self._resting and self._out == self._end:
            self._rest_over()
            if self._resting:
                return pcm
        now = self.outputs.clock()
        self._given = self._out
        if self._out == self._end:
            self._since = now
        self._mic = np.concatenate([self._mic, np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2") / 32768])
        lines = {line.key: line for line in self.outputs.lines()}
        self._forget(lines)
        waits = now - self._since
        hold = False
        if lines:
            hold = self._look(lines, now) and waits < self.HOLD and not last
        first = self._out
        while self._out < self._end and not hold:
            n = min(self.PIECE, self._end - self._out)
            if not last and waits < self.COMES and not self._arrived(self._out + n):
                break
            if not self._take(n, now, waits < self.HOLD and not last):
                break
        if self._out > first:
            self.waited = max(self.waited, waits)
            self._since = now
        a, b = first - self._from, self._out - self._from
        out = (np.clip(np.rint(self._rest[a:b] * 32768), -32768, 32767)).astype("<i2").tobytes()
        old = min(len(self._mic) - self.PAST, self._out - 1 - self._from)
        if old > 0:
            self._mic, self._rest, self._from = self._mic[old:], self._rest[old:], self._from + old
            self._left = self._left[-self.PAST:]
        self._judge(lines, now)
        return out

    def _forget(self, lines: dict[str, Line]) -> None:
        """An output was unplugged or turned off."""
        self._asides = [x for x in self._asides if lines.get(x[0].copies[0].line.key) is x[0].copies[0].line]
        gone = [c for c in self._main.copies if lines.get(c.line.key) is not c.line]
        if gone:
            self._main = Filter([c for c in self._main.copies if c not in gone])
            self._again(self._main, self._mic)
        if any(lines.get(c.line.key) is not c.line for c in self._trial.copies):
            self._try([c for c in self._trial.copies if lines.get(c.line.key) is c.line])

    def _try(self, copies: list[Copy]) -> None:
        self._trial, self._kept = Filter(copies), None
        self._again(self._trial, self._rest_and_mic())

    def _arrived(self, end: int) -> bool:
        return all(c.line.known() >= end + BEFORE + c.at + HALF + 2 for c in (*self._main.copies, *self._trial.copies))

    def _take(self, n: int, now: float, may_wait: bool) -> bool:
        """The next `n` samples without the copies. False: more of the sound is needed first."""
        a = self._out - self._from
        mic = self._mic[a - 1:a + n]
        rest = mic[1:]
        if self._somebody_speaks(now):
            self._ask([c for c in self._main.copies if (self.name, c.line.key) in _maybe], now)
        main = self._main
        if main.copies and all(now - c.line.sounded > 2.0 for c in main.copies):
            for c in main.copies:
                c.at += c.ppm * n
        elif main.copies:
            for c in main.copies:
                some = min(int(self._out + n + c.at) - c.line.began, RATE // 4)
                if c.began != c.line.began and RATE // 20 < some < a + n:  # it plays again after a gap
                    sound = self._mic[a + n - some:a + n]
                    if self._place(c, sound, self._out + n - some) is not None or some == RATE // 4:
                        c.began = c.line.began
            before = main.state()
            rest = main.take_out(mic, self._out)
            if main.lost():
                main.back(before)
                if self._found_again(main.copies, self._mic[a - 1:], self._out - 1, may_wait) is None:
                    return False
                for c in [c for c in main.copies if c.moved]:
                    if c.whole < self.TRUE and not c.waits:  # it wasn't sure where it is yet: looked for again
                        self._tries.pop(c.line.key, None)
                        main = self._main = main.only(*[x for x in main.copies if x is not c])
                        continue
                    here, there = main.only(c), main.only(c)
                    here.copies = [copy.copy(c)]
                    here.copies[0].at -= c.moved
                    self._asides.append((here, there, now))
                    main = self._main = main.only(*[x for x in main.copies if x is not c])
                rest = main.take_out(mic, self._out) if main.copies else mic[1:]
            if main.copies and main.copied > LOUD / 10:
                self.took += n / RATE
                rest = self._softer(rest, main.rest / main.loud)
                speaks = self._somebody_speaks(now)
                for c in main.copies:
                    if c.part < 0.1 * main.copied:
                        continue
                    if main.rest < self.ALONE * main.loud:
                        c.whole += n / RATE
                        if c.whole > self.TRUE:
                            self._say("mixed")
                    elif main.rest > LOUD / 3:
                        c.more += n / RATE
                    c.lost = 0.0 if main.rest > 4 * self._still else c.lost + n / RATE * speaks
                    c.little = max(0.0, c.little + n / RATE * speaks * (1 if main.rest < self.ALONE * main.loud else -1))
                if not speaks:
                    self._still = 0.9 * self._still + 0.1 * main.rest
        self._rest = np.concatenate([self._rest[:a], rest])
        for aside in tuple(self._asides):
            self._which(aside, n, now)
        self._out += n
        if self._trial.copies and not all(now - c.line.sounded > 2.0 for c in self._trial.copies):
            all_of_it = self._test(self._rest[a - 1:a + n], self._out - n)
            speaks, loud = self._somebody_speaks(now), self._trial.loud
            for c in self._trial.copies:
                own = speaks and all_of_it and c.part > 0.1 * loud
                c.asking += n / RATE * (speaks and c.waits)
                c.own += n / RATE * own
                c.voice = max(0.999 * c.voice, loud) if own else c.voice
                c.plays = max(0.0, c.plays + n / RATE * (1 if all_of_it and not speaks and loud > c.voice / 300 else -1))
        return True

    def _ask(self, copies: list[Copy], now: float) -> None:
        """Somebody speaks for the first time: is that in these outputs too? All of the sound comes through until it is known."""
        if not copies:
            return
        self._trial = self._trial.also(self._main.only(*copies))
        self._kept = self._trial.known()
        self._main = self._main.only(*[c for c in self._main.copies if c not in copies])
        for c in copies:
            _free.pop((self.name, c.line.key), None)
            _maybe.discard((self.name, c.line.key))
            c.whole, c.more, c.enough, c.waits = 0.0, 0.0, now, True

    def _which(self, aside: tuple[Filter, Filter, float], n: int, now: float) -> None:
        """A copy seemed to jump from here to there. Either the microphone skipped a moment, or the user's voice is in that
        output as well, at another place than the music. Until one of the two is right all of the sound comes through."""
        here, there, since = aside
        a, noise = self._out - self._from, min(self._still, 10 * LOUD)
        right = []
        was = here.state()
        for f in (here, there):
            f.take_out(self._rest[a - 1:a + n], self._out)
            some = min(f.loud, f.copied) > max(4 * noise, LOUD)
            right.append(some and f.foreseen < max(self.ALONE * f.loud, 2 * noise))
        here.back(was)  # from a voice at another place it would learn nonsense
        here.copies[0].at += here.copies[0].ppm * n
        if right[0] or now - since > self.ASIDE:
            self._asides.remove(aside)
            self._give_up(here.copies[0])
        elif right[1] and not self._somebody_speaks(now):
            self._asides.remove(aside)
            self._main = self._main.also(there)

    def _test(self, sound: Any, a: int) -> bool:
        """Takes the outputs that aren't sure yet out of `sound`, only to see what is left. True: nothing is."""
        f, n = self._trial, len(sound) - 1
        was = f.state()
        left = f.take_out(sound, a)
        self._stuck = self._stuck + n / RATE if f.lost() else 0.0
        if self._kept is not None and 0 < self._stuck < 1.0:
            # Most likely the user's voice, elsewhere in an output than the music. Nothing is learned from that
            f.back(was)
            for c in f.copies:
                c.at += c.ppm * n
        elif f.lost():
            f.back(was)
            if self._found_again(f.copies, sound, a - 1, False):
                left = f.take_out(sound, a)
            else:  # looked for from the beginning
                for c in f.copies:
                    self._tries.pop(c.line.key, None)
                self._try([c for c in f.copies if c.part < 0.3 * f.copied])
                return False
        # With the user's voice in the output as well the filter soon learns to take that out. The one from before doesn't
        if self._kept is not None:
            left = f.without(sound, self._kept)
        self._left = np.concatenate([self._left, left])
        if f.loud < LOUD / 10 or f.n < RATE // 2:
            return False
        alone = f.rest < self.ALONE * f.loud
        self._off = self._off + n / RATE if alone else 0.0
        if alone and (self._kept is None or _power(_white(left)) < self.ALONE * f.loud or self._off > self.SURE):
            self._kept = f.known()
        rest = f.rest if self._kept is None else _power(_white(left))
        more = (self._kept is not None or f.foreseen < 0.95 * f.loud) and rest > max(0.1 * f.loud, LOUD / 3)
        nothing = self._kept is None and f.foreseen > 0.95 * f.loud
        for c in f.copies:
            c.idle = max(0.0, c.idle + n / RATE * (1 if nothing else -2))
            if c.part > 0.1 * f.loud:
                c.whole += n / RATE if alone else 0.0
                # As loud as before no more: a slider, or the user's voice in this output, louder or softer than the music
                c.more = 0.0 if f.turned else c.more + n / RATE * more
        if any(c.idle > self.IDLE for c in f.copies):  # found at a place where it isn't: again from the beginning
            self._try([c for c in f.copies if c.idle <= self.IDLE])
        return alone

    def _softer(self, rest: Any, left: float) -> Any:
        """A limiter or a compressor in the mixer leaves a little of the copy, and a voice in a call can be understood in it.
        So what is left is quieter while it is as little as when nobody spoke. Never silent: a soft first sound stays."""
        self._leaves.append(left)
        soft = self.SOFTER if left < 4 * min(self._least(), 0.02) else 1.0
        ramp = np.full(len(rest), soft)
        k = min(len(rest), 80 if soft > self._soft else 480)
        ramp[:k] = np.linspace(self._soft, soft, k)
        self._soft = soft
        return rest * ramp

    def _least(self) -> float:
        return sorted(self._leaves)[len(self._leaves) // 6]

    # ------------------------------------------------------------------ where is it?
    def _found_again(self, copies: list[Copy], sound: Any, a: int, may_wait: bool) -> bool | None:
        """After a gap a copy comes a little earlier or later than before. `sound` begins at the microphone's sample `a`.
        None: it can't be said yet."""
        if len(sound) < RATE // 12 and may_wait:
            return None
        for c in copies:
            c.moved = 0
        return any([self._place(c, sound, a) for c in copies])

    def _place(self, c: Copy, sound: Any, a: int) -> bool | None:
        """Where is the copy in `sound`, close to where it was? True: somewhere else, and that is known now. None: can't be told."""
        near = RATE // 30
        start = int(np.floor(a + c.at)) - near
        played = c.line.get(start, len(sound) + 2 * near)
        if _power(played) < LOUD:
            return None
        k, fits, anywhere = find(sound, played)
        if fits < max(2 * self.FITS, 4 * anywhere):
            return None
        if abs(k - near) < 2:
            return False  # `follow` does the rest
        c.moved = k - near if c.began == c.line.began else 0
        c.at += k - near
        c._p = np.diag([0.25, c._p[1, 1]])
        return True

    def _look(self, lines: dict[str, Line], now: float) -> bool:
        """Looks for the outputs that sound now and weren't found yet, one at a time. True: worth waiting for."""
        has = {c.line.key for f in (self._main, self._trial, *(x[0] for x in self._asides)) for c in f.copies}
        for key, line in lines.items():
            free = _free.get((self.name, key))
            sure = bool(free) and (self.name, key) in _there
            tried, again = self._tries.get(key, (0, 0.0))
            if key in has or free is False or now < again or now - line.sounded > 1.0:
                continue
            seen = self.KNOWN if sure else self.SEEN
            if self._end - self._from <= seen:
                return sure  # the first moments of the microphone
            tried += 1
            if tried > self.ENOUGH and not has and not self._made_up():
                self._alone(now)
                return False
            self._tries[key] = (tried, now + (0.06 if sure and tried < 6 else self.AGAIN if tried < 15 else 2.0 if tried < 40 else 6.0))
            c = self._found(line, seen, now)
            if c is None:
                return sure and tried < 6
            if not self.plain:
                self._bent += c.share > self.BENT
                if self._bent > 1:
                    self._say("plain")
                return False
            if sure:
                self._use([c])
            else:
                self._try([*self._trial.copies, c])
            return False
        return False

    def _rest_and_mic(self) -> Any:
        return np.concatenate([self._rest, self._mic[len(self._rest):]])

    def _found(self, line: Line, seen: int, now: float) -> Copy | None:
        sound = self._rest_and_mic()[-seen:]
        if _power(sound) < LOUD:
            return None
        start = line.count(now) - self.REACH - seen
        played = line.get(start, self.REACH + seen)
        if _power(played[-self.REACH // 2:]) < LOUD:
            return None
        k, fits, anywhere = find(sound, played)
        if fits < max(self.FITS, 5 * anywhere):
            return None
        c = Copy(line, start + k - (self._end - seen))
        # It must foretell a part of the sound that it has not seen
        f, step, loud, rest = Filter([c]), seen // 8, 0.0, 0.0
        for i in range(8):
            at = self._end - seen + 1 + i * step
            n = min(step, self._end - at)
            f.take_out(sound[1 + i * step - 1:1 + i * step + n], at)
            if i >= 5:
                loud, rest = loud + f.loud, rest + f.foreseen
        c.share = 1 - rest / loud
        if c.share < self.SHARE:
            return None
        c.at -= c.ppm * (self._end - self._out)
        return c

    def _again(self, f: Filter, sound: Any) -> None:
        """Lets a new filter learn from the sound that is still here, up to where it has gone on."""
        if not f.copies:
            return
        n = min(self._out - 1 - self._from, RATE)
        for c in f.copies:
            c.at -= c.ppm * n
        a = self._out - n - self._from
        while a < self._out - self._from:
            k = min(self.PIECE, self._out - self._from - a)
            f.take_out(sound[a - 1:a + k], a + self._from)
            a += k

    def _use(self, copies: list[Copy]) -> None:
        self._main = Filter([*self._main.copies, *copies])
        self._again(self._main, self._mic)

    # ------------------------------------------------------------------ may the user's own voice be in it?
    def _judge(self, lines: dict[str, Line], now: float) -> None:
        turn = now - self._compared > self.AGAIN  # looking at other outputs takes some milliseconds: one at a time
        asked = min((c for c in self._trial.copies if (self.name, c.line.key) not in _free), key=lambda c: c.looked, default=None)
        if self._main.copies:
            self._guard(now)
        wrong = [c for c in self._main.copies if _free.get((self.name, c.line.key)) is False]
        if wrong:  # known only since then: the user's voice is in it
            self._main = Filter([c for c in self._main.copies if c not in wrong])
            self._again(self._main, self._mic)
        for c in self._main.copies:
            if c.little > self.LOST:  # is it as loud as the user, word by word?
                c.little = 0.0
                if self._quiet_elsewhere(c.line, now) is False:
                    c.lost = self.LOST + 1
        for c in [c for c in self._main.copies if c.lost > self.LOST]:
            self._give_up(c)
        alone = sum(now - line.sounded < 1.0 for line in lines.values()) < 2
        good, bad = [], []
        for c in self._trial.copies:
            me = (self.name, c.line.key)
            if c.more <= self.PROOF:
                c.enough = now
            elif now - c.enough > self.LATER:
                other = self._is_else(c)
                if other and (c.waits or me in _doubt) and self._quiet_elsewhere(c.line, now) is False:
                    other, c.more = None, 0.0
                if other is False:
                    c.apart += 1
                    c.more, c.says = 0.0, c.says - 2
                elif other is None:
                    pass
                elif c.says < 0:  # it was not so before: once isn't enough then
                    c.more, c.says = 0.0, c.says + 1
                elif alone or c.asked > 3:  # else first: does it have its sound from another output?
                    _there.add(me)
                    _free.setdefault(me, True)
            if c.whole > self.TRUE:
                _there.add(me)
            if c.own > self.OWN and me not in _mine and max(self._along(c.line, now), default=0.0) > 0.6:
                _mine.add(me)
                _doubt.add(me)
                self._log("an output plays the user's own microphone: it isn't taken out")
            free = _free.get(me)
            if free is None and turn and c is asked:
                self._compared = c.looked = now
                c.asked += 1
                free = self._from_another(c.line, lines, now)
                if free is None and c.whole > 0.5 and me not in _doubt:
                    free = self._quiet_elsewhere(c.line, now)
                    if free:
                        _maybe.add(me)
                    if free is False:  # the user who hears themself, or a microphone that hears the speakers: no proof, and no news
                        free, c.whole = None, 0.0
                if free is not None:
                    _free[me] = free
            if free is False:
                bad.append(c)
            elif free and me in _there:
                good.append(c)
            elif c.apart >= self.ROOM // (1 + 3 * self._walls.get(c.line.key, 0)) and me not in _there:
                bad.append(c)
                self._in_a_room(c, now)
            elif c.plays > self.PLAYS if me in _mine else c.asking > self.ANSWER or c.whole > self.SURE * (2 if self._others() else 1):  # with others in use it is a matter of time
                self._say("unsure")
        if good or bad:
            if good:
                self._use(good)
            self._try([c for c in self._trial.copies if c not in good and c not in bad])
        if self._main.copies and self._in_the_air(now):
            room, self._main = self._main.copies, Filter([])
            for c in room:
                self._in_a_room(c, now)
            self._leaves.clear()
        if now - self._compared > 2.0 and self._main.copies:  # still so? Somebody may have changed the mixer
            self._compared = now
            c = min(self._main.copies, key=lambda c: c.looked)
            c.looked = now
            free = self._from_another(c.line, lines, now)
            if free is False:
                self._log("an output has the user's own voice in it now: it isn't taken out any more")
                _free[self.name, c.line.key] = False
                self._main = Filter([x for x in self._main.copies if x is not c])
                self._again(self._main, self._mic)

    def _in_the_air(self, now: float) -> bool:
        if len(self._leaves) < 2 * RATE // self.PIECE or self._least() < self.AIR or any(c.whole > self.TRUE or c.waits for c in self._main.copies):
            self._echoes = []
        elif now - self._echo_at > 0.5:
            self._echo_at = now
            left, near = self._rest[-self.SEEN:], RATE // 10
            for c in self._main.copies:
                played = c.line.get(int(self._out - len(left) + c.at) - near, len(left) + 2 * near)
                if c.part > 0.1 * self._main.copied > LOUD / 100 and _power(played) > LOUD:
                    self._echoes.append(find(left, played)[1])
        return len(self._echoes) >= 16 and sorted(self._echoes[-24:])[len(self._echoes[-24:]) * 5 // 6] > self.ECHOES

    def _give_up(self, c: Copy) -> None:
        """The user's voice came into this output after it was thought to be free of it."""
        me = (self.name, c.line.key)
        _free.pop(me, None)
        _doubt.add(me)
        self._main = Filter([x for x in self._main.copies if x is not c])
        self._again(self._main, self._mic)
        self._say("unsure")

    def _in_a_room(self, c: Copy, now: float) -> None:
        _there.discard((self.name, c.line.key))
        _free.pop((self.name, c.line.key), None)
        self._tries[c.line.key] = (99, now + self.REST)
        self._say("room")
        if all(x is c for x in (*self._main.copies, *self._trial.copies)):
            self._alone(now)

    def _elsewhere(self, c: Copy, left: Any) -> float:
        """How well what is left (up to `_out`) goes along with the output, at any time close to this (`c.found`)."""
        near = 2 * RATE // 5
        played = c.line.get(int(self._out - len(left) + c.at) - near, len(left) + 2 * near)
        k, fits, _anywhere = find(left, played)
        c.found = k - near
        return fits

    def _is_else(self, c: Copy) -> bool | None:
        """Is what is left really something else? After a gap, or in a room, it is the same sound at another place. So is the
        user's voice in headphones that get it by another way than the music, sooner or later than the mix does."""
        left = self._left[-3 * RATE // 4:]
        return None if len(left) < RATE // 2 or _power(left) < LOUD else self._elsewhere(c, left) < self.ELSE

    def _guard(self, now: float) -> None:
        """While something is taken out and somebody speaks: is their voice in an output too? Then it would lose its words."""
        if now - self._guarded < 0.3 or self._main.rest < max(0.1 * self._main.loud, LOUD):
            return
        self._guarded = now
        for c in self._main.copies:
            if self._elsewhere(c, self._rest[-3 * RATE // 4:]) > self.ELSE and abs(c.found) > TAPS:
                c.again = [k for k in c.again if abs(k - c.found) < 32] + [c.found]
                if len(c.again) > 2 and c.whole < self.TRUE and not c.waits:
                    # Never a true copy: found at a wrong place, beside the user's voice, or it is the walls of a room that answer
                    self._main = Filter([x for x in self._main.copies if x is not c])
                    self._again(self._main, self._mic)
                    self._walls[c.line.key] = self._walls.get(c.line.key, 0) + 1
                    if self._walls[c.line.key] > 1:
                        self._in_a_room(c, now)
                    else:
                        _free.pop((self.name, c.line.key), None)
                        _there.discard((self.name, c.line.key))
                        self._tries.pop(c.line.key, None)
                elif len(c.again) > 2:
                    _free[self.name, c.line.key] = False
                    self._log("an output has the user's own voice in it: it isn't taken out any more")

    def _is_me(self, name: str) -> bool:
        """The browser and the sound library put something before or after the name Windows has for it."""
        return not name or name in self.name

    def _made_up(self) -> bool:
        """An input that is no real microphone: what plays now may be turned down in it, and the next thing not."""
        names = {n for _, each in tuple(self.outputs.levels) for n in each}
        return any(name == self.name for name, _ in _there) or bool(names) and not any(self._is_me(n) for n in names)

    def _others(self) -> bool:
        """Is another microphone in use?"""
        return any(v > 1e-4 for _, each in tuple(self.outputs.levels) for k, v in each.items() if not self._is_me(k))

    def _somebody_speaks(self, now: float) -> bool:
        """Does a real microphone hear somebody, by how loud it is against its own quiet?"""
        levels = tuple(self.outputs.levels)
        lately = [each for t, each in levels if now - 0.25 < t < now - 0.05]
        return any(max(each.get(name, 0.0) for each in lately) > loud for name, loud in self._speech(levels).items()) if lately else False

    def _speech(self, levels: Any) -> dict[str, float]:
        """From which loudness on it is somebody who speaks, for each real microphone."""
        if len(levels) <= 20:
            return {}
        names = {n for _, each in levels for n in each if not self._is_me(n)}
        return {n: max(0.02, 5 * sorted(each.get(n, 0.0) for _, each in levels)[len(levels) // 5]) for n in names}

    def _from_another(self, line: Line, lines: dict[str, Line], now: float) -> bool | None:
        """A mixer plays its mix to the headphones, and the user's voice may be in that. The output that a sound came from has it
        first. False: this one has the sound of another one. True: another one has this and something else besides, and nothing
        came to this one. Two that are just alike, and nothing earlier: both may be such mixes, so that says nothing."""
        seen, near = self.SEEN, RATE // 2
        source: bool | None = None
        for key, other in lines.items():
            if other is line or now - other.sounded > 0.5:
                continue
            end = now - 0.1 - near / RATE
            mine = line.get(line.count(end) - seen, seen)
            its = other.get(other.count(end) - seen - near, seen + 2 * near)
            if min(_power(mine), _power(its)) < LOUD:
                continue
            k, fits, anywhere = find(mine, its)
            if fits < max(2 * self.FITS, 6 * anywhere):
                continue
            later = (near - k) / RATE  # how much later this one has it
            was, often = self._agree.get((line.key, key), (0.0, 0))
            often = often + 1 if abs(was - later) < 2e-3 else 1  # two that play the same notes agree now and then, but not twice alike
            self._agree[line.key, key] = later, often
            if often < 3 or abs(later) < self.FIRST:
                source = source and None
            elif later > 0:
                return False
            else:
                _free[self.name, key] = False
                if self._has_more(its[k:k + seen], mine):
                    source = True
        return source

    @staticmethod
    def _has_more(big: Any, small: Any) -> bool:
        """Is there something else in `big` beside `small`? Both begin at the same sound."""
        line = Line("")
        line.end = RATE
        line._write(small.astype("float32"))
        f, step, loud, rest = Filter([Copy(line, RATE)]), RATE // 16, 0.0, 0.0
        for a in range(1, len(big) - step - BEFORE - HALF, step):
            f.take_out(big[a - 1:a + step], a)
            if a > len(big) // 2:
                loud, rest = loud + f.loud, rest + f.rest
        return rest > 0.1 * loud

    def _quiet_elsewhere(self, line: Line, now: float) -> bool | None:
        """The real microphones of the computer, by how loud they are (nobody listens to them). True: some are on, and none of
        them goes along with this output, so it isn't the user who is heard in it. False: all of them do."""
        along = self._along(line, now)
        if not along:
            return None
        return True if max(along) < 0.35 else False if min(along) > 0.6 else None

    def _along(self, line: Line, now: float) -> list[float]:
        """How well each real microphone that is on goes along with this output, by how loud they are."""
        levels = [x for x in tuple(self.outputs.levels) if now - 4.0 < x[0] < now - 0.1]
        if len(levels) < 30:
            return []
        step = int(0.05 * RATE)
        out = np.array([np.abs(line.get(line.count(t) - 2 * step, 2 * step)).max() for t, _ in levels])
        if out.max() < 0.01:
            return []
        along = []
        for name in {n for _, each in levels for n in each if not self._is_me(n)}:
            its = np.array([each.get(name, 0.0) for _, each in levels])
            if its.max() >= 1e-4 and its.std() > 1e-7:  # else nobody uses it, and it says nothing
                steady = np.log10(its + 1e-4).std() < 0.12  # a voice goes up and down by much more than 2 dB
                along.append(0.0 if steady else _together(out, its))
        return along
