"""Stale-state, target-drift and PID/HWND/URL epoch guards before every actuation (issue #1363).

Between reading the screen (`t_obs`) and acting on it (`t_act`) the world can move: the user switches windows, a
notification takes the focus, a tab closes, the app restarts, a layout shifts. A click or keystroke computed from
the old observation then lands somewhere else, worst of all text typed into the wrong app.

At observation time the observer captures an immutable `TargetEpoch`: the target's process (PID + its creation time,
so a restarted process with a recycled PID is not mistaken for the old one), its window (HWND / window id), its URL
or title, and the observation's sequence number. Immediately before dispatching any OS or DOM input, `validate_epoch`
re-reads those facts and raises:

- `StaleTarget` (``stale_target``): the process exited or was restarted, the window is gone, or the page navigated
  away since it was read;
- `OffTargetWindow` (``off_target_window``): keyboard input would go to another window than the one observed (the
  target's own dialogs, which belong to the same root window, are fine).

`rect_drifted` tells whether an element moved more than a tolerance since it was read, so the caller re-reads it
before clicking. A fact that cannot be read on this platform is not used to block (None never matches "changed").
Validation reads a handful of cached handles and costs well under a millisecond.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from alice.tools.base import ToolError

DRIFT_PX = 8  # an element that moved more than this many pixels is read again before it is clicked
# Inputs that go to the keyboard focus: these need the observed window in front, not just alive.
KEYBOARD_ACTIONS = frozenset({"type_text", "type_keys", "press_key", "hold_key", "type", "set_text", "press_enter"})


class GuardError(ToolError):
    kind = "guard"

    def __init__(self, message: str):
        super().__init__(f"{self.kind}: {message}")


class StaleTarget(GuardError):
    kind = "stale_target"


class OffTargetWindow(GuardError):
    kind = "off_target_window"


@dataclass(frozen=True)
class TargetEpoch:
    """What the action was computed against. Fields that could not be read are None."""

    pid: int | None
    process_create_time: float | None
    window_id: Any  # HWND on Windows, a window id elsewhere, the page object in a browser
    url_or_title: str
    obs_seq: int
    root_id: Any = None  # the root owner of window_id (dialogs a window opens share it)
    at: float = field(default_factory=time.monotonic)


class Probe(Protocol):
    """Reads the live facts an epoch is compared with."""

    def process_create_time(self, pid: int) -> float | None: ...
    def window_alive(self, window_id: Any) -> bool | None: ...
    def foreground(self) -> Any: ...  # the window id that receives keyboard input now
    def root(self, window_id: Any) -> Any: ...  # the window's root owner (a dialog -> its main window)
    def window_pid(self, window_id: Any) -> int | None: ...


def _create_time(pid: int) -> float | None:
    try:
        import psutil

        return float(psutil.Process(pid).create_time())
    except Exception:  # noqa: BLE001 - psutil.NoSuchProcess / AccessDenied: no such process (or not ours to read)
        return None


class NullProbe:
    """No window facts on this platform: only the process can be checked."""

    def process_create_time(self, pid: int) -> float | None:
        return _create_time(pid)

    def window_alive(self, window_id: Any) -> bool | None:
        return None

    def foreground(self) -> Any:
        return None

    def root(self, window_id: Any) -> Any:
        return window_id

    def window_pid(self, window_id: Any) -> int | None:
        return None


class WinProbe(NullProbe):
    """Windows: HWNDs through user32 (GetForegroundWindow, IsWindow, GetAncestor, GetWindowThreadProcessId)."""

    def __init__(self) -> None:
        import ctypes

        self._u32 = ctypes.windll.user32  # type: ignore[attr-defined]

    def window_alive(self, window_id: Any) -> bool | None:
        return bool(self._u32.IsWindow(int(window_id))) if window_id else None

    def foreground(self) -> Any:
        return int(self._u32.GetForegroundWindow() or 0) or None

    def root(self, window_id: Any) -> Any:
        return int(self._u32.GetAncestor(int(window_id), 3) or window_id) if window_id else None  # 3: GA_ROOTOWNER

    def window_pid(self, window_id: Any) -> int | None:
        import ctypes
        import ctypes.wintypes as wintypes

        if not window_id:
            return None
        pid = wintypes.DWORD()
        self._u32.GetWindowThreadProcessId(int(window_id), ctypes.byref(pid))
        return int(pid.value) or None


def default_probe() -> Probe:
    if sys.platform == "win32":
        try:
            return WinProbe()
        except Exception:  # noqa: BLE001 - user32 unavailable (a stripped-down environment)
            return NullProbe()
    return NullProbe()


def capture_epoch(probe: Probe, window_id: Any, url_or_title: str, obs_seq: int, pid: int | None = None
                  ) -> TargetEpoch:
    """The epoch of an observation of `window_id` (0/None: whatever is in front now)."""
    win = window_id or probe.foreground()
    pid = pid if pid is not None else (probe.window_pid(win) if win else None)
    return TargetEpoch(pid=pid, process_create_time=probe.process_create_time(pid) if pid else None, window_id=win,
                       url_or_title=url_or_title or "", obs_seq=obs_seq, root_id=probe.root(win) if win else None)


def validate_epoch(epoch: TargetEpoch | None, probe: Probe, action: str, *, url: str | None = None) -> None:
    """Raise StaleTarget / OffTargetWindow when acting now would not reach what was observed. `url`: the page's
    address now (browser observers); compared with the observed one, fragment ignored."""
    if epoch is None:
        return
    if epoch.pid:
        now = probe.process_create_time(epoch.pid)
        if now is None:
            raise StaleTarget(f"the target process (PID {epoch.pid}) exited after the screen was read "
                              f"(observation {epoch.obs_seq}); read the screen again")
        if epoch.process_create_time is not None and abs(now - epoch.process_create_time) > 0.001:
            raise StaleTarget(f"the target process (PID {epoch.pid}) was restarted after the screen was read "
                              f"(observation {epoch.obs_seq}); read the screen again")
    if epoch.window_id and probe.window_alive(epoch.window_id) is False:
        raise StaleTarget(f"the window '{epoch.url_or_title[:60]}' closed after the screen was read")
    if url is not None and epoch.url_or_title and _strip_fragment(url) != _strip_fragment(epoch.url_or_title):
        raise StaleTarget(f"the page changed from {epoch.url_or_title[:80]} to {url[:80]} after it was read")
    if action in KEYBOARD_ACTIONS and epoch.window_id:
        fg = probe.foreground()
        if fg and fg != epoch.window_id and probe.root(fg) != (epoch.root_id or epoch.window_id):
            raise OffTargetWindow(f"another window took the focus after the screen was read; {action} was not sent "
                                  f"(keys never go to the wrong app); read the screen again")


def _strip_fragment(url: str) -> str:
    return url.split("#", 1)[0].rstrip("/")


def rect_drifted(old: Any, new: Any, tolerance: int = DRIFT_PX) -> bool:
    """Did an element's (left, top, right, bottom) rect move or resize more than `tolerance` pixels?"""
    if not old or not new:
        return False
    return any(abs(float(a) - float(b)) > tolerance for a, b in zip(old, new))
