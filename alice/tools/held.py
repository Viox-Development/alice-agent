"""Keys and mouse buttons that stay down while ALICE does something else with her hands.

Shift while a line is drawn, ctrl while three files are clicked, W while the mouse looks round: a step of `hands` names what is
`hold`ed, and it stays down for as long as the steps after it name it too. Nothing has to be let go by the model, so nothing
can be forgotten: `Grip` lifts what the next step doesn't name, and everything when the call is over, however it ends.
`press` and `release` as steps of their own come to the same: what was pressed is held by every step up to its release.

Double Esc and the user's own hand lift it as well, at once and in their own thread: every key and button is known to
`held_tracker` (alice/safety/killswitch.py) before it goes down.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from alice.safety.killswitch import held_tracker, lift
from alice.tools import mouse
from alice.tools.base import ToolError
from alice.tools.computer import LATE

BUTTONS = {"left_button": "left", "right_button": "right", "middle_button": "middle", "left_mouse": "left", "right_mouse": "right",
           "middle_mouse": "middle", "lmb": "left", "rmb": "right", "mmb": "middle", "back_button": "back", "forward_button": "forward"}
TAKES = 0.03  # s until an app counts a key as down, and before it goes up after the last input
MOST = 4


def read(raw: Any, n: int) -> list[str]:
    """What a step holds, as key names and "left_button"...: 'shift', 'ctrl+shift', 'w right_button'."""
    from alice.tools.computer import KEY_NAMES, split_keys, unknown_keys

    if raw in (None, "", []):
        return []
    parts = raw if isinstance(raw, list) else str(raw).split()
    names = list(dict.fromkeys(k for p in parts for k in split_keys(str(p), KEY_NAMES)))
    out = [f"{BUTTONS[k]}_button" if k in BUTTONS else k for k in names]
    if wrong := unknown_keys([k for k in out if k not in BUTTONS]):
        raise ToolError(f"step {n}: no key to hold is called {', '.join(wrong)}")
    if "escape" in out:
        raise ToolError(f"step {n}: Esc can't be held; press it with key")
    if len(out) > MOST:
        raise ToolError(f"step {n}: at most {MOST} keys can be held")
    return out


def button(name: str) -> str:
    return BUTTONS.get(name, "")


class Grip:
    """What is down now."""

    def __init__(self, pg: Any):
        self.pg = pg
        self._down: dict[str, Callable[[], None]] = {}
        self._since = 0.0

    @property
    def down(self) -> list[str]:
        return list(self._down)

    def change(self, names: list[str]) -> bool:
        """From now on these are down, and nothing else. Did a key or button move?"""
        moved = False
        for k in [k for k in reversed(self._down) if k not in names]:
            self._down.pop(k)()
            moved = True
        for k in names:
            if k not in self._down:
                self._down[k] = self._press(k)
                self._since = time.monotonic()
                moved = True
        return moved

    def again(self) -> None:
        """Windows doesn't repeat a key that a program holds down, a keyboard does: a held arrow walked one letter. The last one
        that was pressed repeats, as there."""
        last = next(iter(reversed(self._down)), "")
        if last and last not in BUTTONS and time.monotonic() - self._since >= LATE:
            getattr(self._down[last], "again", lambda: None)()

    def _press(self, name: str) -> Callable[[], None]:
        from alice.tools import computer

        if name not in BUTTONS:
            return computer.key_down(name)
        which = BUTTONS[name]
        held_tracker.track_mouse_down(which)
        mouse.press(self.pg, which)
        if which not in held_tracker.held_mouse_buttons:  # double Esc came between the two
            mouse.up(self.pg, which, _pause=False)

        def up() -> None:
            if which in held_tracker.held_mouse_buttons:  # else double Esc or the user's hand has lifted it
                held_tracker.track_mouse_up(which)
                lift(self.pg, which, _pause=False)

        return up

    def let_go(self) -> None:
        """Everything up, the last one first; one that fails doesn't keep the others down."""
        if self._down:
            time.sleep(TAKES)
        broken: Exception | None = None
        while self._down:
            _name, up = self._down.popitem()
            try:
                up()
            except Exception as e:  # noqa: BLE001
                broken = e
        if broken is not None:
            raise broken
