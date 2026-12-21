"""What every Background executor does the same way (issues #1370, #1371): check an action, never trust it.

An OS executor says how to read the user's state (the foreground window or app, and the pointer), how to give the
foreground back, whether its target is still the bound process, and which accessibility actions an element offers.
`CheckedExecutor._checked` then runs one action between two reads of the user's state and the target's own read-back:
the user's focus or pointer moved is `focus_stolen`, an app that shows no change is `background_unsupported`.
"""

from __future__ import annotations

from typing import Any, Callable

from alice.modes.background import FOCUS_STOLEN, OK, REQUIRES_DRIVE, TARGET_GONE, UNSUPPORTED, BackgroundResult

MODIFIERS = ("ctrl", "control", "alt", "option", "win", "windows", "cmd", "command", "super", "meta")
UserState = tuple[Any, tuple[int, int]]  # (the foreground window or app, the pointer position)


def check_focus_preserved(before: UserState, after: UserState) -> str:
    """Empty when the foreground window (or app) and the pointer are where they were, else what moved."""
    moved = []
    if before[0] != after[0]:
        moved.append("the foreground window changed")
    if before[1] != after[1]:
        moved.append("the mouse pointer moved")
    return "; ".join(moved)


def has_modifier(keys: str) -> bool:
    parts = [p.strip().lower() for p in str(keys or "").replace("-", "+").split("+")]
    return any(p in MODIFIERS for p in parts)


def pattern(element: Any, name: str) -> Callable[..., Any] | None:
    """element.<name> when the element has that action (an element that lists its patterns must list it)."""
    fn = getattr(element, name, None)
    allowed = getattr(element, "patterns", None)
    if not callable(fn) or (allowed is not None and name not in allowed):
        return None
    return fn


class CheckedExecutor:
    """Background actions on one bound target. element: an accessibility element of the target with some of the
    methods invoke(), toggle(), select(), set_value(text) and its process as `pid`; read_back(): the state to compare
    before and after (a value, a label, a selection), so an action that changed nothing is never reported as done."""

    INVOKE: tuple[tuple[str, str], ...] = ()  # (method, how) in the order to try
    VALUE = ""  # how set_value is reported
    GONE = "the target app is gone"

    target_pid: int = 0

    # -- what an OS executor provides
    def bound(self) -> bool:
        raise NotImplementedError

    def user_state(self) -> UserState:
        raise NotImplementedError

    def give_back(self, before: UserState) -> None:
        """Bring the user's window or app to the front again (best effort)."""

    def type_fallback(self, element: Any, text: str) -> tuple[str, Callable[[], bool]] | None:
        """How to type text into an element with no value action, scoped to the target ((how, act)), or None."""
        return None

    # -- shared
    def mine(self, element: Any) -> bool:
        """An element whose process is known must be the target's."""
        pid = getattr(element, "pid", None)
        return pid is None or int(pid) == self.target_pid

    def _checked(self, how: str, act: Callable[[], bool], read_back: Callable[[], Any] | None) -> BackgroundResult:
        if not self.bound():
            return BackgroundResult(TARGET_GONE, how, self.GONE)
        before_state = read_back() if read_back is not None else None
        user = self.user_state()
        try:
            sent = act()
        except Exception as e:  # noqa: BLE001 - an action the element doesn't have, an accessibility error
            return BackgroundResult(UNSUPPORTED, how, f"{type(e).__name__}: {e}")
        after = self.user_state()
        moved = check_focus_preserved(user, after)
        if moved:
            if after[0] != user[0]:
                self.give_back(user)
            return BackgroundResult(FOCUS_STOLEN, how, moved)
        if not sent:
            return BackgroundResult(UNSUPPORTED, how, "the action was not delivered")
        if read_back is not None and read_back() == before_state:
            return BackgroundResult(UNSUPPORTED, how, "the app shows no change: it ignores background input")
        return BackgroundResult(OK, how)

    def invoke(self, element: Any, read_back: Callable[[], Any] | None = None) -> BackgroundResult:
        """A button, a link, a menu item, through the element's own actions. Never a real click."""
        if not self.mine(element):
            return BackgroundResult(UNSUPPORTED, "", "the element belongs to another app")
        for name, how in self.INVOKE:
            fn = pattern(element, name)
            if fn is not None:
                return self._checked(how, lambda fn=fn: (fn(), True)[1], read_back)
        return BackgroundResult(UNSUPPORTED, "", "the element has no action that works in the background")

    def set_text(self, element: Any, text: str, read_back: Callable[[], Any] | None = None) -> BackgroundResult:
        if not self.mine(element):
            return BackgroundResult(UNSUPPORTED, "", "the element belongs to another app")
        fn = pattern(element, "set_value")
        if fn is not None:
            return self._checked(self.VALUE, lambda: (fn(text), True)[1], read_back)
        fallback = self.type_fallback(element, text)
        if fallback is not None:
            return self._checked(fallback[0], fallback[1], read_back)
        return BackgroundResult(UNSUPPORTED, "", "the element takes no text in the background")

    def keys(self, keys: str) -> BackgroundResult:
        """Shortcuts act on whatever window has the keyboard: never in the background."""
        if has_modifier(keys):
            return BackgroundResult(REQUIRES_DRIVE, "", f"'{keys}' is a shortcut; it needs Drive mode")
        return BackgroundResult(REQUIRES_DRIVE, "", "keys go to the focused window; they need Drive mode")


class Refused(CheckedExecutor):
    """An executor for a session where Background mode can't be safe: every action is refused at once, with why."""

    def __init__(self, why: str):
        self.why = why

    def bound(self) -> bool:
        return False

    def user_state(self) -> UserState:
        return (None, (0, 0))

    def _refuse(self, *_: Any, **__: Any) -> BackgroundResult:
        return BackgroundResult(UNSUPPORTED, "", self.why)

    invoke = set_text = keys = click = scroll = _refuse  # type: ignore[assignment]
