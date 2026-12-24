"""Focus-preservation invariant around Background steps, and the honest handoff when an app breaks it (issue #1372).

Real apps vary (Electron, WinUI 3, games): a pattern that should stay in the background can still bring the app to the
front. `FocusInvariantGuard` wraps an executor and reads the user's state (the foreground window or app, and the
pointer) itself around every step, whatever the executor reports. The first unexpected change:

- stops every further Background step on that app in this session (`SessionCapabilityCache` marks it
  `requires_drive`, so the next task on the same app doesn't try again);
- gives the user's window back where the OS allows it;
- leaves a handoff card with three choices, Switch to Drive / Guide me / Cancel, instead of an error in a loop. A
  button sends its label as the user's own message, so switching to Drive is the user's choice, never ALICE's.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from alice.modes.background import FOCUS_STOLEN, REQUIRES_DRIVE, BackgroundResult

CACHE_KEY = "background_capabilities"
REQUIRES = "requires_drive"
DETECT_BUDGET = 0.05  # the change must be seen within 50 ms of the step's end


def check(before: tuple[Any, tuple[int, int]], after: tuple[Any, tuple[int, int]]) -> str:
    moved = []
    if before[0] != after[0]:
        moved.append("the foreground window changed")
    if before[1] != after[1]:
        moved.append("the mouse pointer moved")
    return "; ".join(moved)


@dataclass
class SessionCapabilityCache:
    """What this session learned about apps: app key -> capability (`requires_drive`), with why."""

    apps: dict[str, tuple[str, str]] = field(default_factory=dict)

    def mark(self, app: str, capability: str, why: str = "") -> None:
        self.apps[app] = (capability, why)

    def requires_drive(self, app: str) -> bool:
        return self.apps.get(app, ("", ""))[0] == REQUIRES

    def why(self, app: str) -> str:
        return self.apps.get(app, ("", ""))[1]


def cache_for(ctx: Any) -> SessionCapabilityCache:
    """The chat's cache, kept in its context (a fresh one when there is no context)."""
    state = getattr(ctx, "state", None)
    if not isinstance(state, dict):
        return SessionCapabilityCache()
    cache = state.get(CACHE_KEY)
    if not isinstance(cache, SessionCapabilityCache):
        cache = state[CACHE_KEY] = SessionCapabilityCache()
    return cache


def handoff_card(app_name: str, why: str = "") -> dict[str, Any]:
    """The next_step card that offers the way on. Non-blocking: the chat goes on, nothing waits for a press."""
    from alice.i18n import _

    recap = _("{app} doesn't support Background input reliably").format(app=app_name)
    if why:
        recap += f" ({why})"
    return {
        "kind": "next_step",
        "recap": recap + ".",
        "question": _("Switch this task to Drive mode, or guide you through it?"),
        "options": [_("Switch to Drive"), _("Guide me"), _("Cancel")],
    }


class FocusInvariantGuard:
    """Run Background steps on one app through an executor, with the invariant checked around each of them.

    user_state(): the user's (foreground, pointer) now, read independently of the executor.
    give_back(before): bring the user's window or app back (optional).
    notify(card): show the handoff (the HUD or the chat; optional)."""

    def __init__(
        self,
        executor: Any,
        app: str,
        app_name: str,
        user_state: Callable[[], tuple[Any, tuple[int, int]]],
        cache: SessionCapabilityCache,
        give_back: Callable[[Any], Any] | None = None,
        notify: Callable[[dict[str, Any]], Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ):
        self.executor, self.app, self.app_name = executor, app, app_name
        self.user_state, self.cache, self.give_back, self.notify, self.clock = (
            user_state,
            cache,
            give_back,
            notify,
            clock,
        )
        self.halted = False
        self.handoff: dict[str, Any] | None = None
        self.detected_in: float | None = None  # seconds from the step's end to the change being seen

    def step(self, action: str, *args: Any, **kw: Any) -> BackgroundResult:
        """executor.<action>(*args, **kw) under the invariant."""
        if self.halted or self.cache.requires_drive(self.app):
            return BackgroundResult(
                REQUIRES_DRIVE, "", self.cache.why(self.app) or f"{self.app_name} needs Drive mode in this session"
            )
        before = self.user_state()
        result: BackgroundResult = getattr(self.executor, action)(*args, **kw)
        ended = self.clock()
        after = self.user_state()
        moved = check(before, after)
        self.detected_in = self.clock() - ended
        if moved or result.status == FOCUS_STOLEN:
            return self._break(before, after, moved or result.detail, result)
        return result

    def _break(self, before: Any, after: Any, why: str, result: BackgroundResult) -> BackgroundResult:
        self.halted = True
        self.cache.mark(self.app, REQUIRES, f"{self.app_name} took the focus in Background mode: {why}")
        if self.give_back is not None and before[0] != after[0]:
            try:
                self.give_back(before)
            except Exception:  # noqa: BLE001 - best effort: the user is told either way
                pass
        self.handoff = handoff_card(self.app_name, why)
        if self.notify is not None:
            self.notify(self.handoff)
        return BackgroundResult(FOCUS_STOLEN, result.how, why, result.done)
