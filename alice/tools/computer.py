"""Screen, mouse and keyboard control (pixel-level computer use).

Coordinates are always in the pixel space of the LAST screenshot (downscaled); the tool converts them to real
screen coordinates itself. pyautogui FAILSAFE is on: moving the mouse to the top-left corner of the screen
immediately aborts ALICE's mouse/keyboard actions.
"""

from __future__ import annotations

import contextlib
import math
import re
import sys
import threading
import time
from typing import Any, Callable

from alice.safety.killswitch import abortable_sleep, global_kill_switch, held_tracker, mouse_button_held
from alice.tools.base import COMPUTER, READ, Tool, ToolContext, ToolError, ToolResult, obj

_DPI_SET = False

_TRUE = {"true", "1", "yes", "on", "evet", "e"}
_FALSE = {"false", "0", "no", "off", "hayır", "hayir", "h", "", "none", "null"}


def as_bool(value: Any, name: str = "value") -> bool:
    """Convert a flag sent by the model to bool: the text "false" must not count as True (bool("false") is True)."""
    if value is None or isinstance(value, bool):
        return bool(value)
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
    raise ToolError(f"{name} must be true or false, got '{value}'")


def as_number(value: Any, name: str, kind: type = float) -> Any:
    """"120", 120.0 and similar values to a number; if that fails, raise a ToolError the model can fix."""
    if isinstance(value, bool):
        raise ToolError(f"{name} must be a number, got {value}")
    try:
        num = float(str(value).strip()) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        raise ToolError(f"{name} must be a number, got '{value}'") from None
    if not math.isfinite(num):
        raise ToolError(f"{name} must be a finite number, got '{value}'")
    return int(num) if kind is int else num


def _dpi_aware() -> None:
    """On Windows with display scaling (125%/150%), so that mss and pyautogui see the same pixels. The core calls it as it
    starts: Windows refuses once the process has asked for a window or a screen size (#1686)."""
    global _DPI_SET
    if _DPI_SET or sys.platform != "win32":
        return
    _DPI_SET = True
    try:
        import ctypes

        # A refusal is the number it returns, not an exception. The older call may still be taken then.
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) not in (0, None):
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def _pyautogui():
    _dpi_aware()
    try:
        import pyautogui
    except ImportError as e:
        from alice.deps import install_line

        raise ToolError(f"pyautogui is not installed: {install_line('computer')}") from e
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
    corners = _desktop_corners()
    if corners:
        pyautogui.FAILSAFE_POINTS = corners
    from alice.modes import own

    return own.wrap(pyautogui)  # ALICE's own mouse while she sends with it (#1747, #1827)


def mouse_position() -> tuple[int, int] | None:
    """Where the pointer is on the screen (physical pixels, as the screenshots); None when it can't be read. ALICE's own while
    she sends with that."""
    from alice.modes import own

    if (hand := own.current()) is not None and hand.at is not None:
        return hand.at
    try:
        if sys.platform == "win32":
            import ctypes
            import ctypes.wintypes as wintypes

            _dpi_aware()
            p = wintypes.POINT()
            return (int(p.x), int(p.y)) if ctypes.windll.user32.GetCursorPos(ctypes.byref(p)) else None
        x, y = _pyautogui().position()
        return int(x), int(y)
    except Exception:  # noqa: BLE001 - no display, no pyautogui: the pointer says nothing
        return None


def _unpark_mouse(x: int, y: int) -> bool:
    """If the mouse is parked in an emergency-stop corner when a task starts, move it to (x, y); return True
    if it did. This is not a "stop" request: in the general exam the mouse sat in a corner, so no key could
    be pressed during the first two tasks. A mouse moved into a corner during a task still stops it, as before."""
    pg = _pyautogui()
    px, py = pg.position()
    if not any(abs(px - cx) <= 1 and abs(py - cy) <= 1 for cx, cy in pg.FAILSAFE_POINTS):
        return False
    pg.FAILSAFE = False
    try:
        pg.moveTo(x, y)
    finally:
        pg.FAILSAFE = True
    return True


unpark_mouse = _unpark_mouse  # tests replace this with a fake (so the real mouse doesn't move)


def _desktop_corners() -> list[tuple[int, int]]:
    """Make the emergency-stop corners the corners of the whole desktop (all monitors). pyautogui uses the main
    monitor's corners: with a second monitor on the left, (0,0) falls between the two screens, and when the mouse
    rested there, typing got cancelled. Outside Windows this stays empty (pyautogui's own corners remain)."""
    if sys.platform != "win32":
        return []
    import ctypes

    windll = getattr(ctypes, "windll", None)  # missing when a test fakes the platform as win32
    if windll is None:
        return []
    m = windll.user32.GetSystemMetrics
    left, top, w, h = m(76), m(77), m(78), m(79)  # SM_X/YVIRTUALSCREEN, SM_CX/CYVIRTUALSCREEN
    if w <= 0 or h <= 0:
        return []
    right, bottom = left + w - 1, top + h - 1
    return [(left, top), (left, bottom), (right, top), (right, bottom)]


def _announce_frames(ctx: ToolContext, role: str = "brain") -> None:
    """The first screenshot that goes to a model provider says which one (#1380)."""
    router = getattr(ctx, "router", None)
    try:
        ref = router.model_for(role) if router is not None else ""
    except Exception:  # noqa: BLE001 - no model known: nothing to name
        ref = ""
    if ref:
        from alice.safety.privacy import announce_frames

        announce_frames(str(ref).split(":", 1)[0], emit=getattr(ctx, "emit", None))


def grab_screen(ctx: ToolContext, grid: bool = False, monitor: int = 1) -> tuple[str, str]:
    """Take a screenshot and save its scale to ctx.state. Returns (b64 png, description)."""
    _dpi_aware()
    try:
        import mss  # noqa: F401  (only checks that it is installed; screen_capture() opens it)
    except ImportError as e:
        from alice.deps import install_line

        raise ToolError(f"mss is not installed: {install_line('computer')}") from e
    from PIL import Image, ImageDraw

    from alice.telemetry import request
    from alice.tools.imaging import image_to_png_b64, screen_capture

    request.saw(ctx)
    with screen_capture() as sct:
        mons = sct.monitors
        if monitor >= len(mons):
            raise ToolError(f"there is no monitor {monitor}; there are {len(mons) - 1} monitors")
        mon = mons[monitor]
        shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    max_w = int(ctx.config.agent.get("screenshot_max_width", 1366))
    scale = img.width / max_w if img.width > max_w else 1.0
    if grid:
        # Draw the grid on the original image, labelled every 100 pixels in the downscaled space.
        d = ImageDraw.Draw(img)
        step = 100 * scale
        x = step
        while x < img.width:
            d.line([(x, 0), (x, img.height)], fill=(255, 0, 255), width=max(1, int(scale)))
            d.text((x + 2, 2), str(int(round(x / scale))), fill=(255, 0, 255))
            x += step
        y = step
        while y < img.height:
            d.line([(0, y), (img.width, y)], fill=(255, 0, 255), width=max(1, int(scale)))
            d.text((2, y + 2), str(int(round(y / scale))), fill=(255, 0, 255))
            y += step
    b64, scale = image_to_png_b64(img, max_w)
    _announce_frames(ctx)
    ctx.state["screen"] = {"scale": scale, "monitor": monitor, "left": mon["left"], "top": mon["top"],
                           "w": round(img.width / scale), "h": round(img.height / scale)}
    s = ctx.state["screen"]
    return b64, f"screenshot {s['w']}x{s['h']} (actual {img.width}x{img.height}, monitor {monitor})"


def _screen_signature(monitor: int = 1) -> Any:
    """Grayscale fingerprint of a monitor for post-action verification (issue #1362): compared before/after a mutating
    action to tell whether anything on screen changed. None when no capture is possible (headless, mss missing, no such
    monitor): the action is then recorded without a visual verdict instead of pretending it worked."""
    try:
        from PIL import Image

        from alice.tools.imaging import screen_capture

        with screen_capture() as sct:
            mons = sct.monitors
            if monitor < 0 or monitor >= len(mons):
                return None
            shot = sct.grab(mons[monitor])
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").convert("L")
    except Exception:  # noqa: BLE001 - verification is best-effort; an error just means "no evidence"
        return None


SCREEN_CONTEXTS = ("step", "change")
SETTLE_MAX = 1.5  # longest wait for the screen to settle before the change-triggered frame is taken


def screen_context(ctx: ToolContext) -> str:
    """[agent] screen_context: "step" (a screenshot when the model asks) or "change" (a frame with each action that
    changed the screen, #1556). Anything else reads as "step", today's behaviour."""
    agent = getattr(getattr(ctx, "config", None), "agent", None)
    mode = str((agent if isinstance(agent, dict) else {}).get("screen_context", "step") or "step").strip().lower()
    return mode if mode in SCREEN_CONTEXTS else "step"


def settle_screen(monitor: int = 1, max_wait: float = SETTLE_MAX, react: float = 0.3) -> tuple[float, bool | None]:
    """Wait until the monitor stops changing after an action (alice/reflex/diff_capture.py settle): returns as soon as
    it settles, or right after a short reaction window (`react`) when nothing moves. Returns (seconds waited, whether it
    changed); (0, None) when the screen cannot be captured."""
    try:
        from PIL import Image

        from alice.reflex.diff_capture import settle
        from alice.safety.killswitch import abortable_sleep, global_kill_switch
        from alice.tools.imaging import screen_capture

        with screen_capture() as sct:
            mons = sct.monitors
            if monitor < 0 or monitor >= len(mons):
                return 0.0, None
            mon = mons[monitor]

            def grab() -> Any:
                if global_kill_switch.aborted:
                    return None
                raw = sct.grab(mon)
                return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

            out = settle(grab, max_wait=max_wait, every=0.05, react=react,
                         sleep=lambda s: abortable_sleep(s, time.sleep, time.monotonic),
                         aborted=lambda: global_kill_switch.aborted)
        return float(out["elapsed"]), bool(out["changed"])
    except Exception:  # noqa: BLE001 - no capture (headless, mss missing): no frame, the action result stands alone
        return 0.0, None


def to_real(ctx: ToolContext, x: float, y: float) -> tuple[int, int]:
    s = ctx.state.get("screen")
    if not s:
        raise ToolError("take action=screenshot first; coordinates are given relative to the screenshot")
    return int(s["left"] + x * s["scale"]), int(s["top"] + y * s["scale"])


PASTE_OVER = 40  # characters: longer or multi-line text is pasted from the clipboard, not typed key by key


def send_unicode(text: str, pace: float = 0.01) -> bool:
    """Windows: send the characters as Unicode rather than key codes (SendInput, KEYEVENTF_UNICODE). Independent of
    the keyboard layout: pyautogui pressed keys by the US layout, so on a Turkish Q keyboard typing '1234*5678='
    lost the '*'. Returns False outside Windows (the caller types another way). `pace`: seconds after each character."""
    if sys.platform != "win32":
        return False
    from alice.modes import own

    if own.typed(text, 0.0, lambda: send_unicode(text, pace)):
        return True
    import ctypes
    import ctypes.wintypes as wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    unicode_flag, keyup = 0x0004, 0x0002
    units = memoryview(text.encode("utf-16-le")).cast("H")  # an emoji is two of them
    for unit in units:
        events = (INPUT * 2)()
        for n, flags in enumerate((unicode_flag, unicode_flag | keyup)):
            events[n].type = 1  # INPUT_KEYBOARD
            events[n].ki = KEYBDINPUT(0, unit, flags, 0, 0)
        ctypes.windll.user32.SendInput(2, ctypes.byref(events), ctypes.sizeof(INPUT))
        time.sleep(pace)
    return True


def notch() -> int:
    """What pyautogui's scroll takes for one notch of the wheel: 120 on Windows, a click on X11, some lines on macOS."""
    return {"win32": 120, "darwin": 5}.get(sys.platform, 1)


def type_text(text: str, interval: float = 0.01) -> None:
    """interval: seconds between typed characters (the Drive speed, #1375)."""
    from alice.modes import own

    text = text.replace("\r\n", "\n").replace("\r", "\n")  # a bare "\r" typed key by key is Enter

    if own.typed(text, 0.0, lambda: type_text(text, interval)):
        return
    pg = _pyautogui()
    short = "\n" not in text and len(text) <= PASTE_OVER
    if short and not text.isascii() and send_unicode(text):
        return  # "ışık" needs no clipboard, and the picture or file copied there stays
    if short and text.isascii():
        # Letters, digits and spaces are on the same keys in every layout; symbols ('*', '=', '@') are not: they go as Unicode.
        if all(c.isalnum() or c == " " for c in text) or not send_unicode(text):
            pg.write(text, interval=interval)
        return
    # Turkish characters can't be typed with pyautogui.write; multi-line/long text also vanishes when typed key by key
    # (typing lines 1-10 one by one into Notepad left only "9, 10" in the file): paste from the clipboard.
    try:
        import pyperclip
    except ImportError as e:
        raise ToolError("non-ASCII text needs pyperclip") from e
    old = None
    try:
        old = pyperclip.paste()
    except Exception:  # noqa: BLE001
        pass
    pyperclip.copy(text)
    pg.hotkey("command" if sys.platform == "darwin" else "ctrl", "v")
    # The target app may handle the paste late (a busy tab, WhatsApp): if the clipboard is restored too early, the
    # user's old clipboard (possibly a password) gets pasted.
    time.sleep(0.5)
    if old is not None:  # "": it was empty, or had a picture or files, which are gone: the typed text must not stay either
        try:
            pyperclip.copy(old)
        except Exception:  # noqa: BLE001
            pass


def split_keys(keys: str, alias: dict[str, str] | None = None) -> list[str]:
    """Split a combination such as 'ctrl+shift+t' into key names (lower case, spaces dropped, aliases applied).
    A '+' standing where a key is expected, with no key name right after it, is the plus key itself: 'ctrl++' is
    ctrl and plus (zoom in), '+' alone is plus. Splitting on every '+' dropped it, so 'ctrl++' pressed only ctrl
    and '+' pressed nothing. A doubled separator between two names stays a typo: 'alt++tab' is alt and tab."""
    names: list[str] = []
    want_key = True
    toks = re.findall(r"\+|[^+]+", keys.replace(" ", "").lower())
    for i, tok in enumerate(toks):
        if tok == "+":
            nxt = toks[i + 1] if i + 1 < len(toks) else "+"
            if not want_key or nxt != "+":
                want_key = True  # a separator (or a doubled one before the next key name)
                continue
        names.append((alias or {}).get(tok, tok))
        want_key = False
    return names


# What models call the keys. pyautogui drops a name it doesn't know and presses the rest: "ArrowDown" did nothing and
# "meta+r" typed an r.
KEY_NAMES = {"control": "ctrl", "windows": "win", "return": "enter", "esc": "escape", "del": "delete", "ins": "insert",
             "pgup": "pageup", "pgdn": "pagedown", "page_up": "pageup", "page_down": "pagedown", "spacebar": "space",
             "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "caps": "capslock",
             **({"cmd": "command", "meta": "command", "super": "command"} if sys.platform == "darwin" else
                {"cmd": "ctrl", "command": "ctrl", "meta": "win", "super": "win", "option": "alt"})}


def _by_her_own_hand(names: list[str], seconds: float | None, rest: Any, other: Callable[[], Any]) -> bool:
    """The keys by ALICE's own keyboard, where she sends with that (alice/modes/own/). False: the caller presses them."""
    from alice.modes import own

    if (hand := own.current()) is None:
        return False
    if (codes := getattr(hand, "codes", None)) is not None:  # X11 (#1827)
        vks = codes(names)
    else:
        from pyautogui import _pyautogui_win as pw

        vks = [pw.keyboardMapping.get(n) for n in names]
    if not names or not all(vks):
        return False  # the caller says which name is wrong
    return own.pressed(names, vks, seconds, rest, other)


def _media_key(names: list[str]) -> bool:
    """A media or volume key, sent as one. As a hardware scan code it would be a letter (play is the G key's code with a mark in
    front), and pyautogui has no such keys on macOS and Linux and says nothing about it."""
    from alice.extras import media

    if len(names) != 1 or names[0] not in media.KEYS:
        return False
    if why := media.tap(names[0]):
        raise ToolError(f"the {names[0]} key: {why}")
    return True


def press_keys(keys: str) -> None:
    if _by_her_own_hand(split_keys(keys, KEY_NAMES), None, None, lambda: press_keys(keys)) or _media_key(split_keys(keys, KEY_NAMES)):
        return
    pg = _pyautogui()
    parts = split_keys(keys, KEY_NAMES)
    if not parts:
        raise ToolError("no key given")
    known = getattr(pg, "KEYBOARD_KEYS", None)
    if isinstance(known, (list, tuple, set, frozenset)):
        wrong = [p for p in parts if p not in known and len(p) > 1]
        if wrong:
            raise ToolError(f"unknown key: {', '.join(wrong)}; nothing was pressed")
    with global_kill_switch.own_esc(parts):
        if len(parts) == 1:
            pg.press(parts[0])
        else:
            pg.hotkey(*parts)


# Windows: keys go out as hardware scan codes (see press_keys_game). Tests turn it off.
SCANCODES = sys.platform == "win32"
_EXTENDED_VK = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0xA3, 0xA5}


LONGEST_HOLD = 60.0  # s: as long as a step of `hands` may ask (hands.MAX_SECONDS)
LATE, AGAIN = 0.5, 0.033  # s until a held key repeats itself, and between two repeats, as on a keyboard


def _hold(seconds: float) -> None:
    abortable_sleep(seconds, time.sleep, time.monotonic)


def unknown_keys(names: list[str]) -> list[str]:
    """Which of these no key is called."""
    known = getattr(_pyautogui(), "KEYBOARD_KEYS", None)
    return [n for n in names if n not in known] if isinstance(known, (list, tuple, set, frozenset)) else []


def _scan_codes(names: list[str]) -> tuple[list[int], Callable[[int, bool], None]]:
    """Windows: the keys, and what sends one of them down or up as a hardware scan code."""
    import ctypes
    import ctypes.wintypes as wintypes

    from pyautogui import _pyautogui_win as pw

    vks = []
    for n in names:
        vk = pw.keyboardMapping.get(n)
        if not vk:
            raise ToolError(f"unknown key: {n}")
        vks.append(vk)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]

    def send(vk: int, up: bool) -> None:
        flags = 0x0008 | (0x0002 if up else 0)  # KEYEVENTF_SCANCODE (| KEYUP)
        if vk & 0xFF in _EXTENDED_VK:
            flags |= 0x0001  # KEYEVENTF_EXTENDEDKEY: arrows, Home/End... share scan codes with the numpad
        scan = user32.MapVirtualKeyW(vk & 0xFF, 0)
        inp = INPUT(type=1, u=_U(ki=KEYBDINPUT(0, scan, flags, 0, None)))
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    return vks, send


def key_down(name: str) -> Callable[[], None]:
    """Press one key and keep it down; what comes back lifts it, once. The kill switch and the user's own hand lift it
    without that (alice/tools/held.py)."""
    from alice.modes import own

    if (hand := own.current()) is not None and name in hand.HOLDS:
        return hand.hold(name)
    if not SCANCODES:
        pg = _pyautogui()
        held_tracker.track_key_down(name)
        pg.keyDown(name)
        if name not in held_tracker.held_keys:  # double Esc came between the two
            pg.keyUp(name)

        def up() -> None:
            if name in held_tracker.held_keys:
                held_tracker.track_key_up(name)
                pg.keyUp(name)

        return up
    (vk,), send = _scan_codes([name])
    once = threading.Lock()

    def release() -> None:
        if once.acquire(blocking=False):
            held_tracker.unregister_callback(release)
            send(vk, True)

    held_tracker.register_callback(release)
    send(vk, False)
    if once.locked():  # double Esc came between the two lines above: its "up" went out before the "down"
        send(vk, True)

    def again() -> None:
        if not once.locked():
            send(vk, False)
            if once.locked():
                send(vk, True)

    release.again = again  # type: ignore[attr-defined]
    return release


def press_keys_game(keys: str, seconds: float | None = None, rest: Callable[[float], Any] = _hold,
                    clock: Callable[[], float] = time.monotonic) -> None:
    """Press keys as hardware scan codes (Windows). Games read raw input/DirectInput and ignore the virtual-key
    events pyautogui sends; scan codes reach them like a real keyboard. seconds: hold that long (None = a tap).
    rest: the wait while they are down; what it raises lifts them. clock: the time rest waits by, which ends the
    repeats of a held key when the hold is over, also where rest wakes late.
    Elsewhere: pyautogui (press_keys / hold_keys)."""
    if _by_her_own_hand(split_keys(keys, KEY_NAMES), seconds, None if rest is _hold else rest,
                        lambda: press_keys_game(keys, seconds, rest, clock)) or _media_key(split_keys(keys, KEY_NAMES)):
        return
    if not SCANCODES:
        if seconds is None:
            press_keys(keys)
        else:
            hold_keys(keys, seconds, *(() if rest is _hold else (rest,)))
        return
    names = split_keys(keys, KEY_NAMES)
    if not names:
        raise ToolError("no key given")
    vks, send = _scan_codes(names)

    hold = 0.06 if seconds is None else max(0.03, min(float(seconds), LONGEST_HOLD))

    def release() -> None:  # the kill switch can lift scan-code keys itself: pyautogui's keyUp would not reach a game
        for vk in reversed(vks):
            send(vk, True)

    held_tracker.register_callback(release)  # registered before the key goes down: an abort never misses it (#1378)
    with global_kill_switch.own_esc(names):
        try:
            for vk in vks:
                send(vk, False)
            end = clock() + hold
            if hold > LATE:  # a key held on a keyboard repeats itself, and a held arrow or backspace is held for that
                rest(LATE)
                left = hold - LATE
                while left > 0 and clock() < end and not global_kill_switch.aborted:
                    send(vks[-1], False)
                    rest(min(left, AGAIN))
                    left -= AGAIN
            else:
                rest(hold)
        finally:
            held_tracker.unregister_callback(release)
            release()


def hold_keys(keys: str, seconds: float, rest: Callable[[float], Any] = _hold) -> None:
    """Hold keys such as 'shift+w' down together, then release them in reverse order: running, walking in games.
    The kill switch (double Esc) or Stop releases them at once and cuts the wait short (#1378)."""
    if _by_her_own_hand(split_keys(keys, KEY_NAMES), seconds, None if rest is _hold else rest, lambda: hold_keys(keys, seconds, rest)):
        return
    pg = _pyautogui()
    alias = {"control": "ctrl", "win": "win", "windows": "win", "return": "enter", "esc": "escape"}
    parts = split_keys(keys, alias)
    if not parts:
        raise ToolError("no key given")
    for k in parts:
        held_tracker.track_key_down(k)  # known to the kill switch before they are pressed down
    try:
        for k in parts:
            pg.keyDown(k)
        rest(max(0.05, min(float(seconds), LONGEST_HOLD)))
    finally:
        for k in reversed(parts):
            pg.keyUp(k)
            held_tracker.track_key_up(k)


def ask_first(ctx: ToolContext, action: str, at: Any = None, keys: str = "", name: str = "", role: str = "",
              text: str = "") -> None:
    """Quit and permanent-delete keys (#1379), a button that sends, pays or deletes, a password field: the user's yes
    first, or a ToolError. at: the point on the real screen (of a drag, where it ends). name, role: of the element, where
    the caller knows them; else what the system says is at the point. Where it says nothing (a canvas, a game) nothing is
    asked, as with hands. text: of a type, whose new lines ALICE's own hand presses as Enter."""
    from alice.safety import asked
    from alice.safety.gate import SafetyGate
    from alice.tools import hands

    if action not in ("screenshot", "wait", "cursor_position"):  # an app the user keeps from her is black in the picture
        hands.kept_away(ctx, hands.Step(action, [] if at is None or action in ("key", "type") else [tuple(at)]))
    if action == "key":
        verdict = hands.check_key(ctx, keys)
    elif action == "type":
        if not name and not role:
            name, role = hands.typing_into()
        verdict = SafetyGate().check("type", label=name, role=role)
        from alice.modes import own

        # Her own hand presses Enter for a new line (the other way pastes it): that may send what is written
        if verdict.allowed and ("\n" in text or "\r" in text) and own.hand_for(ctx) is not None:
            verdict = hands.check_key(ctx, "enter")
    elif action in ("click", "double_click", "right_click", "middle_click", "drag"):
        if not name and at is not None:
            name, role = hands.under(*at)
        verdict = SafetyGate().check(action, label=name, role=role)
    else:
        return
    from alice.modes import own
    from alice.reflex.observers import foreground_title

    asked.must_pass(ctx, verdict, "" if own.hand_for(ctx) is not None else foreground_title(),
                    hands.place_of(ctx, None if action in ("key", "type") else at) if verdict.needs_confirmation else "")


class Computer(Tool):
    name = "computer"
    description = (
        "Takes screenshots and uses the mouse and keyboard one action at a time.\n"
        "- Consult a screenshot (action=screenshot) before you click: x,y are pixels of that image. "
        "Don't guess coordinates. Aim at the center of the element, not its edge.\n"
        "- If a click did nothing, wait, take a new screenshot and adjust the place instead of "
        "repeating it.\n"
        "- Prefer reflex for screen work, browser for web pages, ui_act for listed elements, "
        "computer_task when reflex can't. Clicking by coordinates is the last resort.\n"
        "- For 'what is on the screen' one screenshot is enough."
    )
    parameters = obj({
        "action": {"type": "string", "enum": ["screenshot", "click", "double_click", "right_click", "middle_click",
                                              "move", "drag", "scroll", "type", "key", "wait", "cursor_position"],
                   "description": "screenshot | click/double_click/right_click/middle_click/move: x,y | drag: from x,y "
                   "to to_x,to_y | scroll: amount over x,y | type: type text | key: press the keys combination | "
                   "wait: wait seconds | cursor_position."},
        "x": {"type": "number", "description": "Horizontal pixel in the last screenshot."},
        "y": {"type": "number", "description": "Vertical pixel in the last screenshot."},
        "to_x": {"type": "number", "description": "End x for drag."},
        "to_y": {"type": "number", "description": "End y for drag."},
        "text": {"type": "string", "description": "Text to type for type (non-ASCII characters such as Turkish letters work)."},
        "keys": {"type": "string", "description": "Key or combination for key, e.g. 'enter', 'ctrl+s', 'alt+tab'."},
        "amount": {"type": "integer", "description": "Notches for scroll; positive down, negative up. Default 5."},
        "seconds": {"type": "number", "description": "Seconds for wait, at most 30. Default 1."},
        "grid": {"type": "boolean", "description": "Draw a coordinate grid on the screenshot (for precise clicks)."},
        "monitor": {"type": "integer", "description": "1 main monitor, 2 second, 0 all side by side. Default: the one of your last screenshot, else 1."},
        "screenshot_after": {"type": "boolean", "description": "Return a new screenshot after the action."},
    }, ["action"])
    risk = COMPUTER

    def risk_for(self, args: dict[str, Any]) -> str:
        return READ if args.get("action") in ("screenshot", "cursor_position", "wait") else COMPUTER

    def run(self, ctx: ToolContext, action: str, x: float | None = None, y: float | None = None,
            to_x: float | None = None, to_y: float | None = None, text: str | None = None,
            keys: str | None = None, amount: int = 5, seconds: float = 1.0, grid: bool = False,
            monitor: int | None = None, screenshot_after: bool = False) -> ToolResult:
        from alice.modes.policy import guard

        guard(ctx, "computer", action)  # Guide mode: no mouse or keyboard input at all (#1366)
        point = None
        if x is not None and y is not None and action not in ("screenshot", "cursor_position", "wait"):
            try:
                point = tuple(round(v) for v in to_real(ctx, as_number(x, "x"), as_number(y, "y")))
            except (ToolError, KeyError, TypeError, ValueError):
                point = None
        from alice.hud import views
        from alice.modes import dry_run

        # If the HUD is open, the pointer goes to the target now, while the checks below run (#1597).
        aimed = point is not None and action not in ("type", "key") and not dry_run.active(ctx)
        with views.Aim(*(point or (0, 0)), action, on=aimed) as aim:
            return self._run(ctx, aim, point, action, x, y, to_x, to_y, text, keys, amount, seconds, grid, monitor,
                             screenshot_after)

    def _run(self, ctx: ToolContext, aim: Any, point: tuple[int, int] | None, action: str, x: Any, y: Any, to_x: Any,
             to_y: Any, text: Any, keys: Any, amount: Any, seconds: Any, grid: Any, monitor: Any,
             screenshot_after: Any) -> ToolResult:
        from alice.modes.dry_run import intercept

        previewed = intercept(ctx, "computer", action, text=str(text or ""), keys=str(keys or ""), point=point)
        if previewed is not None:  # Dry run: recorded and shown on the HUD, nothing sent (#1374)
            return ToolResult(previewed)
        if monitor is None:  # the one the last screenshot was of: x and y belong to it
            monitor = (ctx.state.get("screen") or {}).get("monitor", 1)
        monitor = as_number(monitor, "monitor", int)
        if monitor < 0:
            raise ToolError(f"monitor must be 0 or positive, got {monitor}")
        screenshot_after = as_bool(screenshot_after, "screenshot_after")
        x, y, to_x, to_y = (None if v is None else as_number(v, n) for v, n in
                            ((x, "x"), (y, "y"), (to_x, "to_x"), (to_y, "to_y")))
        from alice.reflex.verify import needs_gate, outcome_line, unverified, verify_visual
        from alice.safety import asked

        end = None
        if action == "drag" and to_x is not None and to_y is not None:
            end = tuple(round(v) for v in to_real(ctx, to_x, to_y))
        try:
            ask_first(ctx, action, end or point, str(keys or ""), text=str(text or ""))
        except ToolError as e:
            return ToolResult(str(e), is_error=True)
        gated = needs_gate(action)  # only a mutating action needs proof that it did something
        ctx.state["last_outcome"] = None  # never leave a stale verdict from an earlier action
        before = _screen_signature(monitor) if gated else None
        from alice.modes import drive
        from alice.telemetry import request

        acting = action not in ("screenshot", "wait", "cursor_position")
        pace = drive.speed(ctx.config)
        aim.settle(pace.preview)  # what is still missing of the preview, as long as the Drive speed says
        # Drive mode (#1375): refused when off in the settings or after the user took over; watched while it runs.
        with drive.driving(ctx) if acting else contextlib.nullcontext():
            if action == "screenshot":
                b64, desc = grab_screen(ctx, grid=as_bool(grid, "grid"), monitor=monitor)
                return ToolResult(desc, images=[b64])
            if action == "wait":
                seconds = as_number(1.0 if seconds is None else seconds, "seconds")
                seconds = max(0.0, min(seconds, 30.0))
                from alice.safety.killswitch import abortable_sleep

                abortable_sleep(seconds, time.sleep, stopped=ctx.cancelled)  # Stop and Esc twice end it
                msg = f"waited {seconds:g} s"
            elif action == "cursor_position":
                pg = _pyautogui()
                px, py = pg.position()
                s = ctx.state.get("screen") or {"scale": 1.0, "left": 0, "top": 0}
                return ToolResult(f"cursor: ({(px - s['left']) / s['scale']:.0f}, {(py - s['top']) / s['scale']:.0f}) in screenshot space")
            elif action == "type":
                if text is None:
                    raise ToolError("type needs text")
                text = str(text)
                request.acted(ctx)
                type_text(text, interval=pace.type_interval)
                msg = f"typed {len(text)} characters"
            elif action == "key":
                if not keys:
                    raise ToolError("key needs keys")
                keys = str(keys)
                request.acted(ctx)
                press_keys(keys)
                msg = f"key: {keys}"
            else:
                pg = _pyautogui()
                if x is None or y is None:
                    raise ToolError(f"{action} needs x and y")
                rx, ry = to_real(ctx, x, y)
                request.acted(ctx)  # after the preview: that wait is part of the time to the click (#1584)
                if action in ("click", "double_click", "right_click", "middle_click"):
                    button = {"right_click": "right", "middle_click": "middle"}.get(action, "left")
                    with drive.clear_of_bar((rx, ry)):
                        pg.click(rx, ry, clicks=2 if action == "double_click" else 1, button=button, interval=0.08)
                elif action == "move":
                    pg.moveTo(rx, ry, duration=0.1)
                elif action == "drag":
                    if to_x is None or to_y is None:
                        raise ToolError("drag needs to_x and to_y")
                    tx, ty = to_real(ctx, to_x, to_y)
                    with drive.clear_of_bar((rx, ry), (tx, ty)):
                        pg.moveTo(rx, ry)
                        with mouse_button_held("left"):  # an abort during the drag lifts the left button
                            pg.dragTo(tx, ty, duration=0.4, button="left")
                elif action == "scroll":
                    pg.moveTo(rx, ry)
                    # Down is positive for the model, as in hands and browser; for the wheel it is negative.
                    pg.scroll(-as_number(5 if amount is None else amount, "amount", int) * notch())
                msg = f"{action} ({x:.0f},{y:.0f})"
        from alice import actionlog

        actionlog.log_screen("computer", asked.take_sends())  # the input is in: a later error must not lose the send
        # Post-action verification (issue #1362): a pixel action is only "verified" when the screen really changed.
        # An unchanged screen or a missing capture is "unverified" and the exact reason is added to the reply, so
        # the caller never reads a plain "click (10,20)" as success.
        note = ""
        follow = acting and screen_context(ctx) == "change" and not screenshot_after
        if follow:
            # Change-triggered frame (#1556): wait for the screen to settle before checking the outcome, so a slow menu
            # or page load is judged on its end state and the frame shows it.
            settle_screen(monitor)
        unchanged = False  # compared before and after, and nothing moved
        if gated:
            after = _screen_signature(monitor) if before is not None else None
            if before is not None and after is not None:
                outcome = verify_visual(action, before=before, after=after)
                unchanged = not outcome.verified
            else:
                outcome = unverified(action, f"no screen capture was available to verify {action}")
            ctx.state["last_outcome"] = outcome
            note = outcome_line(outcome)
        tail = f"\n{note}" if note else ""
        if screenshot_after:
            time.sleep(0.4)
            b64, desc = grab_screen(ctx, monitor=monitor)
            return ToolResult(f"{msg}\n{desc}{tail}", images=[b64])
        if follow:
            if unchanged:
                # Nothing changed: the last frame the model has is still true, so no new image is sent.
                return ToolResult(f"{msg}{tail}\nscreen unchanged; no new screenshot")
            b64, desc = grab_screen(ctx, monitor=monitor)
            return ToolResult(f"{msg}\n{desc} (taken after the screen settled){tail}", images=[b64])
        return ToolResult(f"{msg}{tail}")


# With [computer_use] stream_commands it is no slow fallback any more (alice/flow.py): the first words above would keep the model from it.
FLOWING_TASK = (
    "Does a longer job on the screen by itself, looking and acting until it is finished: several windows or pages, a form over "
    "many screens, copying from one app to another, a place with nothing readable to click. Each command is done while the next "
    "one is written.\n"
    "- Give the whole job in goal, with every name, text and number, and what is to be seen when it is done.\n"
    "- One or two clicks: reflex. Opening apps, files, commands: their own tools. Games: game. Only one runs at a time; don't start "
    "it again while it runs.\n"
    "- It stops before what can't be undone and at logins, passwords and payments; tell the user what is left for them.")


class ComputerTask(Tool):
    name = "computer_task"
    description = (
        "SLOW fallback: does multi-step screen work with a large model that looks at screenshots (5-15 s per "
        "step, takes minutes). For screen work use reflex first: it is multi-step too (typing, shortcuts, save "
        "dialogs, menus) at ~1 s per step. Typing into Notepad and saving once took 9 minutes with this tool.\n"
        "- Use it: when reflex says needs_help, or for interfaces with no readable elements/text on screen.\n"
        "- Don't use it for: what reflex can do, opening apps (windows open), file or command work (file "
        "tools, run_command). Only one task runs at a time; don't start it again while it runs."
    )
    parameters = obj({
        "goal": {"type": "string", "description": "The job to do, as the user asked it, with names, clear and "
                 "complete. E.g. 'Open the Render settings in Blender's interface'."},
        "monitor": {"type": "integer", "description": "Monitor to work on (1, 2...). Empty: the foreground window's monitor."},
        "max_steps": {"type": "integer", "description": "Maximum steps. Default 30."},
    }, ["goal"])
    risk = COMPUTER

    def run(self, ctx: ToolContext, goal: str, max_steps: int = 30, monitor: int = 0) -> ToolResult:
        from alice.computer_agent import ComputerAgent, Screen, router_asker
        from alice.modes.policy import guard

        guard(ctx, "computer_task", "run")  # a screen agent that acts: never in Guide mode (#1366)
        from alice.modes import dry_run

        # Only a preview is stopped here. "Ask before each step" asks for each of its actions (Screen.act): one Allow
        # for the job used to stand for up to 60 clicks and keys.
        if dry_run.active(ctx):
            return ToolResult(dry_run.intercept(
                ctx, "computer_task", "run", target=goal,
                note="the slow screen agent cannot plan without acting; use reflex for a step preview") or "")
        from alice.modes import drive
        from alice.modes.policy import current_mode

        if current_mode(ctx) == "drive":
            drive.before_input(ctx)  # Drive off in the settings, or the user took over: no screen agent (#1375)

        if ctx.router is None:
            raise ToolError("no model router")
        from alice.computer_agent import _RUNNING, log_line
        from alice.flow import for_log

        from alice.hud import views

        from alice.safety.readiness import preflight

        blocked = preflight(ctx.config, ctx.router, goal=goal)  # #1380: missing permission / excluded app, up front
        if blocked:
            raise ToolError(blocked)
        if not _RUNNING.acquire(blocking=False):
            return ToolResult("a screen task is already running; wait for it to finish, don't start the same job again.", is_error=True)
        try:
            log_line(f"started: {goal}")
            views.task_step(1)

            def emit(s: str) -> None:
                ctx.emit(s)
                log_line(for_log(s))
                if m := re.match(r"(\d+)\. ", s):  # step finished: the model is now thinking about the next one
                    views.task_step(int(m.group(1)) + 1)

            from alice.feature_flags import enabled

            steps = max(1, min(as_number(max_steps or 30, "max_steps", int), 60))
            role = str(ctx.config.agent.get("computer_role", "vision"))
            if enabled("stream_commands", ctx.config) and not monitor:
                from alice.flow import Desk, FlowAgent, router_ask

                res = FlowAgent(Desk(ctx), router_ask(ctx.router, role), emit=emit, stop=ctx.cancelled,
                                hear=lambda: drive.hear_out(ctx)).run(goal, max_steps=steps)
                log_line(f"finished: {res.status}: {res.summary}")
                return ToolResult(res.report(), is_error=res.status == "error")
            agent = ComputerAgent(Screen(ctx, monitor=max(0, as_number(monitor or 0, "monitor", int))),
                                  router_asker(ctx.router, role),
                                  emit=emit, stop=ctx.cancelled, hear=lambda: drive.hear_out(ctx))
            res = agent.run(goal, max_steps=steps, max_seconds=max(180.0, steps * 6.0))  # a step takes about five seconds
            log_line(f"finished: {res.status}: {res.summary}")
        finally:
            views.task_end()
            _RUNNING.release()
        return ToolResult(res.report(), is_error=res.status in ("error",))


def _go_to(ctx: ToolContext, number: int) -> str:
    """ALICE works on this monitor from now on; what she is told of it."""
    from alice.modes import own
    from alice.tools import screens, stale

    there = screens.monitors()
    if not 1 <= number < len(there):
        raise ToolError(f"there is no screen {number}: " + ("the user has one" if len(there) <= 2 else f"they are 1 to {len(there) - 1}"))
    window = screens.SCREENS.go(number, there)
    if (seen := stale.seen_by(ctx)) is not None:
        seen.acted()  # the pictures up to now are of the other one
    if window is not None and (hand := own.hand_for(ctx)) is not None:
        hand.turn_to(window.handle)  # her keyboard and the names she looks for; the user's window stays in front
    title = screens.shown(window) if window is not None else ""
    return (f"You are on screen {number} ({screens.side(there, number)}) now" + (f', where "{title}" is in front' if title else "")
            + ". The newest picture and every point from now on are of that one. Nothing was clicked.")


class Look(Tool):
    """A close-up for a model that sees the screen but not its small print (#1605)."""

    name = "look"
    description = (
        "Zooms in on one part of the screen: a close-up of the monitor you are on, at full "
        "resolution, so small text and fine detail are legible.\n"
        "- Use it when text or icons in the picture you have are too small to read or tell apart and "
        "the answer depends on it. Not for what you can already read, nor before every click: it "
        "costs one more answer.\n"
        "- A reading aid only, it clicks nothing. To act on what you read, call reflex with the name "
        "as written there, or as it looks, and its point in the whole screen picture; to show it, "
        "draw, which with picture = \"close_up\" takes a place in this picture.\n"
        "- If it is still unclear, say so instead of guessing."
    )
    parameters = obj({
        "box": {"type": "array", "items": {"type": "number"}, "description": "The part to see, as [top, left, bottom, right], "
                "each 0-1000 of the whole screen picture. Keep it tight: the smaller the box, the sharper the picture."},
        "screen": {"type": "integer", "description": "Only when what they want is on another monitor: go to the one with this number. You get "
                   "its picture (without a box the whole of it), and work there from now on."},
    }, [])
    risk = READ

    def run(self, ctx: ToolContext, box: Any = None, screen: Any = None) -> ToolResult:
        from alice.reflex import close_up
        from alice.tools import screens

        gone = ""
        if screen is not None and (screens.several() or box is None):
            gone = _go_to(ctx, as_number(screen, "screen", int))
            if box is None:
                if isinstance(ctx.state.get("close_looks"), list):  # a live model gets the whole picture with every result
                    return ToolResult(gone)
                from alice.voice.live import screen_frame

                _announce_frames(ctx)
                return ToolResult(gone, images=[p for p in [screen_frame(1920)] if p])
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            raise ToolError("box is [top, left, bottom, right], each 0-1000 of the picture")
        from alice.tools import hands

        there, _n = hands.the_screen() if gone else hands.pictured(ctx)
        try:
            part = there.within(*(as_number(v, "box") for v in box))
        except ValueError as e:
            raise ToolError(str(e)) from e
        jpeg = close_up.jpeg(close_up.capture(part))
        close_up.keep(ctx, part)
        said = f"{gone} a close-up of that part of the screen, as it is now. Nothing was clicked.".strip()
        eyes = ctx.state.get("close_looks")
        if isinstance(eyes, list):  # a live model asked: the picture goes to it with this result (voice/one_model.py)
            eyes.append(jpeg)
            return ToolResult(said)
        _announce_frames(ctx)
        return ToolResult(said, images=[jpeg])


TOOLS = [Computer(), ComputerTask(), Look()]
