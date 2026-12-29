"""Three more things that need no model, each in the window the user is in: moving it to a side or to the other screen, typing
what was dictated, and showing where a button is.

`match` only reads the words. Whether it can be done here and now is asked at `ready`, right before: a window that is open, a
field that has the keyboard, exactly one button with that name. Where that fails, the request goes to the model as it always did.
"""

from __future__ import annotations

import re
import sys
import time
from typing import Any

from alice.reflex.target import norm

TYPED = 600  # characters of a dictated text; longer ones come from a model or from a file

# ------------------------------------------------------------------ the words
_SIDE = {"sola": "left", "saga": "right", "left": "left", "right": "right"}
_WINDOW_TR = r"(?:(?:bu )?pencereyi|(?:bu )?ekrani)"
_OTHER_TR = r"(?:obur|diger|oteki|ikinci|2\.?) (?:ekran|monitor)(?:a|e)"
_ARRANGE = [
    re.compile(r"^(?P<win>(?:bu )?pencereyi) (?:ekranin )?(?P<side>sola|saga|sol tarafa|sag tarafa) (?:yasla|al|koy|daya|tasi|cek)$"),
    re.compile(r"^(?P<name>.+) (?P<side>sola|saga|sol tarafa|sag tarafa) (?:yasla|daya)$"),
    re.compile(rf"^(?P<win>(?:bu )?pencereyi|bunu) (?P<other>{_OTHER_TR}) (?:al|tasi|gonder|koy|at|gecir)$"),
    re.compile(rf"^(?P<name>.+) (?P<other>{_OTHER_TR}) (?:al|tasi|koy|at|gecir)$"),
    re.compile(r"^(?:snap|move|put|dock) (?P<win>(?:this |the )?window) (?:on |to )?(?:the )?(?P<side>left|right)(?: side| half)?(?: of the screen)?$"),
    re.compile(r"^(?:snap|dock) (?P<name>.+?) (?:on |to )?(?:the )?(?P<side>left|right)(?: side| half)?(?: of the screen)?$"),
    re.compile(r"^(?:move|put|send) (?P<win>(?:this |the )window|this|it) (?:on |to )(?:the |my )?(?P<other>other|second) (?:screen|monitor|display)$"),
    re.compile(r"^(?:move|put) (?P<name>.+?) (?:on |to )(?:the |my )?(?P<other>other|second) (?:screen|monitor|display)$"),
]
_NOT_A_WINDOW = re.compile(r"\b(metni|metin|yazi\w*|resm\w*|resim\w*|baslig\w*|paragraf\w*|tablo\w*|text|image|picture|title|table|paragraph|bunu|"
                           r"sunu|onu|this|that|it|imlec\w*|fare\w*|mouse|cursor|dosya\w*|file)\b")

_DICTATED = [
    re.compile(r"^\s*(?:buraya\s+)?(?:şunu|sunu|şöyle|şunları)\s+yaz(?P<sign>\s*[:,]\s*|\s+)(?P<text>.+?)\s*$", re.I | re.S),
    re.compile(r"^\s*(?:buraya\s+)?yaz(?P<sign>\s*:\s*)(?P<text>.+?)\s*$", re.I | re.S),
    re.compile(r"^\s*(?:buraya\s+)?[\"“](?P<text>[^\"”]+)[\"”]\s+yaz\s*[.!]?\s*$", re.I),
    re.compile(r"^\s*type(?:\s+(?:this|the following))?(?P<sign>\s*:\s*)(?P<text>.+?)\s*$", re.I | re.S),
    re.compile(r"^\s*type\s+[\"“](?P<text>[^\"”]+)[\"”]\s*[.!]?\s*$", re.I),
]
_THEN = re.compile(r"(^(ve|sonra|and|then)\b|\b(gonder|yolla|send( it)?|enter'?a bas|press enter|cevir|translate)[.! ]*$)")

# Without a colon these words say how to write, not what: "şöyle yaz daha kibar olsun", "şunu yaz bana mail olarak"
_HOW = re.compile(r"^(daha|bana|biraz daha|bir daha)\b|\b(olarak|dille|dilde|sekilde|bicimde|uslupla|tonda|bir daha|tekrar|yeniden)[.! ]*$|"
                  r"\b(kibar|resmi|samimi|kisa|uzun|sade|basit|guzel|duzgun|net|nazik|ciddi|komik) olsun[.! ]*$")

# ... and these, right after "şunu yaz", ask or talk about it: "şunu yaz mı diyorsun", "şunu yaz dediğimde bekle"
_ABOUT_IT = re.compile(r"^(m[iu](sin|siniz|yim|yiz)?|dedi\w*|deyince|dersem|desem)\b")

_THING = r"(?:dugme|buton|tus|simge|ikon|sekme|menu|kutu|alan)\w*"
_WHERE = [re.compile(rf"^(?P<name>.+?)(?: (?P<thing>{_THING}))? (?:nerede|nerde)(?: (?:acaba|goster))?$"),
          re.compile(r"^where(?: is|'s|s) (?:the )?(?P<name>.+?)(?: (?P<thing>button|icon|tab|menu|field|box))?$"),
          re.compile(rf"^(?P<name>.+?) (?P<thing>{_THING})(?:n?[iu]n|in|un)? (?:yerini )?goster$")]


def match(text: str, low: list[str]) -> tuple[str, str, str] | None:
    """(kind, what to do, whose) for these words: ("window", "left", "Chrome"), ("type", "the text", ""), ("show", "kaydet", "")."""
    for rx in _DICTATED:
        if m := rx.match(text or ""):
            said = m["text"].strip()
            if said[:1] in "\"“" and said[-1:] in "\"”" and len(said) > 2:
                said = said[1:-1]
            loose = "sign" in m.groupdict() and not (m["sign"] or "").strip()
            words = norm(said)
            if not words.strip() or len(said) > TYPED or _THEN.search(words) or loose and (len(words.split()) < 2 or _HOW.search(words) or _ABOUT_IT.search(words)):
                return None
            return "type", said, ""
    if len(text or "") > 80 or not low:
        return None
    t = " ".join(low)
    for rx in _ARRANGE:
        if m := rx.match(t):
            got = m.groupdict()
            name = got.get("name") or ""
            if name and (_NOT_A_WINDOW.search(name) or len(name.split()) > 4):
                return None
            side = (got.get("side") or "").replace("sol tarafa", "sola").replace("sag tarafa", "saga")
            return "window", _SIDE[side] if side else "other_screen", re.sub(r" (penceresini|window)$", "", name)
    for rx in _WHERE:
        if (m := rx.match(t)) and 1 <= len(m["name"].split()) <= 4 and len(m["name"]) > 1:
            return "show", m["name"], m["thing"] or ""
    return None


# ------------------------------------------------------------------ a window to a side
def window_called(name: str, windows: list[Any]) -> Any:
    """The open window of the app with this name, with or without the ending of a Turkish case; None when none or several apps have it."""
    from alice.reflex.instant import _app_window

    word = name.replace("’", "'").split("'")[0].strip()
    tries = [name, word, re.sub(r"[iu]$", "", word), re.sub(r"[yn][iu]$", "", word)]
    for want in dict.fromkeys(w for w in tries if len(w) >= 3):
        if hit := [w for w in windows if _app_window(want, [w])]:
            return hit[0]  # the first is the one furthest in front
    return None


def move(handle: int, where: str) -> str:
    """Windows: put a window on the left or right half of its screen, or on the next screen. The size of a window has an edge that is not
    seen; without taking that off, two windows side by side have a gap."""
    import ctypes
    from ctypes import wintypes

    from alice.tools.base import ToolError

    u, dwm = ctypes.windll.user32, ctypes.windll.dwmapi  # type: ignore[attr-defined]
    u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    u.MonitorFromWindow.restype = wintypes.HMONITOR
    u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    h = wintypes.HWND(handle)

    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("all", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

    def area(monitor: Any) -> Any:
        info = Info(size=ctypes.sizeof(Info))
        if not u.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise ToolError("Windows did not say how large the screen is")
        return info.work

    def seen() -> Any:
        r = wintypes.RECT()
        if dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)):  # as it is drawn, without the edge
            u.GetWindowRect(h, ctypes.byref(r))
        return r

    def put(left: int, top: int, width: int, height: int) -> None:
        whole, drawn = wintypes.RECT(), seen()
        u.GetWindowRect(h, ctypes.byref(whole))
        a, b = drawn.left - whole.left, drawn.top - whole.top
        c, d = whole.right - drawn.right, whole.bottom - drawn.bottom
        if not u.SetWindowPos(h, None, left - a, top - b, width + a + c, height + b + d, 0x0014):  # no other order, not to the front
            raise ToolError("the window can't be moved (it may belong to a program that runs as administrator)")

    before = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels on every screen
    try:
        if not u.IsWindow(h):
            raise ToolError("the window is gone")
        here, full = u.MonitorFromWindow(h, 2), bool(u.IsZoomed(h))
        if full or u.IsIconic(h):
            u.ShowWindow(h, 9)  # restore: a maximized window is not moved
        if where in ("left", "right"):
            w = area(here)
            half = (w.right - w.left) // 2
            box = (w.left if where == "left" else w.right - half, w.top, half, w.bottom - w.top)
            put(*box)
            put(*box)  # the edge is another one once it has its new size
            r = seen()
            if abs(r.left - box[0]) > 24:
                raise ToolError("the window did not go there")
            return f"it is on the {where} half of the screen"
        screens: list[Any] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)  # type: ignore[attr-defined]
        def each(m: Any, _dc: Any, _r: Any, _l: Any) -> bool:
            screens.append(m)
            return True

        u.EnumDisplayMonitors(None, None, each, 0)
        if len(screens) < 2:
            raise ToolError("there is only one screen")
        to = area(screens[(screens.index(here) + 1) % len(screens)] if here in screens else screens[0])
        frm, r = area(here), seen()
        wide, high = min(r.right - r.left, to.right - to.left), min(r.bottom - r.top, to.bottom - to.top)

        def along(at: int, size: int, a0: int, a1: int, b0: int, b1: int) -> int:
            """The same place on the other screen: what was in the middle is in the middle."""
            free = max(1, a1 - a0 - size)
            return round(b0 + min(1.0, max(0.0, (at - a0) / free)) * max(0, b1 - b0 - size))

        box = (along(r.left, wide, frm.left, frm.right, to.left, to.right), along(r.top, high, frm.top, frm.bottom, to.top, to.bottom), wide, high)
        put(*box)
        put(*box)
        if full:
            u.ShowWindow(h, 3)
        return "it is on the other screen"
    finally:
        u.SetThreadDpiAwarenessContext(ctypes.c_void_p(before))


# ------------------------------------------------------------------ dictated text
def field_ready() -> bool:
    """Does a field that can be written in have the keyboard? A password is never typed for anyone."""
    from alice.tools import typed

    f = typed.focus()
    return f is not None and f.field and not f.password


def write(text: str) -> str:
    """Type into the field that has the keyboard, and look whether it is there."""
    from alice.tools import typed
    from alice.tools.base import ToolError
    from alice.tools.hands import type_out

    f = typed.focus()
    if f is None or not f.field or f.password:
        raise ToolError("no field has the keyboard, so nothing was typed")
    before = typed.before_caret(f, min(typed.BACK, len(text) + 20))
    type_out(text.replace("\n", " "))  # one line: Enter could send it
    got = typed.landed(f, text.replace("\n", " "), before, time.sleep)
    if got == typed.NOT_IN:
        raise ToolError("the text was sent, but it is not in the field")
    return "typed it" + (", it is in the field" if got == typed.IN else "")


# ------------------------------------------------------------------ where is it?
def spot(name: str, thing: str, window: Any) -> tuple[float, float, float, float] | None:
    """The place of the one control in this window that has exactly this name. Without "button" or the like in the question it has to be
    one that is pressed or written in, and no link: "Ankara nerede?" is no question about the page."""
    if sys.platform != "win32" or window is None or not getattr(window, "handle", 0) or window.rect is None:
        return None
    try:
        from alice.reflex.target import tokens
        from alice.tools import by_name, named

        edges = tuple(float(v) for v in window.rect)
        found = named._asks()._in(window.handle, name, edges)  # type: ignore[arg-type]
        words = len(tokens(name))
        kinds = by_name.PRESSED | by_name.FIELDS - {50030}
        rows = [t for t in found if named.called(name, t.name) == 1 and t.kind in kinds
                and len(tokens(t.name)) <= words + (2 if thing else 0) and (thing or t.kind != 50005)]
        rows.sort(key=lambda t: (len(tokens(t.name)) != words, named._area(t.rect)))
        exact = [t for t in rows if len(tokens(t.name)) == words]
        apart: list[Any] = []
        for t in exact or rows:
            if not any(min(named._area(t.rect), named._area(o.rect)) * 0.5 < named._shared(t.rect, o.rect) for o in apart):
                apart.append(t)
        return apart[0].rect if len(apart) == 1 else None
    except Exception:  # noqa: BLE001 - no UI Automation here: the model looks
        return None


def show(ctx: Any, rect: tuple[float, float, float, float], name: str) -> str:
    """Circle it. Nothing is clicked."""
    from alice.hud.guide_overlay import GuideOverlay, Target
    from alice.tools.base import ToolError

    if not GuideOverlay(ctx).circle(Target(rect=rect), name[:60]).get("sent"):
        raise ToolError("the drawing did not reach the screen")
    return f"circled '{name}' on the screen"
