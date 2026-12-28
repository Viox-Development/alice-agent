"""Guide coaching loop (issue #1368): show one step, wait for the user to do it, then show the next.

A single highlight is not enough for "how do I export the logs in OBS?": the user needs ALICE to show step 1, notice
when they have done it, and move the ink to step 2 by itself. `GuideSession` does that without ever touching the
computer:

- each `GuideStep` names the control the user should use (`target`: its accessibility id or label) and what counts
  as done (`until`): the control holds a value, some text shows on screen, or, by default, the screen changed after
  the step was shown;
- the session reads the screen at a low rate through the same observers the reflex loop uses (`DesktopObserver`,
  `BrowserObserver`, `FixtureObserver` in the tests), wrapped so that it can only read: an `act` or `click_at` through
  it raises `ModeRefusalError`, the same refusal as Guide mode's tool gate (#1366);
- when the step is done, its ink is cleared and the next step is circled and labelled on the HUD (`GuideOverlay`,
  #1367); when something else changed (the user used another control), the step is explained again and re-anchored;
- `next()` (the user's Next), `stop()` (Stop Guide) and the double-Esc kill switch end or move it at once; a stop
  clears every annotation.
"""

from __future__ import annotations

import re
import threading
import time
import weakref
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.modes.policy import ModeRefusalError

POLL = 0.1  # s between two looks at the screen: low rate, and still well inside 500 ms after the user acts
INK_TTL = 30.0  # s an annotation stays on the HUD; a step still waiting is drawn again before it fades
REDRAW = 20.0


@dataclass(frozen=True)
class GuideStep:
    """One step for the user. target: the control's accessibility id (ref) or its label. until: what counts as done:
    {"value": text} the target holds text ("" = anything), {"shows": text} the text is on screen, or None (the screen
    changed after the step was shown)."""

    instruction: str
    target: str = ""
    until: dict[str, str] | None = None


@dataclass
class GuideEvent:
    kind: str  # shown | done | wrong | skipped | finished | stopped
    step: int  # 0-based index of the step
    at: float
    text: str = ""


class ReadOnlyObserver:
    """An observer the session can only read through: any input verb is refused before it reaches the OS."""

    def __init__(self, inner: Any):
        self._inner = inner

    def screen(self, *a: Any, **kw: Any) -> Any:
        return self._inner.screen(*a, **kw)

    def act(self, action: str, *a: Any, **kw: Any) -> None:
        raise ModeRefusalError("guide", action)

    def click_at(self, *a: Any, **kw: Any) -> None:
        raise ModeRefusalError("guide", "click_at")

    def screen_rect(self, item: Any) -> tuple[float, float, float, float] | None:
        """The item's box in screen pixels (left, top, right, bottom), when the observer knows its window."""
        win = getattr(self._inner, "_rect", None)
        rect = getattr(item, "rect", None)
        if not win or rect is None:
            return None
        left, top, w, h = win
        return (left + rect[0] * w, top + rect[1] * h, left + rect[2] * w, top + rect[3] * h)


def _items(screen: Any) -> list[Any]:
    return list(getattr(screen, "items", None) or [])


def find(screen: Any, target: str) -> Any:
    """The item the step points at: by accessibility id first, then by its label (exact, then contained)."""
    t = (target or "").strip()
    if not t:
        return None
    items = _items(screen)
    for it in items:
        if str(getattr(it, "ref", "")) == t:
            return it
    low = t.lower()
    for it in items:
        if str(getattr(it, "label", "")).strip().lower() == low:
            return it
    for it in items:
        if low in str(getattr(it, "label", "")).lower():
            return it
    return None


def _state(screen: Any) -> dict[str, tuple[str, str]]:
    """What can change on the screen, by item: (label, value). Keyed by ref when there is one."""
    out = {}
    for it in _items(screen):
        key = str(getattr(it, "ref", "") or "") or f"{getattr(it, 'role', '')}:{getattr(it, 'label', '')}"
        out[key] = (str(getattr(it, "label", "")), str(getattr(it, "value", "")))
    return out


def _moves_by_itself(item: Any) -> bool:
    return str(getattr(item, "role", "")) in ("ToolTip", "ProgressBar")


def _changed(step: GuideStep, screen: Any, start: Any) -> bool:
    """Something the user did, for a step that doesn't say what it leads to. A clock, a counter or a tooltip changes by itself, and
    a click into another field than the step's own is not the step."""
    def told(s: Any) -> dict[str, tuple[str, ...]]:
        return {re.sub(r"\d+", "#", _key(it)) if not getattr(it, "ref", "") else _key(it):
                tuple(re.sub(r"\d+", "#", str(getattr(it, a, ""))) for a in ("label", "value"))
                for it in _items(s) if not _moves_by_itself(it)}

    target = find(start, step.target)
    if target is not None:  # its own number may be what was changed
        now = next((it for it in _items(screen) if _key(it) == _key(target)), None)
        if now is None or getattr(now, "value", "") != getattr(target, "value", ""):
            return True
    if told(screen) != told(start):
        return True
    focus, before = getattr(screen, "focused", ""), getattr(start, "focused", "")
    return focus != before and (target is None or _key(target) in str(focus) or str(getattr(target, "label", "")) in str(focus))


def _key(item: Any) -> str:
    return str(getattr(item, "ref", "") or "") or f"{getattr(item, 'role', '')}:{getattr(item, 'label', '')}"


def is_done(step: GuideStep, screen: Any, start: Any) -> bool:
    """Has the user done the step on this screen? start: the screen when the step was shown."""
    until = step.until or {}
    if "value" in until:
        it = find(screen, step.target)
        value = str(getattr(it, "value", "")) if it is not None else ""
        want = str(until["value"])
        return bool(value) if not want else want.lower() in value.lower()
    if "shows" in until:
        want = str(until["shows"]).lower()
        return any(want in f"{getattr(it, 'label', '')} {getattr(it, 'value', '')}".lower() for it in _items(screen))
    return _changed(step, screen, start)


def wrong_control(step: GuideStep, screen: Any, last: Any) -> str:
    """The label of another control the user just changed (not the step's own), or ""."""
    target = find(screen, step.target)
    mine = _key(target) if target is not None else ""
    before, now = _state(last), _state(screen)
    for key, val in now.items():
        if key != mine and key in before and before[key] != val:
            return val[0] or key
    return ""


_live: "weakref.WeakSet[GuideSession]" = weakref.WeakSet()
_kill_hooked = False


def _stop_all() -> None:
    for s in list(_live):
        s.stop("double Esc")


def _hook_kill_switch() -> None:
    global _kill_hooked
    if _kill_hooked:
        return
    try:
        from alice.safety.killswitch import global_kill_switch

        global_kill_switch.register_callback(_stop_all)
        _kill_hooked = True
    except Exception:  # noqa: BLE001 - no kill switch here: Stop Guide and the TTL still end it
        pass


class GuideSession:
    """Runs the steps on one observer. draw(n, total, step, box) shows a step, clear() takes the ink off; speak(text)
    is the optional voice. All three default to nothing, so a session can run (and be tested) without a HUD."""

    def __init__(self, observer: Any, steps: list[GuideStep], *,
                 draw: Callable[[int, int, GuideStep, tuple[float, float, float, float] | None], None] | None = None,
                 clear: Callable[[], None] | None = None, speak: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, poll: float = POLL):
        if not steps:
            raise ValueError("a guide needs at least one step")
        self.obs = observer if isinstance(observer, ReadOnlyObserver) else ReadOnlyObserver(observer)
        self.steps = list(steps)
        self._draw = draw or (lambda n, total, step, box: None)
        self._clear = clear or (lambda: None)
        self._speak = speak
        self.clock = clock
        self.poll = poll
        self.index = 0
        self.state = "new"  # new | showing | finished | stopped
        self.events: list[GuideEvent] = []
        self.on_change: Callable[[], None] | None = None  # told after every event (the bar shows the step)
        self._start: Any = None  # the screen when the current step was shown
        self._last: Any = None  # the screen at the previous look
        self._drawn_at = 0.0
        self._explained = ""
        self._lock = threading.RLock()
        self._stop = threading.Event()
        _live.add(self)
        _hook_kill_switch()

    # ------------------------------------------------------------------ state
    @property
    def done(self) -> bool:
        return self.state in ("finished", "stopped")

    @property
    def step(self) -> GuideStep | None:
        return self.steps[self.index] if self.index < len(self.steps) else None

    def _event(self, kind: str, text: str = "") -> None:
        self.events.append(GuideEvent(kind, self.index, self.clock(), text))
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001 - who listens must not end the guide
                pass

    def snapshot(self) -> dict[str, Any] | None:
        """The step the user is on, for the bar; None when no step waits."""
        step = self.step
        if self.state != "showing" or step is None:
            return None
        last = self.events[-1] if self.events else None
        return {"n": self.index + 1, "total": len(self.steps), "text": step.instruction,
                "wrong": last.text if last is not None and last.kind == "wrong" else ""}

    def _show(self, screen: Any, again: bool = False) -> None:
        step = self.steps[self.index]
        item = find(screen, step.target)
        box = self.obs.screen_rect(item) if item is not None else None
        self._clear()
        self._draw(self.index + 1, len(self.steps), step, box)
        self._drawn_at = self.clock()
        if not again:
            self._start = screen
            self._explained = ""
            self._event("shown", step.instruction)
            if self._speak is not None:
                self._speak(step.instruction)

    # ------------------------------------------------------------------ control
    def start(self) -> "GuideSession":
        with self._lock:
            if self.state != "new":
                return self
            screen = self.obs.screen()
            self._last = screen
            self.state = "showing"
            self._show(screen)
        return self

    def check(self) -> bool:
        """One look at the screen: advance when the step is done, re-explain when another control changed. True while
        the guide is still running."""
        with self._lock:
            if self.done:
                return False
            if self.state == "new":
                self.start()
                return True
            screen = self.obs.screen()
            step = self.steps[self.index]
            if is_done(step, screen, self._start):
                self._event("done")
                self._advance(screen)
            else:
                other = wrong_control(step, screen, self._last)
                if other and other != self._explained:
                    self._explained = other
                    target = find(screen, step.target)
                    name = str(getattr(target, "label", "") or step.target)
                    self._event("wrong", other)
                    self._show(screen, again=True)
                    if self._speak is not None:
                        self._speak(f"That was {other}. This step is: {step.instruction} ({name})")
                elif self.clock() - self._drawn_at >= REDRAW:
                    self._show(screen, again=True)  # still waiting: draw it again before the ink fades
            self._last = screen
            return not self.done

    def _advance(self, screen: Any) -> None:
        self.index += 1
        if self.index >= len(self.steps):
            self.index = len(self.steps) - 1
            self._clear()
            self.state = "finished"
            self._event("finished")
            _live.discard(self)
            return
        self._show(screen)

    def next(self) -> None:
        """The user's Next: the step counts as done without checking it."""
        with self._lock:
            if self.done:
                return
            if self.state == "new":
                self.start()
            self._event("skipped")
            self._advance(self.obs.screen())

    def stop(self, why: str = "") -> None:
        """Stop Guide (or the double Esc): every annotation goes at once."""
        with self._lock:
            if self.done:
                return
            self._stop.set()
            self._clear()
            self.state = "stopped"
            self._event("stopped", why)
            _live.discard(self)

    def run(self, timeout: float = 600.0) -> str:
        """Look at the screen every `poll` seconds until the last step is done, the guide is stopped, or `timeout`
        seconds pass (then it stops by itself). Returns the final state."""
        end = self.clock() + timeout
        self.start()
        while self.check():
            if self.clock() >= end:
                self.stop("timeout")
                break
            if self._stop.wait(self.poll):
                break
        return self.state


def hud_drawer(ctx: Any = None) -> tuple[Callable[..., None], Callable[[], None]]:
    """draw / clear for a session on ALICE's HUD: the target is circled, the instruction shown as a card."""
    from alice.hud.guide_overlay import GuideError, GuideOverlay, Target

    overlay = GuideOverlay(ctx)

    def draw(n: int, total: int, step: GuideStep, box: tuple[float, float, float, float] | None) -> None:
        try:
            overlay.label(f"{n}/{total}  {step.instruction}", ttl=INK_TTL)
            if box is not None:
                overlay.circle(Target(rect=box), step.target[:60], ttl=INK_TTL)
        except GuideError:
            pass  # the control is off screen right now: the card still says what to do

    return draw, overlay.clear


@dataclass
class GuideRun:
    """A session running in the background for the `guide` tool."""

    session: GuideSession
    thread: threading.Thread
    steps: list[GuideStep] = field(default_factory=list)

    def summary(self) -> str:
        s = self.session
        done = sum(1 for e in s.events if e.kind in ("done", "skipped"))
        return f"guide {s.state}: {done}/{len(s.steps)} steps done" + (
            f", now step {s.index + 1}: {s.steps[s.index].instruction}" if s.state == "showing" else "")
