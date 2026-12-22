"""The user's screen, going to a live model for as long as it listens or works (#1590).

Gemini Live takes video as single JPEG pictures, at most one a second. `ScreenFeed` sends them on its own thread:

- a picture that shows nothing new is not sent again (the comparison of alice/reflex/diff_capture.py), except now and
  then, as the model's memory of an old one fades;
- while ALICE does something on the screen the next picture waits, so the one taken right after the step (`push`) can
  go at once and the model decides on what the step did;
- nothing is sent while `blocked()` gives a reason, nor after `stop()`.

Every capture goes through alice.tools.imaging.screen_capture, so apps in [safety] never_capture_apps are black here too.
"""

from __future__ import annotations

import base64
import io
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator

from alice.reflex.diff_capture import STABLE_SHARE, TileCache

EVERY = 1.0  # s between two pictures: the service's limit
AGAIN = 10.0  # s: an unchanged screen is shown again this often
SMALL_AGAIN = 3.0  # s: the same for a change the size of a blinking caret or a clock
HOLD = 2.0  # s: how long a running step holds the pictures back; a longer one is worth watching


class ScreenFeed:
    def __init__(self, send: Callable[[str], None], grab: Callable[[], str | None],
                 blocked: Callable[[], str] = lambda: "", log: Callable[[str], None] = lambda s: None,
                 every: float = EVERY, seen: Callable[[str], None] = lambda jpeg: None):
        self._send = send  # one JPEG, base64
        self._grab = grab
        self._blocked = blocked
        self._log = log
        self._seen = seen  # told of each that went out (alice/tools/stale.py)
        self.every = every
        self.sent = self.same = 0
        self._cache = TileCache()  # the last picture that was sent
        self._sent_at = -1e9
        self._last = -1e9  # the last try, sent or not
        self._held = 0.0  # when the running step began; 0 = none
        self._stop = threading.Event()
        self._lock = threading.Lock()

    @property
    def acting(self) -> bool:
        return bool(self._held)

    def start(self, now: bool = True) -> None:
        """`now`: the first picture goes out before this returns, so the model has seen the screen before it hears the
        user. False: it has just been shown a still one."""
        if now:
            self._tick(True)
        else:
            self._last = time.monotonic()
        threading.Thread(target=self._run, daemon=True, name="alice-live-screen").start()

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self._log(f"live screen: {self.sent} pictures sent, {self.same} skipped (nothing new)")

    def shot(self, grab: Callable[[], str | None] | None = None) -> str | None:
        """The screen as it is now, for whoever puts it in a message of their own (a tool's result): it doesn't wait for
        the rest of the second. None when no picture may go out. `grab`: takes a finer one."""
        with self._lock:
            if self._stop.is_set() or self._blocked():
                return None
            try:
                frame = (grab or self._grab)()
            except Exception as e:  # noqa: BLE001 - one bad capture: the stream shows the next
                self._log(f"live screen: no picture ({type(e).__name__}: {e})")
                return None
            return frame if frame and not self._blocked() else None

    def push(self) -> bool:
        """The screen as it is now, changed or not. Waits for the rest of the second if one has just gone out."""
        if self._stop.wait(max(0.0, self._sent_at + self.every - time.monotonic())):
            return False
        return self._tick(True)

    @contextmanager
    def hold(self) -> Iterator[None]:
        """ALICE is doing something on the screen."""
        self._held = time.monotonic()
        try:
            yield
        finally:
            self._held = 0.0

    def _run(self) -> None:
        while not self._stop.wait(self.every / 4):
            now = time.monotonic()
            if now - self._last < self.every or (self._held and now - self._held < HOLD):
                continue
            self._tick(False)

    def _tick(self, force: bool) -> bool:
        with self._lock:
            if self._stop.is_set() or self._blocked():
                return False
            try:
                frame = self._grab()
                new = self._news(frame, force) if frame else None
            except Exception as e:  # noqa: BLE001 - one bad capture: the next one may work
                self._log(f"live screen: no picture ({type(e).__name__}: {e})")
                frame = new = None
            if not frame or new is None:
                self._last = time.monotonic()  # not four tries a second
                return False
            if self._stop.is_set() or self._blocked():  # turned off while the picture was being taken
                return False
            try:
                self._send(frame)
            except Exception:  # noqa: BLE001 - the connection is gone; whoever reads it says so
                self._stop.set()
                return False
            self._seen(frame)
            self._cache = new
            self._last = self._sent_at = time.monotonic()
            self.sent += 1
            return True

    def _news(self, frame: str, force: bool) -> TileCache | None:
        """The picture as the new one to compare with, or None when it need not be sent."""
        from PIL import Image

        new = TileCache(small=self._cache.small, size=self._cache.size)
        diff = new.update(Image.open(io.BytesIO(base64.b64decode(frame))))
        if force or diff.regions is None:
            return new
        age = time.monotonic() - self._sent_at
        if age < (AGAIN if diff.unchanged else SMALL_AGAIN if diff.share <= STABLE_SHARE else 0.0):
            self.same += 1
            return None
        return new
