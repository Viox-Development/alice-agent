"""Observers for the reflex loop: turn the screen into a candidate list with IDs and apply the action."""

from __future__ import annotations

import re
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Protocol

from alice.reflex.diff_capture import Diff, TileCache, reread_regions
from alice.reflex.perceive import (MAX_ITEMS, Item, Screen, build_items, changed_regions, mark_fresh, ocr_available, ocr_changed,
                                   ocr_image)
from alice.i18n import _
from alice.tools.base import ToolContext, ToolError

EDITABLE_TAGS = {"input", "textarea"}
EDITABLE_ROLES = {"textbox", "searchbox", "combobox", "Edit", "ComboBox", "Document"}
# Window frame (chrome): the title bar's system menu and buttons, not the app's own content. When reflex saw them
# as options (e.g. in a WebView window with unreadable content) it clicked the "System" menu, and "Close" was there.
WINDOW_CHROME = {"system", "sistem", "restore", "move", "size", "minimize", "maximize", "close", "geri yükle",
                 "taşı", "boyut", "boyutlandır", "simge durumuna küçült", "ekranı kapla", "kapat", "önceki boyut"}
CHROME_GOAL = ("kapat", "küçült", "büyüt", "close", "minimize", "maximize", "ekranı kapla")


# WebView2 apps (ALICE itself) report an invisible Chromium tab strip in the same place as the content:
# the "ALICE - Memory usage - 31.8 MB" tab, "New Tab", "Close tab". Not on screen; clicking them has unclear effects.
TAB_STRIP = {"new tab", "close tab", "yeni sekme", "sekmeyi kapat"}
# Any language: "X - Memory usage - 31.8 MB", "about:blank - Bellek kullanımı - 17,9 MB" (Solitaire, Turkish Windows).
MEMORY_TAB_RX = re.compile(r" - [^-]+ - [\d.,]+ ?[kmg]b$")


def is_phantom_tab(role: str, name: str, rect: Any, docs: list[Any], anywhere: bool = False) -> bool:
    """Is this a Chromium tab strip item inside the page (Document)? In a real browser the strip is above the page.
    anywhere (game session): the tab strip is never an option; it is discarded wherever it is."""
    n = name.strip().lower()
    if not ((role == "TabItem" and MEMORY_TAB_RX.search(n)) or (role == "Button" and n in TAB_STRIP)):
        return False
    if anywhere:
        return True
    if not rect:
        return False
    t = 8  # pixels: the strip can overflow the page edge by a few pixels
    return any(d[0] - t <= rect[0] and d[1] - t <= rect[1] and rect[2] <= d[2] + t and rect[3] <= d[3] + t
               for d in docs)


def window_union(rects: list[tuple[int, int, int, int]], screen: tuple[int, int, int, int]
                 ) -> tuple[int, int, int, int] | None:
    """Union of window and dialog rects (left, top, right, bottom), clipped to screen -> (left, top, width, height)."""
    if not rects:
        return None
    l, t = max(min(r[0] for r in rects), screen[0]), max(min(r[1] for r in rects), screen[1])
    r, b = min(max(r[2] for r in rects), screen[2]), min(max(r[3] for r in rects), screen[3])
    if r - l < 50 or b - t < 50:
        return None
    return l, t, r - l, b - t


def app_name(title: str) -> str:
    """Window title -> app name: '*sayilar.txt, Not Defteri' -> 'Not Defteri'; 'refleks-test - File Explorer' -> 'File Explorer'."""
    for sep in (" - ", ", ", " — ", " | "):
        if sep in title:
            title = title.rsplit(sep, 1)[1]
    return title.strip(" *")


def named_window(goal: str, front: str, windows: list[str]) -> str:
    """If the goal names the app of another open window (not the foreground one), return that name; otherwise ''."""
    from alice.reflex.perceive import words

    gw = set(words(goal))

    def mentioned(title: str) -> bool:
        ws = [w for w in words(app_name(title)) if len(w) > 2]
        return bool(ws) and all(any(g.startswith(w) for g in gw) for w in ws)  # "Defteri'ne" (dative) -> "defteri"

    if not front.strip() or mentioned(front):
        return ""
    return next((app_name(w) for w in windows if w.strip() and w != front and mentioned(w)), "")


def _open_windows() -> list[str]:
    try:
        from alice.tools.desktop import list_windows

        return list_windows()
    except Exception:  # noqa: BLE001
        return []


def focused_control() -> str:
    """The keyboard-focused control and its window (nearest Window ancestor; the dialog's name if it is one), e.g.
    "Edit 'Dosya adı:' in window 'Farklı kaydet'". Ground truth from code (typesafe-computer-use 'focused field'):
    "1-10" meant for Not Defteri (Notepad) went into the file name field of an open Save dialog. '' if unreadable."""
    import sys

    if sys.platform != "win32":
        return ""
    try:
        from alice import uia

        uia.ready()
        from pywinauto.uia_defines import IUIA
        from pywinauto.uia_element_info import UIAElementInfo

        el = UIAElementInfo(IUIA().iuia.GetFocusedElement())
        window, p = "", el.parent
        for _try in range(20):
            if p is None or not p.control_type:
                break
            if p.control_type == "Window":
                window = p.name or ""
                break
            p = p.parent
        return f"{el.control_type} '{(el.name or '')[:60]}'" + (f" in window '{window[:60]}'" if window else "")
    except Exception:  # noqa: BLE001 - if focus can't be read, no fabricated value is returned
        return ""


def foreground_title() -> str:
    """Title of the foreground window (empty outside Windows, and where it can't be read: no step may fail for it)."""
    import sys

    if sys.platform != "win32":
        return ""
    import ctypes

    buf = ctypes.create_unicode_buffer(512)
    try:
        ctypes.windll.user32.GetWindowTextW(ctypes.windll.user32.GetForegroundWindow(), buf, 512)
    except (AttributeError, OSError):
        return ""
    return buf.value


def title_of(hwnd: Any) -> str:
    """Title of that window (empty outside Windows, and where it can't be read)."""
    if sys.platform != "win32" or not hwnd:
        return ""
    import ctypes
    from ctypes import wintypes

    buf = ctypes.create_unicode_buffer(512)
    try:
        ctypes.windll.user32.GetWindowTextW(wintypes.HWND(int(hwnd)), buf, 512)
    except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
        return ""
    return buf.value


BAR_TITLE = "ALICE Live"  # the bar's window (alice/app/live.py): never what the user means by "the screen"
SEEN_MIN = 0.4  # a window counts as one the user can see when at least this share of it is not covered
LOOK_MAX = 3  # other windows looked at for one click
ALL_ITEMS = 1000  # what the rules of target.py may look through; the decision engine gets the first MAX_ITEMS


def _top_windows() -> list[Any]:
    """The system's windows, front to back, without the ones that are only there in name: Windows keeps suspended Store
    apps "visible" (cloaked), and overlays that let clicks through (a graphics card's, ALICE's HUD) cover the whole
    screen without hiding anything."""
    from alice.safety.privacy import WindowInfo, program, visible_windows

    if sys.platform != "win32":
        return visible_windows(fresh=True) or []
    import ctypes
    import ctypes.wintypes as wintypes

    u32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi  # type: ignore[attr-defined]
    fg = u32.GetForegroundWindow()
    out: list[Any] = []
    names: dict[int, str] = {}

    def each(h: int, _lparam: int) -> bool:
        if not u32.IsWindowVisible(h) or u32.IsIconic(h):
            return True
        style = u32.GetWindowLongW(h, -20)
        if style & (0x20 | 0x80 | 0x08000000):  # WS_EX_TRANSPARENT, _TOOLWINDOW, _NOACTIVATE
            return True
        cloaked = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(wintypes.HWND(h), 14, ctypes.byref(cloaked), 4)  # DWMWA_CLOAKED
        r = wintypes.RECT()
        if cloaked.value or not u32.GetWindowRect(h, ctypes.byref(r)):
            return True
        buf = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(h, buf, 256)
        # With its program: a password manager, a chat or Spotify can't be told by the title alone
        out.append(WindowInfo(buf.value, program(h, names), (r.left, r.top, r.right, r.bottom), h == fg, int(h), bool(style & 0x8)))  # WS_EX_TOPMOST
        return True

    u32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
    return out


def _bar_in_front() -> bool:
    try:
        return foreground_title().strip() == BAR_TITLE
    except Exception:  # noqa: BLE001 - an unreadable title is not the bar's
        return False


def front_title() -> str:
    """The title of the window the user is working in: the one in front, or the one behind the bar."""
    if _bar_in_front():
        behind = next(iter(user_windows()), None)
        if behind is not None:
            return str(behind.title)
    return foreground_title()


def user_monitor(monitors: list[dict[str, int]]) -> dict[str, int]:
    """Of mss' monitors, the one ALICE is to look at: where her job is (alice/tools/screens.py), else the one with the window
    the user is working in. The ALICE Live bar is always on the main one, so with it in front the model was shown that monitor
    while the user meant the other."""
    if len(monitors) > 2:
        from alice.tools import screens

        if (place := screens.SCREENS.now(monitors)) is not None:
            return place
    rect = None
    try:
        if _bar_in_front():
            rect = next((w.rect for w in user_windows()), None)
        if rect is None:  # no windll elsewhere
            import ctypes
            import ctypes.wintypes as wintypes

            r = wintypes.RECT()
            ctypes.windll.user32.GetWindowRect(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(r))
            rect = (r.left, r.top, r.right, r.bottom)
    except Exception:  # noqa: BLE001 - not known: the main one
        pass
    if rect is not None:
        x, y = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        for m in monitors[1:]:
            if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]:
                return m
    return monitors[1]


def user_windows(windows: list[Any] | None = None, job: bool = True) -> list[Any]:
    """The windows the user can see, front to back, without ALICE's own: a video on the second monitor is "on the
    screen" too, though another window has the focus. Empty where the system gives no ordered list.

    The first one is taken for the window behind the bar. A small player or a widget that stays on top of everything always came
    first, wherever the user was working, so those come last. `job`: and the one ALICE works in now comes first."""
    if windows is None:
        if sys.platform not in ("win32", "darwin"):
            return []
        try:
            windows = _top_windows()
        except Exception:  # noqa: BLE001 - no list: only the window in front is looked at
            return []
    above: list[tuple[int, int, int, int]] = []
    out = []
    for w in windows:
        title = (w.title or "").strip()
        if w.rect is None:
            continue
        left, top, right, bottom = w.rect
        if not title or title in ("Program Manager", BAR_TITLE):
            # The desktop itself, the bar and nameless overlays (the HUD covers the screen and hides nothing).
            continue
        points = [(left + (right - left) * (2 * x + 1) / 12, top + (bottom - top) * (2 * y + 1) / 12)
                  for x in range(6) for y in range(6)]
        free = sum(not any(a[0] <= px < a[2] and a[1] <= py < a[3] for a in above) for px, py in points)
        above.append(w.rect)
        if title != "ALICE" and right - left >= 200 and bottom - top >= 150 and free >= SEEN_MIN * len(points):
            out.append(w)
    from alice.tools import screens

    hers = screens.SCREENS.window() if job else 0
    return sorted(out, key=lambda w: (not (hers and w.handle == hers), getattr(w, "on_top", False)))


def look_elsewhere(ctx: ToolContext, spec: Any, goal: str, skip: str = "", windows: list[Any] | None = None,
                   observe: Any = None) -> Any:
    """The one-click target in another window the user can see: (observer, screen, match), or None. The windows are
    only read, none is brought to the front; the elements of the window in front stay the ones ALICE can act on when
    nothing is found."""
    from alice.reflex.target import norm, resolve

    seen = [w for w in user_windows(windows) if w.title != skip]
    if spec.place:  # "YouTube'daki": the window that says so first
        seen.sort(key=lambda w: not any(p in norm(w.title) for p in spec.place))
    state = getattr(ctx, "state", None)
    keys = ("ui_elems", "ui_items", "ui_window", "ui_title")
    kept = {k: state[k] for k in keys if k in state} if isinstance(state, dict) else {}
    for w in seen[:LOOK_MAX]:
        try:
            obs = (observe or DesktopObserver)(ctx, w.title, goal)
            obs.quiet = True
            scr = obs.screen(goal)
        except Exception:  # noqa: BLE001 - a window that closed or can't be read is not where the target is
            continue
        match = resolve(spec, scr, obs.pointer())
        if match.status != "none":
            obs.quiet = False
            return obs, scr, match
    if isinstance(state, dict):
        for k in keys:
            state.pop(k, None)
        state.update(kept)
    return None


def is_window_chrome(role: str, name: str, goal: str = "", title: str = "") -> bool:
    if role == "TitleBar":
        return True
    n = name.strip().lower()
    if title.strip() and n.endswith(" " + title.strip().lower()):
        # UWP windows append the title to the name: "Close Solitaire & Casual Games" was slipping through the filter.
        n = n[: -len(title.strip()) - 1].strip()
    if role in ("MenuBar", "MenuItem", "Button") and n in WINDOW_CHROME:
        # If closing/minimizing the window is the goal itself, keep the buttons; the system menu is never needed.
        return not (role == "Button" and wants_window_chrome(goal, title))
    return False


def wants_window_chrome(goal: str, title: str = "") -> bool:
    """Does the goal close/minimize the window itself? Not 'Ayarlar katmanını X ile kapat' (Unciv),
    where the window's Close button stayed listed and the game closed. Needs a window/app word or the window's name."""
    g = goal.lower()
    if not any(w in g for w in CHROME_GOAL):
        return False
    if any(w in g for w in ("pencere", "window", "uygulama", "program", "app")):
        return True
    from alice.reflex.perceive import words

    gw = set(words(goal))
    return any(w in gw for w in words(title) if len(w) > 2)


@dataclass
class Element:
    id: int
    kind: str
    label: str
    editable: bool
    value: str = ""
    in_view: bool = True

    def describe(self) -> str:
        s = f"{self.kind} '{self.label}'"
        if self.value:
            s += f" (now: '{self.value}')"
        if not self.in_view:
            s += " [below]"
        return s


@dataclass
class Observation:
    title: str
    location: str
    elements: list[Element]


class Observer(Protocol):
    kind: str

    def observe(self) -> Observation: ...
    # Optional (visual reflex): snapshot() -> (PIL image, ...) or None; click_at(x, y) clicks at 0-1 fractions
    # of the image's width/height.
    def click(self, element_id: int) -> None: ...
    def type(self, element_id: int, text: str, submit: bool) -> None: ...
    def scroll(self, down: bool) -> None: ...
    def back(self) -> None: ...
    def press_enter(self) -> None: ...


ACTIONS = ("click", "double_click", "right_click", "type_text", "type_keys", "press_key", "hold_key", "drag",
           "scroll_down", "scroll_up", "wait")
# Keys Jev may pick (a closed set; Jev writes no free text). If the goal names another shortcut, it is added too.
KEYS = ("enter", "escape", "tab", "shift+tab", "space", "backspace", "delete", "up", "down", "left", "right",
        "pageup", "pagedown", "home", "end", "ctrl+home", "ctrl+end", "ctrl+a", "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z",
        "ctrl+y", "ctrl+s", "ctrl+shift+s", "ctrl+f", "ctrl+n", "ctrl+t", "ctrl+tab", "ctrl+shift+tab", "alt+enter",
        "f2", "f5")
WAIT_SECONDS = 1.0
HOLD_SECONDS = 1.0  # hold_key: the key(s) stay pressed this long (changeable from the tool)


def _browser_key(keys: str) -> str:
    """'ctrl+s' -> 'Control+s' (Playwright names)."""
    names = {"ctrl": "Control", "alt": "Alt", "shift": "Shift", "enter": "Enter", "escape": "Escape", "tab": "Tab",
             "space": " ", "backspace": "Backspace", "delete": "Delete", "up": "ArrowUp", "down": "ArrowDown",
             "left": "ArrowLeft", "right": "ArrowRight", "pageup": "PageUp", "pagedown": "PageDown", "home": "Home",
             "end": "End", "win": "Meta", "cmd": "Meta"}
    return "+".join(names.get(p, p.upper() if len(p) > 1 and p.startswith("f") else p)
                    for p in keys.lower().replace(" ", "").split("+") if p)


def _never_in_preview(ctx: Any, action: str) -> None:
    """The second lock: an input that reaches the real observer in a dry run is a bug above it, and is not sent."""
    from alice.modes import dry_run

    if dry_run.active(ctx):
        raise dry_run.PreviewOnly(f"preview mode: '{action}' was not sent")


def _previewed(obs: Any, action: str, item: Item | None, text: str, keys: str) -> bool:
    """A dry run recorded the step: nothing is sent. With "ask before each step" on, a step nobody has been asked about
    yet is asked here, and one that is not allowed raises: a silent return would read as done."""
    from alice.modes import dry_run, step_confirm

    ctx = getattr(obs, "ctx", None)
    said = dry_run.intercept(ctx, "reflex", action, target=getattr(item, "label", "") or "", text=text, keys=keys)
    if said is not None and not dry_run.active(ctx):
        raise step_confirm.StepSkipped(said)
    return said is not None


class BrowserObserver:
    kind = "browser"
    hold_seconds = HOLD_SECONDS

    def __init__(self, ctx: ToolContext, start_url: str | None = None):
        from alice.tools.browser import get_browser

        self.ctx = ctx
        self.last_outcome: Any = None  # ActionOutcome of the last action, when the observer could verify it itself
        # The user's own browser and the tab they are looking at (a separate window only if settings allow it).
        self.b = get_browser(ctx)
        if self.b.attached:
            seen = self.b._visible_page()
            if seen is not None:
                self.b.page = seen
        if start_url:
            if "://" not in start_url:
                start_url = "https://" + start_url
            if self.b.attached:
                self.b.page = self.b.tab_for(start_url)
                self.b.page.bring_to_front()
            self.b.page.goto(start_url, wait_until="domcontentloaded", timeout=45000)

    def observe(self) -> Observation:
        try:
            self.b.page.wait_for_load_state("domcontentloaded", timeout=6000)
        except Exception:  # noqa: BLE001
            pass
        items = self.b.snapshot(limit=150)
        els = []
        for i in items:
            kind = i["role"] or i["tag"]
            if i["tag"] == "input" and i["type"]:
                kind = f"input[{i['type']}]"
            editable = (i["tag"] in EDITABLE_TAGS and i["type"] not in ("submit", "button", "checkbox", "radio")) \
                or i["role"] in EDITABLE_ROLES
            els.append(Element(i["id"], kind, i["text"] or i["placeholder"] or i["href"], editable, i["value"], i["inView"]))
        from alice.reflex.guards import TargetEpoch

        # Epoch guard (#1363): the page the element numbers belong to. A page that navigated on its own between this
        # read and the action has different elements under the same numbers.
        self._obs_seq = getattr(self, "_obs_seq", 0) + 1
        self._epoch = TargetEpoch(None, None, id(self.b.page), str(self.b.page.url or ""), self._obs_seq)
        return Observation(self.b.page.title(), self.b.page.url, els)

    def _guard(self, action: str) -> None:
        from alice.reflex.guards import NullProbe, StaleTarget, validate_epoch

        epoch = getattr(self, "_epoch", None)
        if epoch is None:
            return
        if epoch.window_id != id(self.b.page):
            raise StaleTarget("the browser tab changed after the page was read; read it again")
        validate_epoch(epoch, NullProbe(), action, url=str(self.b.page.url or ""))

    def _frame(self, loc, label: str) -> None:
        from alice.tools.browser import mark_on_hud

        mark_on_hud(self.b, loc, label)  # does nothing if the HUD is off or cannot be measured

    def click(self, element_id: int) -> None:
        loc = self.b.locator(element_id)
        loc.scroll_into_view_if_needed(timeout=5000)
        self._frame(loc, _("clicking"))
        loc.click(timeout=8000)
        self.b.page.wait_for_timeout(500)

    def type(self, element_id: int, text: str, submit: bool) -> None:
        loc = self.b.locator(element_id)
        self._frame(loc, _("typing"))
        loc.fill(text, timeout=8000)
        self.last_outcome = self._verify_typed(element_id, text)
        if submit:
            loc.press("Enter")
            self.b.page.wait_for_timeout(900)

    def scroll(self, down: bool) -> None:
        self.b.page.mouse.wheel(0, 700 if down else -700)
        self.b.page.wait_for_timeout(300)

    def screen(self, goal: str = "") -> Screen:
        """The page's elements (from the DOM; positions unknown) and an image of the visible area."""
        ob = self.observe()
        ax = [Item("", "dom", e.kind, e.label, None, e.value, e.editable,
                   "" if e.in_view else "below, needs scrolling", ref=e.id) for e in ob.elements]
        try:
            img = self.snapshot()
        except Exception:  # noqa: BLE001 - the image is only a fallback
            img = None
        return Screen(ob.title, ob.location, build_items(ax, [], goal), image=img)

    def _verify_typed(self, ref: Any, text: str, label: str = "") -> Any:
        """Read the element's DOM value back after filling it (empty/unchanged is unverified, never verified)."""
        from alice.reflex.verify import verify_text

        try:
            got = self.b.locator(ref).input_value(timeout=3000)
        except Exception:  # noqa: BLE001 - not a form field (contenteditable etc.): the screen delta decides
            return None
        return verify_text("type_text", expected=text, read_back=got if isinstance(got, str) else None,
                           mode="replace", field=label or f"[{ref}]")

    def act(self, action: str, item: Item | None = None, text: str = "", keys: str = "",
            drop: Item | None = None) -> None:
        from alice.modes.policy import guard

        guard(getattr(self, "ctx", None), "reflex", action)  # Guide mode: refused before any Playwright input (#1366)
        if _previewed(self, action, item, text, keys):
            return  # Dry run: recorded, nothing sent (#1374)
        if action not in ("wait", "scroll_down", "scroll_up"):
            self._guard(action)  # stale_target: the page navigated after it was read (#1363)
        if action != "wait":
            from alice.modes import drive

            drive.hear_out(getattr(self, "ctx", None))  # Stop or Esc twice while this step was being chosen
        page = self.b.page
        self.last_outcome = None
        if action in ("click", "double_click", "right_click", "type_text", "drag") and item is None:
            raise ValueError(f"{action} needs an element")
        if action == "click":
            url_before = str(getattr(page, "url", "") or "")
            self.click(item.ref)
            url_after = str(getattr(page, "url", "") or "")
            if url_before and url_after and url_before != url_after:
                from alice.reflex.verify import verify_change

                self.last_outcome = verify_change("click", before=url_before, after=url_after, what="page URL")
        elif action == "double_click":
            self.b.locator(item.ref).dblclick(timeout=8000)
        elif action == "right_click":
            self.b.locator(item.ref).click(button="right", timeout=8000)
        elif action == "type_text":
            self.type(item.ref, text, submit=False)  # sets last_outcome from the DOM value read-back
        elif action == "press_key":
            page.keyboard.press(_browser_key(keys))
        elif action == "type_keys":
            page.keyboard.type(text, delay=10)
        elif action == "hold_key":
            parts = _browser_key(keys).split("+")
            from alice.safety.killswitch import global_kill_switch

            try:
                for k in parts:
                    page.keyboard.down(k)
                end = time.monotonic() + self.hold_seconds
                # short waits, not one sleep: the double-Esc kill switch (or Stop) lifts the keys within 50 ms (#1378)
                while time.monotonic() < end and not global_kill_switch.aborted:
                    page.wait_for_timeout(20)
            finally:
                for k in reversed(parts):
                    try:
                        page.keyboard.up(k)
                    except Exception:  # noqa: BLE001 - page gone, or already closed by the abort
                        pass
        elif action == "drag":
            if drop is None:
                raise ValueError("dragging needs a target element")
            self.b.locator(item.ref).drag_to(self.b.locator(drop.ref), timeout=8000)
        elif action in ("scroll_down", "scroll_up"):
            self.scroll(action == "scroll_down")
        elif action == "wait":
            page.wait_for_timeout(int(WAIT_SECONDS * 1000))
        else:
            raise ValueError(f"unknown action: {action}")
        page.wait_for_timeout(300)

    def act_escalated(self, action: str, item: Item, text: str = "") -> None:
        """The recovery ladder's second way (#1364): for text, click the field, select all and type with the
        keyboard (some pages ignore fill()); for a click, dispatch the click event on the element itself."""
        self._guard(action)
        self._may_send(action)
        self.last_outcome = None
        loc = self.b.locator(item.ref)
        if action == "type_text":
            loc.click(timeout=8000)
            page = self.b.page
            page.keyboard.press("Meta+a" if sys.platform == "darwin" else "Control+a")
            page.keyboard.type(text, delay=10)
            self.last_outcome = self._verify_typed(item.ref, text, item.label)
        else:
            loc.dispatch_event("click")
        self.b.page.wait_for_timeout(300)

    def snapshot(self):
        """Image of the visible page area (shown to Jev)."""
        import io

        from PIL import Image

        return Image.open(io.BytesIO(self.b.page.screenshot(type="jpeg", quality=80)))

    def _may_send(self, action: str) -> None:
        """What act() checks before it, for the inputs that don't go through it: the mode, Stop and the kill switch."""
        from alice.modes import drive
        from alice.modes.policy import guard

        ctx = getattr(self, "ctx", None)
        guard(ctx, "reflex", action)
        _never_in_preview(ctx, action)
        drive.hear_out(ctx)

    def click_at(self, fx: float, fy: float) -> None:
        self._may_send("click")
        size = self.b.page.viewport_size or self.b.page.evaluate("({width: innerWidth, height: innerHeight})")
        self.b.page.mouse.click(fx * size["width"], fy * size["height"])
        self.b.page.wait_for_timeout(500)

    def drag_at(self, fx: float, fy: float, tx: float, ty: float) -> None:
        self._may_send("drag")
        size = self.b.page.viewport_size or self.b.page.evaluate("({width: innerWidth, height: innerHeight})")
        m = self.b.page.mouse
        m.move(fx * size["width"], fy * size["height"])
        m.down()
        try:
            m.move(tx * size["width"], ty * size["height"], steps=12)
        finally:
            m.up()  # also when the move fails or the kill switch aborts: the left button never stays down
        self.b.page.wait_for_timeout(500)

    def back(self) -> None:
        self.b.page.go_back(wait_until="domcontentloaded")

    def press_enter(self) -> None:
        self.b.page.keyboard.press("Enter")
        self.b.page.wait_for_timeout(900)


class DesktopObserver:
    kind = "desktop"
    hold_seconds = HOLD_SECONDS
    quiet = False  # only look: never bring the window to the front or move the mouse
    warm = False  # the last screen() handed over a read made a moment earlier (see prepare)
    _warm_img: Any = None  # and the picture it was made from
    _ready: tuple[float, Any, str, Any] | None = None  # when, what was read, the window's title, its elements

    def __init__(self, ctx: ToolContext, window_title: str | None = None, goal: str = "",
                 echoes: tuple[str, ...] = (), diff: bool = False):
        self.ctx = ctx
        self.title = window_title
        self.goal = goal
        self.last_outcome: Any = None  # ActionOutcome of the last action, when the observer could verify it itself
        self.echoes = echoes  # text on screen that must not be mistaken for the target (the user's chat message)
        # diff (game session): the previous frame is kept; only changed regions are re-read, new items become 'new'.
        # The observer lives across turns, so "what changed in this turn" is visible too.
        self.diff = diff
        self._prev_img: Any = None
        self._prev_lines: list[tuple[str, tuple[float, float, float, float]]] = []
        self._seen: set[str] | None = None
        self.changed: list[tuple[float, float, float, float]] | None = None
        self._hwnd = 0
        self._unparked = False  # at task start, a mouse parked in a corner is moved out once
        # Epoch guard (#1363): what the last observation was read from (process, window, title); every input is
        # checked against it right before it is sent.
        self._probe: Any = None
        self._epoch: Any = None
        self._obs_seq = 0
        # Incremental perception (#1358): the last frame's tiles and OCR lines, and the last UIA walk. An unchanged
        # frame skips OCR; a changed one re-reads only its dirty regions. The tree walk is reused only for a
        # pixel-identical frame of the same window with no action in between (an action may change values that have
        # not been painted yet).
        self._tiles = TileCache()
        self._ui_cache: tuple[int, str, list[dict[str, Any]]] | None = None
        self._acted = True
        self.last_diff: Diff | None = None
        if not (window_title or "").strip() and _bar_in_front():
            # The user just spoke to the bar, so it has the focus: the screen they mean is the window behind it.
            behind = next(iter(user_windows()), None)
            if behind is not None:
                window_title = self.title = behind.title
        if not (window_title or "").strip() and goal and "alice" not in goal.lower() \
                and foreground_title().strip() == "ALICE":
            # The foreground window is ALICE's own chat: "open Notepad, press Ctrl+S" was pressing Escape and Ctrl+S
            # here (reflex does not open applications).
            raise ToolError("the foreground window is ALICE itself; first open the target window with the app/windows tool, bring it to the "
                            "front and give title (e.g. title='Not Defteri')")
        if not (window_title or "").strip() and goal:
            other = named_window(goal, foreground_title(), _open_windows())
            if other:
                # No title given, and the goal names another open window: "type 1-10 into Notepad" was typed into the
                # foreground Calculator.
                raise ToolError(f"the goal mentions the '{other}' window but the foreground window is "
                                f"'{foreground_title()}'; give title='{other}'")
        self._rect: tuple[int, int, int, int] | None = None  # position on screen of the last screenshot

    def prepare(self) -> None:
        """Read the window now, for a screen() that comes within READY_FOR seconds: a live conversation knows that the
        user asked for something on the screen before its model has written the tool call."""
        began = time.monotonic()
        self.quiet, quiet = True, self.quiet  # the user may still be typing or talking: no window is brought forward
        try:
            read = self._read()
        finally:
            self.quiet = quiet
        self._ready = (began, read, self.title or foreground_title(), self._elements())

    def _elements(self) -> Any:
        state = getattr(getattr(self, "ctx", None), "state", None)
        return state.get("ui_elems") if isinstance(state, dict) else None

    latest: Any = None  # the picture moved_on compared, taken right before the click: it need not be taken twice
    READY_FOR = 4.0  # s: an older read is not used

    @property
    def ready(self) -> bool:
        """Is there a read that screen() can still use: made a moment ago, of the window the user is in now, and with
        its elements still the ones an id stands for (another tool that listed a window since has renumbered them)?"""
        r = self._ready
        return (r is not None and time.monotonic() - r[0] <= self.READY_FOR and r[2] == front_title()
                and r[3] is self._elements())

    def moved_on(self, item: Item | None = None) -> bool:
        """Has the window changed since a read made ahead, so that a place on it (`item`'s, or any) may hold something
        else now? A page reuses its elements, so also one with a control behind it may stand for another thing."""
        from alice.reflex.perceive import image_changed

        if not self.warm:
            return False
        before = self._warm_img
        if before is None:  # no pictures on this system: only a control can still be found where it is now
            return item is None or item.source == "ocr"
        now = self.latest = self.picture()
        if now is None or now.size != before.size:
            return True
        if item is not None and item.rect is not None:
            left, top, right, bottom = item.rect
            box = (int(left * now.width), int(top * now.height), max(int(left * now.width) + 1, round(right * now.width)),
                   max(int(top * now.height) + 1, round(bottom * now.height)))
            before, now = before.crop(box), now.crop(box)
        return image_changed(before, now)

    def screen(self, goal: str = "") -> Screen:
        """The window's accessibility items + on-screen text (OCR), with positions as fractions of the window."""
        from alice.telemetry import request

        self.goal = goal or self.goal
        self.latest = None
        self.warm = self.ready
        kept, self._ready = self._ready, None
        if self.warm and kept is not None:
            request.saw(self.ctx, kept[0])
            self._bring_forward()  # the read ahead left the windows as they were
            title, ax, lines, img, regions = kept[1]
            self._warm_img = img
        else:
            request.saw(self.ctx)
            title, ax, lines, img, regions = self._read()
        # A game window has no chat, so repeated text is not an echo: it is the target itself (a button).
        every = build_items(ax, lines, self.goal, limit=ALL_ITEMS, echoes=self.echoes, drop_echo=not self.diff)
        items = every[:MAX_ITEMS]
        if self.diff:
            self._prev_img, self._prev_lines = img, lines
            self._seen = mark_fresh(items, self._seen)
            self.changed = regions
        return Screen(title, "desktop", items, focused=focused_control(), image=img, rest=every[MAX_ITEMS:])

    def _bring_forward(self) -> None:
        """The window asked for comes to the front, unless this read may not touch the windows."""
        from alice.modes.policy import current_mode
        from alice.tools.desktop import WindowNotFound, focus_window

        # Guide mode and a dry run never bring a window to the front on their own: reading the screen must not steal
        # the focus.
        if self.title and not self.quiet and current_mode(getattr(self, "ctx", None)) not in ("guide", "dry_run"):
            try:
                focus_window(self.title)  # the image is taken from the foreground window
            except WindowNotFound:
                # The requested window is missing: continuing with the foreground window sent keys and clicks to
                # another window ('Setup - Sonora' was requested, but the screen was 'War Thunder - In battle', 2 Nov).
                raise
            except Exception:  # noqa: BLE001 - focus failed (focus lock etc.): window exists, continue with foreground
                pass

    def _read(self) -> tuple[str, list[Item], list[tuple[str, tuple[float, float, float, float]]], Any, Any]:
        """Window title, accessibility items, OCR lines, picture and changed regions (game session)."""
        from alice.modes.policy import current_mode
        from alice.tools.desktop import collect_ui_elements

        self._bring_forward()
        img = self.snapshot(self._target_hwnd())
        # Guide mode and a dry run send no input at all, not even the move that takes a parked mouse out of its
        # corner (#1368: a guide reads the screen for minutes while the user works).
        if not self._unparked and not self.quiet and self._rect is not None and \
                current_mode(getattr(self, "ctx", None)) not in ("guide", "dry_run"):
            self._unparked = True
            try:
                from alice.tools.computer import unpark_mouse

                left, top, w, h = self._rect
                unpark_mouse(left + w // 2, top + h // 2)  # a mouse waiting in the corner must not block typing
            except Exception:  # noqa: BLE001
                pass
        tiles = self._tile_cache()
        # [computer_use] diff_perception = false (#1383): every step reads the whole frame and walks the whole tree,
        # as before #1358.
        diff = tiles.update(img) if img is not None and not self.diff and self._diff_perception() else None
        self.last_diff = diff
        window = self._window()
        cached = getattr(self, "_ui_cache", None)
        if (diff is not None and diff.unchanged and not getattr(self, "_acted", True) and cached is not None
                and cached[0] == window):
            title, raw = cached[1], cached[2]  # same window, same pixels, nothing done since: the same tree
        else:
            try:
                title, raw = collect_ui_elements(self.ctx, self.title, limit=200, hwnd=window)
            except Exception:  # noqa: BLE001 - UIA sometimes raises a COM error (0x80040201, seen on desktop after
                # Win+D); don't drop the whole reflex: wait briefly and retry once; if that fails, continue with OCR only.
                time.sleep(0.3)
                try:
                    title, raw = collect_ui_elements(self.ctx, self.title, limit=200, hwnd=self._window())
                except Exception:  # noqa: BLE001
                    title, raw = foreground_title(), []
            self._ui_cache = (window, title, raw)
        self._acted = False
        self._capture_epoch(title)
        # In a game the window's Close button is never an option: "close the settings with X" had closed Unciv.
        chrome_goal = "" if self.diff else self.goal
        ax: list[Item] = []
        docs = [i["rect"] for i in raw if i["role"] == "Document" and i.get("rect")]
        for i in raw:
            if not i["enabled"] or is_window_chrome(i["role"], i["name"], chrome_goal, title) \
                    or is_phantom_tab(i["role"], i["name"], i.get("rect"), docs, anywhere=self.diff):
                continue
            if i["role"] == "Document" and i["name"].strip() in ("", title.strip()):
                # A WebView app's page body (unnamed 'view_1055', or the same as the window title): it covers the
                # whole window; a click lands in the middle of the window, and typing goes to an unclear place.
                continue
            ax.append(Item("", "ax", i["role"], i["name"] or i["auto_id"], self._frac(i.get("rect")), i["value"],
                           i["role"] in EDITABLE_ROLES, ref=i["id"], full=str(i.get("full") or "")))
        lines: list[tuple[str, tuple[float, float, float, float]]] = []
        regions = changed_regions(self._prev_img, img) if self.diff else None
        if img is not None and ocr_available()[0]:
            try:
                if self.diff:
                    lines = ocr_changed(img, self._prev_lines, regions)
                elif diff is not None:
                    lines = tiles.read_lines(img, diff, ocr_image,
                                             lambda im, old, regs: reread_regions(im, old, regs, ocr_image))
                else:
                    lines = ocr_image(img)
            except Exception:  # noqa: BLE001 - if OCR fails, continue with the tree
                tiles.reset()  # a failed read must not be reused as the cached lines
                lines = []
        return title, ax, lines, img, regions

    def picture(self) -> Any:
        """The window's picture alone, to see whether an action changed something."""
        rect = self._rect
        img = self.snapshot(self._target_hwnd())
        return img if self._rect == rect else None  # moved or resized: the pictures can't be compared

    def pointer(self) -> tuple[float, float] | None:
        """Where the mouse is, as fractions of the window; None outside it."""
        if self._rect is None:
            return None
        from alice.tools.computer import mouse_position

        at = mouse_position()
        if at is None:
            return None
        left, top, w, h = self._rect
        x, y = (at[0] - left) / w, (at[1] - top) / h
        return (x, y) if 0 <= x <= 1 and 0 <= y <= 1 else None

    # ------------------------------------------------------------------ epoch guard (#1363)
    def _guard_probe(self) -> Any:
        if getattr(self, "_probe", None) is None:
            from alice.reflex.guards import default_probe

            self._probe = default_probe()
        return self._probe

    def _capture_epoch(self, title: str) -> None:
        from alice.reflex.guards import capture_epoch

        self._obs_seq = getattr(self, "_obs_seq", 0) + 1
        try:
            self._epoch = capture_epoch(self._guard_probe(), self._window(), title, self._obs_seq)
        except Exception:  # noqa: BLE001 - facts that cannot be read are not used to block
            self._epoch = None

    def _guard(self, action: str) -> None:
        """Right before an input: the process, window and focus must still be what the screen was read from."""
        from alice.reflex.guards import validate_epoch

        epoch = getattr(self, "_epoch", None)
        if epoch is not None:
            validate_epoch(epoch, self._guard_probe(), action)

    def _live_point(self, item: Item) -> tuple[int, int]:
        """The click point of `item`, re-read from its live accessibility rect when it moved since the screen was
        read (#1363: a layout shift must not send the click to whatever now sits at the old spot)."""
        from alice.reflex.guards import rect_drifted

        x, y = self._point(item)
        if item.ref is None or not item.source.startswith("ax") or item.rect is None or self._rect is None:
            return x, y
        ctx = getattr(self, "ctx", None)
        el = ((getattr(ctx, "state", None) or {}).get("ui_elems") or {}).get(item.ref) if ctx is not None else None
        try:
            r = el.rectangle() if el is not None else None
            live = (r.left, r.top, r.right, r.bottom) if r is not None else None
        except Exception:  # noqa: BLE001 - element gone: the guard on the window decides; keep the observed point
            return x, y
        left, top, w, h = self._rect
        seen = (left + item.rect[0] * w, top + item.rect[1] * h, left + item.rect[2] * w, top + item.rect[3] * h)
        if live and rect_drifted(seen, live):
            return round((live[0] + live[2]) / 2), round((live[1] + live[3]) / 2)
        return x, y

    def _diff_perception(self) -> bool:
        from alice.feature_flags import enabled

        return enabled("diff_perception", getattr(getattr(self, "ctx", None), "config", None))

    def _tile_cache(self) -> TileCache:
        tiles = getattr(self, "_tiles", None)
        if tiles is None:  # an observer built with __new__ (tests) has no cache yet
            tiles = self._tiles = TileCache()
        return tiles

    def wait_settled(self, max_wait: float) -> dict[str, Any] | None:
        """After an action: wait until the window's pixels stop changing (dirty-region settle, #1358) instead of a
        fixed sleep. None when no frame can be captured here (then the caller sleeps as before)."""
        from alice.reflex.diff_capture import settle
        from alice.safety.killswitch import abortable_sleep, global_kill_switch

        if not self._diff_perception():
            return None  # the caller sleeps its fixed settle time, as before #1358
        hwnd = self._target_hwnd()
        if self.snapshot(hwnd) is None:
            return None
        return settle(lambda: None if global_kill_switch.aborted else self.snapshot(hwnd), max_wait=max_wait,
                      every=0.03, react=min(0.15, max_wait),
                      sleep=lambda s: abortable_sleep(s, time.sleep, time.monotonic),
                      aborted=lambda: global_kill_switch.aborted)

    def _frac(self, rect: Any) -> tuple[float, float, float, float] | None:
        """Screen pixel (left, top, right, bottom) -> 0-1 relative to the last displayed window."""
        if not rect or self._rect is None:
            return None
        left, top, w, h = self._rect
        l, t, r, b = rect
        fr = ((l - left) / w, (t - top) / h, (r - left) / w, (b - top) / h)
        if fr[2] <= 0 or fr[3] <= 0 or fr[0] >= 1 or fr[1] >= 1:
            return None  # outside the window
        return tuple(min(1.0, max(0.0, v)) for v in fr)  # type: ignore[return-value]

    def _frame(self, item: Item, action: str) -> None:
        """Show the click spot on the HUD if it is open. Doesn't wait (keeps reflex fast); skips if spot unknown."""
        from alice.hud import views

        try:
            x, y = self._point(item)
        except ValueError:
            return
        views.click_target(x, y, "type" if action == "type_text" else action)

    def _point(self, item: Item) -> tuple[int, int]:
        if item.center is None or self._rect is None:
            raise ValueError(f"the on-screen position of '{item.label}' is unknown")
        left, top, w, h = self._rect
        return round(left + item.center[0] * w), round(top + item.center[1] * h)

    def _reset_outcome(self) -> None:
        self.last_outcome = None
        ctx = getattr(self, "ctx", None)  # a bare observer built with __new__ (tests) has no ctx
        if ctx is not None and isinstance(getattr(ctx, "state", None), dict):
            ctx.state.pop("last_outcome", None)  # never read a stale verdict from an earlier action

    def _ui_outcome(self) -> Any:
        """The ActionOutcome ui_act stored in the context (None if ui_act was replaced or did not verify)."""
        from alice.reflex.verify import ActionOutcome

        ctx = getattr(self, "ctx", None)
        if ctx is None or not isinstance(getattr(ctx, "state", None), dict):
            return None
        o = ctx.state.get("last_outcome")
        return o if isinstance(o, ActionOutcome) else None

    def act(self, action: str, item: Item | None = None, text: str = "", keys: str = "",
            drop: Item | None = None) -> None:
        from alice.modes.policy import guard

        guard(getattr(self, "ctx", None), "reflex", action)  # Guide mode: refused before any input API (#1366)
        if _previewed(self, action, item, text, keys):
            return  # Dry run: recorded, no input API called (#1374)
        if action in ("click", "double_click", "right_click", "type_text", "drag") and item is None:
            raise ValueError(f"{action} needs an element")
        if item is not None and action in ("click", "double_click", "right_click", "type_text", "drag"):
            self._frame(item, action)
        if action != "wait":
            self._guard(action)  # stale_target / off_target_window: nothing is sent (#1363)
        from alice.modes import drive, step_confirm

        # Drive mode: refused when it is off in the settings or the user has taken over; the user is watched while
        # ALICE's own input runs (#1375). ui_act below is this step, not a second one to ask about.
        from alice.telemetry import request

        with drive.driving(getattr(self, "ctx", None)), step_confirm.allowed():
            if action != "wait":
                request.acted(getattr(self, "ctx", None))
            self._send(action, item, text, keys, drop)

    def _send(self, action: str, item: Item | None, text: str, keys: str, drop: Item | None) -> None:
        from alice.modes.drive import clear_of_bar
        from alice.safety.killswitch import abortable_sleep, mouse_button_held
        from alice.tools.computer import _pyautogui, notch, press_keys_game, type_text
        from alice.tools.desktop import ui_act

        pg = _pyautogui()
        self._acted = True  # the next screen() walks the tree again, whatever the pixels say
        self._reset_outcome()  # ui_act writes the verified outcome here; never read a stale one
        if action == "click":
            if item.source.startswith("ax") and item.ref is not None:
                ui_act(self.ctx, item.ref, "click")  # via accessibility, even if a pop-up window is open on top
                self.last_outcome = self._ui_outcome()
            else:
                at = self._point(item)
                with clear_of_bar(at):
                    pg.click(*at)
        elif action == "double_click":
            at = self._live_point(item)
            with clear_of_bar(at):
                pg.doubleClick(*at)
        elif action == "right_click":
            at = self._live_point(item)
            with clear_of_bar(at):
                pg.rightClick(*at)
        elif action == "type_text":
            if item.source.startswith("ax") and item.editable and item.ref is not None:
                ui_act(self.ctx, item.ref, "set_text", text)
                self.last_outcome = self._ui_outcome()
            else:
                at = self._live_point(item)
                with clear_of_bar(at):
                    pg.click(*at)
                time.sleep(0.15)
                type_text(text)
        elif action == "press_key":
            # Scan codes on Windows: games ignore pyautogui's virtual keys (the old way reached menus but not games).
            press_keys_game(keys)
        elif action == "type_keys":
            type_text(text)  # to the foreground window (screen() brought it to the front): calculator, terminal, game
        elif action == "hold_key":
            press_keys_game(keys, self.hold_seconds)
        elif action == "drag":
            if drop is None:
                raise ValueError("dragging needs a target element")
            x, y = self._live_point(item)
            tx, ty = self._live_point(drop)
            with clear_of_bar((x, y), (tx, ty)):
                pg.moveTo(x, y)
                with mouse_button_held("left"):  # an abort during the drag lifts the left button
                    pg.dragTo(tx, ty, duration=0.5, button="left")
        elif action in ("scroll_down", "scroll_up"):
            if self._rect is not None:
                left, top, w, h = self._rect
                pg.moveTo(left + w // 2, top + h // 2)
            pg.scroll((-5 if action == "scroll_down" else 5) * notch())
        elif action == "wait":
            abortable_sleep(WAIT_SECONDS, time.sleep, time.monotonic)
        else:
            raise ValueError(f"unknown action: {action}")

    def act_escalated(self, action: str, item: Item, text: str = "") -> None:
        """The recovery ladder's second way to deliver an input (#1364): a real click instead of UIA Invoke, and for
        text: click the field, select all, type on the keyboard (instead of UIA ValuePattern), then read it back."""
        from alice.modes.drive import clear_of_bar
        from alice.tools.computer import _pyautogui, press_keys, type_text

        self._guard(action)
        self._acted = True
        self._reset_outcome()
        x, y = self._live_point(item)
        with self._drive(action):
            with clear_of_bar((x, y)):
                _pyautogui().click(x, y)
            if action != "type_text":
                return
            time.sleep(0.1)
            press_keys("command+a" if sys.platform == "darwin" else "ctrl+a")
            type_text(text)
        el = ((getattr(self.ctx, "state", None) or {}).get("ui_elems") or {}).get(item.ref)
        if el is not None:
            from alice.reflex.verify import verify_text
            from alice.tools.desktop import _edit_value

            try:
                got = _edit_value(el)
            except Exception:  # noqa: BLE001 - unreadable: the screen delta decides
                got = None
            self.last_outcome = verify_text("type_text", expected=text, read_back=got, mode="replace",
                                            field=item.label)

    def observe(self) -> Observation:
        from alice.tools.desktop import collect_ui_elements

        title, items = collect_ui_elements(self.ctx, self.title, limit=150)
        els = [Element(i["id"], i["role"], i["name"] or i["auto_id"], i["role"] in EDITABLE_ROLES, i["value"])
               for i in items if i["enabled"] and not is_window_chrome(i["role"], i["name"], self.goal, title)]
        return Observation(title, "desktop", els)

    def _window(self) -> int:
        """Handle of the window with the given title, cached: a title search scans all windows (~1.5 s), and it
        was done twice per step. If the window was closed, it is searched again; if not found, 0."""
        import sys

        if sys.platform != "win32" or not self.title:
            return 0
        import ctypes

        if self._hwnd and ctypes.windll.user32.IsWindow(self._hwnd):
            return self._hwnd
        from alice.tools.desktop import _foreground_uia

        try:
            self._hwnd = int(_foreground_uia(self.title).handle or 0)
        except Exception:  # noqa: BLE001
            self._hwnd = 0
        return self._hwnd

    def _target_hwnd(self) -> int:
        """Window whose image is captured. If the foreground window is the target or a dialog it opened (Save): 0,
        i.e. the foreground one. If Windows refused to bring the target to the front, the target itself; otherwise the
        items come from the target while the image and positions come from another window, and clicks drift."""
        import sys

        if sys.platform != "win32" or not self.title:
            return 0
        import ctypes

        target = self._window()
        if not target:
            return 0
        fg = ctypes.windll.user32.GetForegroundWindow()
        if not target or fg == target or ctypes.windll.user32.GetAncestor(fg, 3) == target:  # 3: GA_ROOTOWNER
            return 0
        return target

    def snapshot(self, hwnd: int = 0):
        """Image of the foreground (or given) window (Windows). If no window is found, None: the reflex continues
        without an image."""
        import sys

        if sys.platform != "win32":
            return None
        import ctypes
        import ctypes.wintypes as wintypes

        from alice.tools.imaging import screen_capture
        from PIL import Image

        from alice.tools.computer import _dpi_aware

        _dpi_aware()
        u32 = ctypes.windll.user32
        hwnd = hwnd or u32.GetForegroundWindow()
        if not hwnd:
            self._rect = None  # an old window's position would place this screen's items and clicks wrongly
            return None
        # The window and the dialogs it opens (Notepad's Save window sticks out of the main window;
        # the position of its Cancel button, outside it, was unknown).
        root = u32.GetAncestor(hwnd, 3) or hwnd  # 3: GA_ROOTOWNER
        hwnds = [root]

        def owned(h: int, _lparam: int) -> bool:
            if h != root and u32.IsWindowVisible(h) and u32.GetAncestor(h, 3) == root:
                hwnds.append(h)
            return True

        u32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(owned), 0)
        rects = []
        for h in hwnds:
            r = wintypes.RECT()
            if u32.GetWindowRect(h, ctypes.byref(r)) and r.right - r.left >= 50 and r.bottom - r.top >= 50:
                rects.append((r.left, r.top, r.right, r.bottom))
        with screen_capture() as sct:
            v = sct.monitors[0]
            box = window_union(rects, (v["left"], v["top"], v["left"] + v["width"], v["top"] + v["height"]))
            if box is None:
                self._rect = None
                return None
            left, top, w, h = box
            raw = sct.grab({"left": left, "top": top, "width": w, "height": h})
        self._rect = box
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    @contextmanager
    def _drive(self, action: str) -> Iterator[None]:
        """Round every real input that doesn't go through act(): the mode, the Drive switch, the user's takeover and what
        they say meanwhile count for it too (#1613)."""
        from alice.modes import drive
        from alice.modes.policy import guard
        from alice.telemetry import request

        ctx = getattr(self, "ctx", None)
        guard(ctx, "reflex", action)
        _never_in_preview(ctx, action)
        with drive.driving(ctx):
            request.acted(ctx)
            yield

    def click_at(self, fx: float, fy: float) -> None:
        from alice.modes.drive import clear_of_bar
        from alice.tools.computer import _pyautogui

        if self._rect is None:
            raise RuntimeError("a screenshot must be taken first")
        self._guard("click_at")
        left, top, w, h = self._rect
        at = round(left + fx * w), round(top + fy * h)
        with self._drive("click"), clear_of_bar(at):
            _pyautogui().click(*at)

    def drag_at(self, fx: float, fy: float, tx: float, ty: float) -> None:
        """Drag from one spot seen in the image to another (0-1 fractions): card, piece, unit."""
        from alice.modes.drive import clear_of_bar
        from alice.safety.killswitch import mouse_button_held
        from alice.tools.computer import _pyautogui

        if self._rect is None:
            raise RuntimeError("a screenshot must be taken first")
        self._guard("drag_at")
        left, top, w, h = self._rect
        pg = _pyautogui()
        at, to = (round(left + fx * w), round(top + fy * h)), (round(left + tx * w), round(top + ty * h))
        with self._drive("drag"), clear_of_bar(at, to):
            pg.moveTo(*at)
            with mouse_button_held("left"):  # an abort during the drag lifts the left button
                pg.dragTo(*to, duration=0.5, button="left")

    def click(self, element_id: int) -> None:
        from alice.tools.desktop import ui_act

        self._reset_outcome()
        ui_act(self.ctx, element_id, "click")
        self.last_outcome = self._ui_outcome()

    def type(self, element_id: int, text: str, submit: bool) -> None:
        from alice.tools.computer import press_keys
        from alice.tools.desktop import ui_act

        self._guard("type")
        self._reset_outcome()
        ui_act(self.ctx, element_id, "set_text", text)
        self.last_outcome = self._ui_outcome()
        if submit:
            press_keys("enter")

    def scroll(self, down: bool) -> None:
        from alice.tools.computer import _pyautogui, notch

        _pyautogui().scroll((-5 if down else 5) * notch())  # DPI awareness and the corner failsafe, like every other action

    def back(self) -> None:
        from alice.tools.computer import press_keys

        press_keys("alt+left")

    def press_enter(self) -> None:
        from alice.tools.computer import press_keys

        press_keys("enter")
