"""The HUD when Guide or Preview draws, even with `[hud] enabled = false` (#1557).

Guide's circles, arrows and labels and Preview's cursor go to the HUD process, which the core starts only when
`[hud] enabled = true` (off by default), and only in its own process: in the app's process, where chats and ALICE Live
run, `client.active` stayed False, so the `guide` tool answered "the HUD is off" and Guide showed nothing.

`ensure()` makes the HUD reachable from this process when something is about to be drawn:

- a HUD already listens on the port (the core's): this process sends to it too;
- otherwise, unless `[hud] start_for_guide = false`, this process starts one (a child that exits with it)
  and stops it again after IDLE_STOP seconds with nothing drawn;
- it is there for the drawings and ALICE's pointer only (`client.drawing`, not `client.active`): notifications and page
  cards stay where they are without a HUD, and no click waits for its preview;
- otherwise it says why nothing can be shown, in words the model reads, so it tells the steps in words instead.
"""

from __future__ import annotations

import socket
import threading
import time
from typing import Any, Callable

from alice import give_back
from alice.hud import PORT, client

IDLE_STOP = 600.0  # seconds with nothing drawn before a HUD started here closes again
DRAWN = 60.0  # seconds a drawing may still be looked at
START_WAIT = 4.0  # seconds to wait for a HUD started here to listen, so the first drawing isn't lost
WATCH_EVERY = 30.0

SLOW = "the on-screen overlay (HUD) didn't start in time; tell the user the steps in words"  # it may still open
OFF = ("the on-screen overlay (HUD) is off and Settings → Computer control → \"Show drawings on screen\" is off, so "
       "nothing can be drawn; tell the user the steps in words")


def listening(port: int) -> bool:
    """Is something bound to the HUD's UDP port? Binding it ourselves succeeds only when nothing is."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", int(port)))
        return False
    except OSError:
        return True
    finally:
        s.close()


class OnDemandHud:
    """One per process. `listen`, `make`, `unsupported` and `clock` are replaceable for tests."""

    def __init__(self, listen: Callable[[int], bool] = listening, make: Callable[[int], Any] | None = None,
                 unsupported: Callable[[], str | None] | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, watch: bool = True, wanted: Callable[[], bool] | None = None):
        self.listen = listen
        self.make = make or _supervisor
        self.unsupported = unsupported or _unsupported
        self.clock = clock
        self.sleep = sleep
        self.watch = watch
        self.wanted = wanted or _live_open  # her pointer stands on the screen as long as ALICE Live is open
        self.sv: Any = None  # the HUD this process started, if any
        self.up = False  # it was heard listening
        self.port = PORT
        self.last = 0.0
        self._lock = threading.Lock()
        self._watcher: threading.Thread | None = None
        self._cfg: Any = None  # the last config given: Preview's steps draw without one at hand
        give_back.track(self)

    def _data(self, cfg: Any) -> dict[str, Any]:
        if cfg is not None:
            self._cfg = cfg
        elif self._cfg is None:
            try:
                from alice.config import load_config

                self._cfg = load_config()
            except Exception:  # noqa: BLE001 - no config: the defaults (start a HUD on port 41240)
                return {}
        return getattr(self._cfg, "data", None) or {}

    def ensure(self, cfg: Any = None) -> str:
        """"" when drawings reach a HUD now; otherwise why not (English, for the model)."""
        data = self._data(cfg)
        port = int((data.get("hud", {}) or {}).get("port") or PORT)
        allowed = (data.get("hud", {}) or {}).get("start_for_guide", True) is not False
        with self._lock:
            self.last = self.clock()
            self.port = port
            running = self.sv is not None and self.sv.alive()
            if running and self.up:
                return ""
            if self.listen(port):  # the core's HUD, one started earlier that outlived us, or ours that took longer
                self.up = running
                client.for_drawing(port)
                return ""
            if not running:
                why = self._start(port, allowed)
                if why:
                    return why
        # Outside the lock: a HUD takes a moment to bind its port, and a datagram sent before that is lost.
        deadline = self.clock() + START_WAIT
        while self.clock() < deadline:
            if self.listen(port):
                self.up = True
                return ""
            if getattr(self.sv, "unsupported", False):
                return "the on-screen overlay (HUD) can't open on this desktop; tell the user the steps in words"
            self.sleep(0.1)
        return SLOW

    def _start(self, port: int, allowed: bool) -> str:
        """Start a HUD of our own; under the lock. "" when one is on its way."""
        if not allowed:
            return OFF
        if self.sv is not None and getattr(self.sv, "unsupported", False):
            return "the on-screen overlay (HUD) can't open on this desktop; tell the user the steps in words"
        reason = self.unsupported()
        if reason:
            return f"the on-screen overlay (HUD) can't open here ({reason}); tell the user the steps in words"
        if self.sv is not None:
            self.sv.stop()
        self.sv, self.up = self.make(port), False
        client.for_drawing(port)
        self._watch()
        return ""

    gives = "hud"

    def give_back(self) -> str:
        if self.sv is None:
            return ""
        return give_back.FREED if self.stop_if_idle(DRAWN) else give_back.BUSY

    def stop_if_idle(self, after: float = IDLE_STOP) -> bool:
        """Close a HUD started here after so many seconds with nothing drawn; True if it was closed."""
        with self._lock:
            if self.sv is None or self.clock() - self.last < after or self.wanted():
                return False
            sv, self.sv = self.sv, None
            client.for_drawing(self.port, False)
        sv.stop()
        return True

    def _watch(self) -> None:
        if not self.watch or (self._watcher is not None and self._watcher.is_alive()):
            return

        def run() -> None:
            while True:
                time.sleep(WATCH_EVERY)
                self.stop_if_idle()
                # closing takes a moment, and a HUD started meanwhile found this watcher still running: stay for it
                with self._lock:
                    if self.sv is None:
                        self._watcher = None
                        return

        self._watcher = threading.Thread(target=run, daemon=True, name="alice-hud-ondemand")
        self._watcher.start()


def _live_open() -> bool:
    from alice.modes import drive

    try:
        return drive.bar_is_open()
    except Exception:  # noqa: BLE001 - no answer: the time alone counts
        return False


def _supervisor(port: int) -> Any:
    from alice.hud.supervisor import HudSupervisor

    return HudSupervisor(port).start()


def _unsupported() -> str | None:
    from alice.hud import backend

    return backend.unsupported_reason()


HUD = OnDemandHud()


def ensure(cfg: Any = None) -> str:
    return HUD.ensure(cfg)


# What Guide draws with, chosen in Settings → Computer control (#1557); aqua is Guide's tint in ALICE Live (#1538).
LABEL_SIZES = ("normal", "large")  # the first of each is the default (#1572)
LABEL_BACKGROUNDS = ("glass", "light", "dark")
TINTS = ("aqua", "blue", "green", "yellow", "orange", "pink", "violet")


def guide_tint(cfg: Any) -> str:
    t = str(((getattr(cfg, "data", None) or {}).get("hud", {}) or {}).get("guide_tint") or "aqua")
    return t if t in TINTS else "aqua"


def guide_label(cfg: Any) -> dict[str, Any]:
    """How Guide's label looks (#1572), as the fields its messages carry: the text's size, what it sits on, and
    whether it is also drawn beside the shape. The HUD may be another process (the core's), so it goes with every
    drawing: a change shows at the next one, with no restart."""
    hud = (getattr(cfg, "data", None) or {}).get("hud", {}) or {}
    size, bg = str(hud.get("guide_label_size") or ""), str(hud.get("guide_label_background") or "")
    return {"label_size": size if size in LABEL_SIZES else LABEL_SIZES[0],
            "label_bg": bg if bg in LABEL_BACKGROUNDS else LABEL_BACKGROUNDS[0],
            "label_near": hud.get("guide_label_near") is True}
