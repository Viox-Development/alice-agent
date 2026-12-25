"""What Background mode may do without ALICE's own mouse, and how `windows` works there without a window coming to the front (#1828).

- **Media keys** (pause, next, previous, volume) go to no window and into no text field, on any system. `media_keys` presses them
  for a call of `reflex` or `hands` that is nothing else.
- **`windows`** used to bring a window to the front for `navigate`, `switch_tab`, `focus` and an app that was open already.
  `windows` opens a page in the user's browser and leaves it behind their window where that can be done, and refuses the rest
  before anything has happened. It says that a page is open only when the browser's window shows it.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from typing import Any
from urllib.parse import quote_plus

from alice.modes import policy
from alice.modes.policy import BackgroundRefusalError, current_mode, guard
from alice.tools.base import ToolError, ToolResult

STAYS_BEHIND = frozenset({"list", "find", "minimize", "close"})  # of `windows`: nothing comes to the front with these
NEW_TAB = 2.0  # s a browser has to show its new tab
OPENED = 6.0  # s a page has to put its name into the window's title
MAC_BROWSERS = ("safari", "chrome", "firefox", "opera", "edge", "brave", "vivaldi", "yandex", "arc", "duckduckgo", "zen")
ELSE = ("ALICE's main model has a browser of her own (`browser`) that the user doesn't see: do it there, or give the request to the main model. "
        "Or ask the user to switch to Drive mode")


def _refuse(action: str, why: str) -> Exception:
    return BackgroundRefusalError("windows", action, f"{why}. Nothing was opened or moved")


# ------------------------------------------------------------------ the media keys
def only_media(keys: Any) -> list[str]:
    """The media keys, when these keys are nothing else. `keys`: "playpause volumeup", or a list of such."""
    from alice.extras.media import KEYS

    names = [k.lower() for part in ([keys] if isinstance(keys, str) else keys if isinstance(keys, (list, tuple)) else []) for k in str(part).split()]
    return names if names and all(n in KEYS for n in names) else []


def media_call(name: str, args: dict[str, Any]) -> list[str]:
    """The media keys a call of `reflex` or `hands` presses, when it does nothing else."""
    if name == "reflex":
        other = any(args.get(k) not in (None, "", []) for k in ("at", "text", "press_first", "inputs", "url"))
        return [] if other else only_media(args.get("keys"))
    steps = args.get("steps")
    if name != "hands" or not isinstance(steps, list) or args.get("repeat") or args.get("more"):
        return []
    out: list[str] = []
    for s in steps:
        names = only_media(s.get("keys")) if isinstance(s, dict) and s.get("do") == "key" and not (s.get("hold") or s.get("points") or s.get("until")) else []
        if not names:
            return []
        out += names
    return out


def media_keys(ctx: Any, tool: str, names: list[str]) -> ToolResult | None:
    """Presses them. None: this is not Background mode, or not only about them, and the tool goes on as ever."""
    from alice import feature_flags
    from alice.extras import media
    from alice.modes import step_confirm
    from alice.safety.killswitch import global_kill_switch

    if not names or current_mode(ctx) != "background" or not feature_flags.enabled("background_mode"):
        return None
    if skipped := step_confirm.gate(ctx, tool, "key", keys=" ".join(names)):
        return ToolResult(skipped)
    for n, name in enumerate(names):
        if global_kill_switch.aborted:
            raise ToolError(f"stopped by the user after {n} of {len(names)} keys")
        if why := media.tap(name):
            raise ToolError(f"the {name} key did nothing ({why})" + (f"; the {n} before it were pressed" if n else ""))
    return ToolResult(f"done: pressed {' '.join(names)}. It goes to whichever app plays, and to no window")


# ------------------------------------------------------------------ windows
def windows(ctx: Any, action: str, title: str | None, target: str | None) -> str | None:
    """`windows` in Background mode: what came of it. None: this action brings nothing to the front, do it as ever."""
    if action in STAYS_BEHIND or action in ("open", "navigate") and not target:
        return None
    if off := policy.off_here():
        raise BackgroundRefusalError("windows", action, off)
    if action == "open":
        return _open(ctx, str(target), title)
    if action == "navigate":
        from alice.tools.desktop import is_address

        words = str(target)
        address = words if "://" in words else f"https://{words}" if is_address(words) else f"https://www.google.com/search?q={quote_plus(words)}"
        return _page(ctx, action, address, title)
    if action == "switch_tab":
        raise _refuse(action, "another tab would come to the front with its window. Where you have a mouse of your own, click the tab itself with `hands`")
    raise _refuse(action, "this brings the window to the front, and in Background mode the user's own stays there. You don't need it in front: "
                          "work in it where it is")


def _open(ctx: Any, target: str, title: str | None) -> str | None:
    from alice.tools.desktop import DOWNLOAD_RX, running_window

    if re.match(r"https?://", target, re.I):
        if DOWNLOAD_RX.search(target.split("?", 1)[0]):
            return None  # fetched without a browser
        return _page(ctx, "open", target, title)
    if running := running_window(target):
        return f"already open: {running}. It was left where it is: in Background mode no window comes to the front"
    if sys.platform != "darwin":
        raise _refuse("open", "a program that starts comes to the front. Ask the user to open it, or to switch to Drive mode")
    from pathlib import Path

    from alice.tools.desktop import FILE_PATH_RX, missing_file

    path = Path(target).expanduser()
    if FILE_PATH_RX.match(target) and not path.exists():
        raise ToolError(missing_file(path))
    _mac_open([str(path.resolve())] if path.exists() else [target] if "://" in target else ["-a", target], "open", target)
    return f"opened behind the user's window: {target}"


def _mac_open(what: list[str], action: str, target: str) -> None:
    """`open -g`: macOS starts it, or gives it the page, and doesn't bring it to the front."""
    try:
        r = subprocess.run(["open", "-g", *what], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        raise _refuse(action, f"macOS did not open '{target}' ({type(e).__name__})") from e
    if r.returncode != 0:
        raise _refuse(action, f"macOS did not open '{target}' ({' '.join(r.stderr.split())[:200] or 'no reason given'})")


def _page(ctx: Any, action: str, url: str, title: str | None) -> str:
    if sys.platform == "darwin":
        from alice.safety.privacy import visible_windows

        front = next((w for w in visible_windows(fresh=True) or [] if w.foreground), None)
        if front is not None and any(b in front.process.lower() for b in MAC_BROWSERS):
            raise _refuse(action, f"the user is in the browser now, and the page would take the place of what they look at. {ELSE}")
        _mac_open([url], action, url)
        return f"opened in the user's default browser, behind their window: {url}. Look before you say what is on it"
    if sys.platform == "win32":
        return _by_her_own_keyboard(ctx, action, url, title)
    raise _refuse(action, f"on this system the browser would come to the front with the page. {ELSE}")


def _by_her_own_keyboard(ctx: Any, action: str, url: str, title: str | None) -> str:
    """Windows: a new tab, the address and Enter, by ALICE's own keyboard in the browser's window. A browser that is started or
    called with an address comes to the front by itself."""
    from alice.modes import drive, own
    from alice.tools.computer import press_keys, type_text
    from alice.tools.desktop import BLANK_TABS, browser_window_title, pick_window

    hand = own.hand_for(ctx)
    if hand is None:
        raise _refuse(action, f"without a mouse and keyboard of ALICE's own the browser would come to the front. {ELSE}")
    guard(ctx, "hands", "hands")  # is Background mode on at all
    name = title or browser_window_title()
    try:
        import pygetwindow as gw

        handle = int(getattr(pick_window(gw.getAllWindows(), name), "_hWnd", 0) or 0)
    except (ToolError, ImportError):
        handle = 0
    window = hand.api.root(handle) if handle else 0
    if not window or not hand.api.alive(window):
        raise _refuse(action, f"no window of {name} is open on the screen, and one that is started comes to the front. {ELSE}")
    if hand.api.foreground() == window:
        raise _refuse(action, f"the user is in {name} now, and the page would take the place of what they look at. {ELSE}")

    def blank(shown: str) -> bool:
        return any(b in shown.lower() for b in BLANK_TABS)

    def shows(when: Any, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not when(hand.api.title(window)):
            if time.monotonic() > end:
                return False
            time.sleep(0.05)
        return True

    began = hand.api.title(window)
    hand.turn_to(window)
    with drive.driving(ctx):
        press_keys("ctrl+t")
    # Until the new tab is there the address would go into the page, perhaps into a chat somebody is writing in
    if not blank(began) and not shows(lambda t: t != began, NEW_TAB):
        g = hand.api.gui(window)
        print("TRIAL no new tab: title", repr(hand.api.title(window)), "began", repr(began), "gui", g, [hand.api.cls(x) for x in g if x], "cls", hand.api.cls(window), "waits", shows(lambda t: t != began, 6), flush=True)
        raise _refuse(action, f"{name} took no new tab from ALICE's own keyboard. {ELSE}")
    tab = hand.api.title(window)
    with drive.driving(ctx):
        type_text(url)
        press_keys("enter")
    if not shows(lambda t: t not in (tab, began) and not blank(t), OPENED):
        raise ToolError(f"a new tab was opened in {name} behind the user's window and the address was typed, but it can't be seen that the page opened. "
                        "Look at the window before you say anything about it")
    return f"opened in a new tab of {name}, behind the user's window: {hand.api.title(window)}"
