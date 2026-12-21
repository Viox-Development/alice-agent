"""Linux Background executor (issue #1371): AT-SPI actions on a bound app under X11; refused under Wayland.

- Wayland gives a normal program no way to check the active window or the pointer of other apps, and no global stop
  shortcut without a portal (`alice/hotkeys.py: wayland_session`). Background mode there could neither prove it left
  the user alone nor be stopped from the keyboard, so `executor()` returns one that refuses every action at once with
  that reason (`background_unsupported`), never a hang or a crash;
- under X11 the executor is bound to `(pid, process start time)`, uses the target's own AT-SPI `Action` (click,
  press, activate, toggle, select) and `EditableText` interfaces, never the pointer or a synthetic key event, and
  reads `_NET_ACTIVE_WINDOW` and the pointer before and after every action (`focus_stolen`) plus the target's
  read-back (`background_unsupported`).

`X11` holds the OS calls (python-xlib, which pynput already needs); tests pass a fake with the same methods.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, Protocol

from alice.modes.background.base import CheckedExecutor, Refused, UserState

WAYLAND = (
    "Wayland does not let ALICE see which window is in front or stop it with a global shortcut, so "
    "Background mode is off in this session; use Drive mode, or log in to an X11 session"
)


class Api(Protocol):
    def active_window(self) -> int: ...
    def cursor(self) -> tuple[int, int]: ...
    def process_started(self, pid: int) -> float: ...
    def activate(self, window: int) -> bool: ...


@dataclass(frozen=True)
class Target:
    pid: int
    started: float


def bind(api: Api, pid: int) -> Target:
    return Target(pid, api.process_started(pid))


def unsupported_reason() -> str:
    """Why Background mode can't run in this Linux session ("" when it can)."""
    from alice.hotkeys import wayland_session

    return WAYLAND if wayland_session() else ""


class LinuxBackgroundExecutor(CheckedExecutor):
    INVOKE = (("invoke", "atspi:Action"), ("toggle", "atspi:Action"), ("select", "atspi:Selection"))
    VALUE = "atspi:EditableText"
    GONE = "the app quit or its process id now belongs to another process"

    def __init__(self, api: Api, target: Target):
        self.api = api
        self.target = target
        self.target_pid = target.pid

    def bound(self) -> bool:
        try:
            return self.api.process_started(self.target.pid) == self.target.started
        except Exception:  # noqa: BLE001 - no such process
            return False

    def user_state(self) -> UserState:
        return (self.api.active_window(), self.api.cursor())

    def give_back(self, before: UserState) -> None:
        self.api.activate(int(before[0]))


def executor(api: Api | None, target: Target | None, reason: str | None = None) -> CheckedExecutor:
    """The executor for this session: a refusing one under Wayland (checked before any OS call is made)."""
    why = unsupported_reason() if reason is None else reason
    if why or api is None or target is None:
        return Refused(why or "no X11 connection")
    return LinuxBackgroundExecutor(api, target)


class AtspiTarget:
    """An AT-SPI accessible through the actions the executor uses (no pointer fallback, unlike AtspiElement)."""

    CLICK = ("click", "press", "activate", "jump", "open")

    def __init__(self, acc: Any):
        self.acc = acc
        try:
            self.pid: int | None = int(acc.get_process_id())
        except Exception:  # noqa: BLE001
            self.pid = None
        self._actions = self._names()
        self.patterns = set()
        if any(n in self._actions for n in self.CLICK):
            self.patterns.add("invoke")
        if "toggle" in self._actions:
            self.patterns.add("toggle")
        if "select" in self._actions or self._selection() is not None:
            self.patterns.add("select")
        if _iface(acc, "get_editable_text_iface") is not None:
            self.patterns.add("set_value")

    def _names(self) -> dict[str, int]:
        act = _iface(self.acc, "get_action_iface")
        if act is None:
            return {}
        try:
            return {(act.get_action_name(i) or "").lower(): i for i in range(act.get_n_actions())}
        except Exception:  # noqa: BLE001
            return {}

    def _selection(self) -> Any:
        try:
            return self.acc.get_parent().get_selection_iface()
        except Exception:  # noqa: BLE001
            return None

    def _do(self, names: tuple[str, ...]) -> None:
        act = _iface(self.acc, "get_action_iface")
        for n in names:
            if n in self._actions and act is not None:
                if not act.do_action(self._actions[n]):
                    raise RuntimeError(f"the '{n}' action failed")
                return
        raise RuntimeError("the element has no such action")

    def invoke(self) -> None:
        self._do(self.CLICK)

    def toggle(self) -> None:
        self._do(("toggle",))

    def select(self) -> None:
        if "select" in self._actions:
            return self._do(("select",))
        sel = self._selection()
        if sel is None or not sel.select_child(self.acc.get_index_in_parent()):
            raise RuntimeError("the element can't be selected")

    def set_value(self, text: str) -> None:
        edit = _iface(self.acc, "get_editable_text_iface")
        if edit is None or not edit.set_text_contents(text):
            raise RuntimeError("the field isn't writable")


def _iface(acc: Any, getter: str) -> Any:
    try:
        return getattr(acc, getter)()
    except Exception:  # noqa: BLE001 - a closing app, an accessible without that interface
        return None


class X11:
    """The real calls (an X11 session, python-xlib)."""

    def __init__(self) -> None:
        if not sys.platform.startswith("linux"):
            raise OSError("the Linux Background executor runs on Linux")
        from Xlib import X, display  # type: ignore[import-not-found]

        self.X = X
        self.d = display.Display()
        self.root = self.d.screen().root
        self.active = self.d.intern_atom("_NET_ACTIVE_WINDOW")

    def active_window(self) -> int:
        prop = self.root.get_full_property(self.active, self.X.AnyPropertyType)
        return int(prop.value[0]) if prop is not None and len(prop.value) else 0

    def cursor(self) -> tuple[int, int]:
        p = self.root.query_pointer()
        return (int(p.root_x), int(p.root_y))

    def process_started(self, pid: int) -> float:
        import psutil

        return float(psutil.Process(pid).create_time())

    def activate(self, window: int) -> bool:
        from Xlib import protocol  # type: ignore[import-not-found]

        ev = protocol.event.ClientMessage(
            window=window, client_type=self.active, data=(32, [2, self.X.CurrentTime, 0, 0, 0])
        )
        self.root.send_event(ev, event_mask=self.X.SubstructureRedirectMask | self.X.SubstructureNotifyMask)
        self.d.flush()
        return True
