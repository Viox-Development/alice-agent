"""Is it the user, or ALICE's own voice coming back from the speakers (#1635)?

The microphone hears everything ALICE says over speakers, and a speech detector can't tell that from the user. This does:
the players show it what goes out (`played`), and `heard` compares each microphone frame with it. It learns by itself how
long the sound takes to come back and how loud it is in each part of the spectrum. What is louder than that, or shaped
differently, is somebody else. With headphones nothing comes back and every voice counts.

It compares loudness, not the wave itself: the clocks of the two sound devices may drift, the speakers may distort and the
microphone's automatic gain may move without upsetting it. The price is that a user much quieter than ALICE's own echo is
missed. Until it has heard about a second of her voice (`sure`) it says nothing, and the callers do what they did before.

Needs numpy, which the voice packages bring; without it `sure` stays False.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

try:
    import numpy as np
except ImportError:  # pragma: no cover - the voice packages bring it
    np = None  # type: ignore[assignment]

RATE = 16000
FRAME = 480  # samples: 30 ms, the microphone's frame
HOP = 160  # samples: 10 ms, the step of the memory of what was played
STEP = HOP / RATE
BANDS = 16
FLOOR = -80.0  # dB: nothing is quieter
LOUD = -55.0  # dB: ALICE is really speaking in this band


class Echo:
    KEEP = 400  # rows of what was played: 4 s
    LAGS = 90  # rows: the sound may take up to 0.9 s to come back
    ROWS = 130  # microphone frames it learns from: 4 s
    ENOUGH = 30  # frames with ALICE's voice before it says anything
    EVERY = 8  # frames between two looks at what was learned
    SAME = 0.55  # how much the microphone has to follow what is played to call it an echo
    APART = 0.3  # ...and how little to call it something else
    DECAY = 0.71  # per row: what a room keeps of a sound
    MARGIN = 3.0  # dB above the loudest echo of a band before it counts as somebody else
    NEW = 7.0  # dB more than that at first, less the more it has heard
    COUNT = 3  # bands that must say so
    ABOVE = 15.0  # dB over the room's own noise, for a sound that is anybody's
    RISE = 0.15  # dB a frame: how fast that noise may go up
    AFTER = 0.9  # s: the echo of the last word may still come this long after it was played

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self.sure = False
        self.present = False  # her voice does come back
        self.lag = 0
        self._known = 0.0  # 0 to 1: how much it has learned from
        self._last = -1e9  # when what was played ends
        self._mic_at = -1e9
        if np is None:
            return
        freq = np.fft.rfftfreq(512, 1 / RATE)
        edges = np.geomspace(200, 6500, BANDS + 1)
        self._bands = np.stack([(freq >= lo) & (freq < hi) for lo, hi in zip(edges, edges[1:])]).astype("float32")
        self._bands /= self._bands.sum(axis=1, keepdims=True)
        self._window = np.hanning(FRAME).astype("float32")
        self._ref = np.full((self.KEEP, BANDS), FLOOR, dtype="float32")
        self._ref_k = np.full(self.KEEP, -1, dtype="int64")  # which 10 ms each row belongs to
        self._tail = np.zeros(0, dtype="float32")
        self._k = -1  # the next row
        self._ring = np.full((self.ROWS, BANDS), FLOOR, dtype="float32")
        self._ring_k = np.full(self.ROWS, -1, dtype="int64")
        self._ring_user = np.zeros(self.ROWS, dtype=bool)
        self._n = 0
        self._noise = np.full(BANDS, LOUD, dtype="float32")
        self._typical = np.zeros(BANDS, dtype="float32")  # echo minus what was played, dB
        self._spread = np.full(BANDS, 6.0, dtype="float32")

    # ------------------------------------------------------------------ what ALICE plays
    def played(self, pcm: bytes, rate: int) -> None:
        """16-bit mono that goes to the sound device now, after what was given before."""
        if np is None or not pcm:
            return
        x = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype("float32") / 32768
        if rate != RATE:
            n = int(len(x) * RATE / rate)
            x = np.interp(np.arange(n) * (rate / RATE), np.arange(len(x)), x).astype("float32")
        with self._lock:
            now = self._clock()
            if now - self._last > 0.02:  # a new stretch of sound: the device's buffer was empty
                self._k, self._tail, self._last = int(now / STEP), np.zeros(0, dtype="float32"), now
            self._last += len(x) / RATE
            x = np.concatenate([self._tail, x])
            n = max(0, (len(x) - FRAME) // HOP + 1)
            if n:
                rows = self._levels(np.stack([x[i * HOP:i * HOP + FRAME] for i in range(n)]))
                for row in rows:
                    at = self._k % self.KEEP
                    before = self._ref[at - 1] if self._ref_k[at - 1] == self._k - 1 else FLOOR
                    self._ref[at] = np.maximum(row, before + 10 * np.log10(self.DECAY))
                    self._ref_k[at] = self._k
                    self._k += 1
            self._tail = x[n * HOP:]

    def cut(self) -> None:
        """What was given and not heard yet will not be: the player dropped it."""
        with self._lock:
            now = self._clock()
            if np is not None and self._last > now:
                self._ref_k[self._ref_k > int(now / STEP)] = -1
                self._last = now

    @property
    def playing(self) -> bool:
        """Can her voice be in what the microphone hears now?"""
        return self._clock() - self._last < self.AFTER

    # ------------------------------------------------------------------ what the microphone hears
    def heard(self, frame: bytes) -> bool:
        """Is somebody else than ALICE in this microphone frame (16 kHz, 30 ms)? Call it for every frame. True while she
        is silent, and always as long as it is not `sure`."""
        if np is None:
            return True
        now = self._clock()
        level = self._levels(np.frombuffer(frame[:FRAME * 2], dtype="<i2").astype("float32")[None] / 32768)[0] \
            if len(frame) >= FRAME * 2 else None
        with self._lock:
            if level is not None:  # the room by itself: the quietest of late
                self._noise = np.minimum(level, self._noise + self.RISE)
            # Frames come in bursts when the listening loop was held up; the sound in them did not.
            due = self._mic_at + FRAME / RATE
            self._mic_at = due + 0.05 * (now - due) if abs(now - due) < 0.15 else now
            if level is None or now - self._last >= self.AFTER:
                return True
            k = int((self._mic_at - FRAME / RATE) / STEP)
            other = self._other(level, k) if self.sure else True
            at = self._n % self.ROWS
            self._ring[at], self._ring_k[at], self._ring_user[at] = level, k, other and self.sure
            self._n += 1
            if self._n % self.EVERY == 0:
                self._learn()
            return other

    def _levels(self, frames: Any) -> Any:
        power = np.abs(np.fft.rfft(frames * self._window, 512)) ** 2 / FRAME
        return np.maximum(10 * np.log10(power @ self._bands.T + 1e-9), FLOOR).astype("float32")

    def _at(self, k: Any) -> Any:
        """What was played in these 10 ms (an array of any shape)."""
        rows = self._ref[k % self.KEEP].copy()
        rows[self._ref_k[k % self.KEEP] != k] = FLOOR
        return rows

    def _expected(self, k: Any) -> Any:
        """...and may be heard now: the lag is known to a few hundredths of a second."""
        ks = np.asarray(k)[..., None] - self.lag + np.arange(-3, 4)
        return self._at(ks).max(axis=-2)

    def _other(self, level: Any, k: int) -> bool:
        if not self.present:
            return True
        echo = self._expected(k) + self._typical
        margin = self.MARGIN + self.NEW * (1 - self._known)
        over = (level > echo + self._spread + margin) & (level > self._noise + self.ABOVE)
        if int(over.sum()) < self.COUNT:
            return False
        # Everything louder by the same amount is still her: somebody turned the volume up.
        rows = np.arange(max(0, self._n - 9), self._n) % self.ROWS
        want = self._expected(self._ring_k[rows])
        loud = want > LOUD
        if loud.sum() > 40:
            off = (self._ring[rows] - want - self._typical)[loud]
            if off.mean() > 5 and off.std() < 4.5:
                self._typical += float(off.mean())
                self._ring_user[:] = False
                return False
        return True

    def _learn(self) -> None:
        have = min(self._n, self.ROWS)
        ks, mic, user = self._ring_k[:have], self._ring[:have], self._ring_user[:have]
        if have == self.ROWS and user.mean() > 0.8:  # four seconds of "somebody else": more likely the room changed
            user[:] = False
        mic, ks, user = mic[~user], ks[~user], user[~user]
        ref = self._at(ks[None] - np.arange(self.LAGS)[:, None])  # lag, frame, band
        loud = ref > LOUD
        if int(loud.any(axis=2).sum(axis=1).max()) < self.ENOUGH:
            return
        # How well does the microphone follow what was played, for each lag? Each band around its own mean.
        count = np.maximum(loud.sum(axis=1, keepdims=True), 1)
        a = np.where(loud, ref - (ref * loud).sum(axis=1, keepdims=True) / count, 0)
        m = mic[None]
        b = np.where(loud, m - (m * loud).sum(axis=1, keepdims=True) / count, 0)
        follow = (a * b).sum(axis=(1, 2)) / (np.sqrt((a * a).sum(axis=(1, 2)) * (b * b).sum(axis=(1, 2))) + 1e-6)
        follow[loud.any(axis=2).sum(axis=1) < self.ENOUGH] = 0
        best = int(follow.argmax())
        if follow[best] >= self.SAME:
            self.lag, self.present = best, True
        elif float(((mic > self._noise + self.ABOVE).sum(axis=1) >= self.COUNT).mean()) < 0.1 \
                or (follow[best] < self.APART and len(ks) > 100):
            self.present = False  # headphones: silence, or sounds that have nothing to do with what is played
        elif not self.sure:
            return  # can't tell yet
        if self.present:
            want = self._expected(ks)
            use = want > LOUD
            for i in range(BANDS):
                off = (mic[:, i] - want[:, i])[use[:, i]]
                if len(off) >= 10:
                    self._typical[i] = np.median(off)
                    self._spread[i] = min(10.0, max(3.0, float(np.percentile(off, 95)) - self._typical[i]))
        self._known = min(1.0, len(ks) / self.ROWS)
        self.sure = True


class NotHer:
    """A speech detector that doesn't take ALICE's own voice for speech."""

    def __init__(self, vad: Any, echo: Echo):
        self.vad, self.echo = vad, echo

    def is_speech(self, frame: bytes, rate: int = RATE) -> bool:
        other = self.echo.heard(frame)  # every frame: it learns from them
        return bool(self.vad.is_speech(frame, rate)) and other
