"""ALICE Live: attach the window in front, the text selected in it, or a part of the screen (#1558, #1588). One press in the bar takes the window the user was using (the one
in front of everything but the bar itself): a picture of it and the text its accessibility tree reads (UI
Automation on Windows, AT-SPI on Linux, Accessibility on macOS). The bar shows what was taken and sends it with the
next message, so "what is this?" needs no extra screenshot step. When text is selected in that window, the text alone
is taken: it says exactly what is meant, and no picture goes out. A part of the screen is picked with the mouse.

Every picture goes through the screen capture guard (alice.safety.privacy): a window of an app the user excluded
([safety] never_capture_apps) is never taken, and any excluded window overlapping it is painted black.
"""

from __future__ import annotations

import base64
import struct
import subprocess
import sys
import threading
from types import SimpleNamespace
from typing import Any

from alice.i18n import _

BAR_TITLE = "ALICE Live"
MAX_TEXT = 6000  # characters of window text: enough for a page of a chat or a form, small next to the picture
MAX_WIDTH = 1366  # the picture's width, as the computer tool's screenshots
PICK_SECONDS = 90  # how long the screen waits for the user to pick an area, before it is given back
MIN_SIZE = 40  # px: a window smaller than this is a tooltip or a shadow, not what the user was looking at


class AttachError(RuntimeError):
    """Why nothing was attached, in words for the user."""


def _on_the_desktop(handle: int) -> bool:
    """Windows: a window the user works in. Not the taskbar, an overlay that lets clicks through (ALICE's own, a
    graphics card's), or a suspended Store app, which Windows keeps "visible"."""
    if not handle or sys.platform != "win32":
        return True
    import ctypes

    if ctypes.windll.user32.GetWindowLongW(handle, -20) & (0x20 | 0x80 | 0x08000000):  # type: ignore[attr-defined]
        return False  # WS_EX_TRANSPARENT, _TOOLWINDOW, _NOACTIVATE
    cloaked = ctypes.c_uint(0)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(handle), 14, ctypes.byref(cloaked), 4)  # type: ignore[attr-defined]
    return not cloaked.value  # DWMWA_CLOAKED


def front_window(windows: list[Any] | None = None) -> Any:
    """The window the user was using: the top one that is not the bar. Windows and macOS list them front to back;
    elsewhere, where the list has no order, the window the system says is in front."""
    from alice.safety import privacy

    wins = privacy.visible_windows(fresh=True) if windows is None else windows
    if wins is not None and sys.platform in ("win32", "darwin"):
        for w in wins:
            # No title: the taskbar, which stays above every window, or on macOS, without the Screen Recording
            # permission, any window, the bar too. Program Manager is the desktop itself.
            if (w.title or "").strip() in ("", BAR_TITLE, "Program Manager") or w.rect is None:
                continue
            left, top, right, bottom = w.rect
            if right - left >= MIN_SIZE and bottom - top >= MIN_SIZE and _on_the_desktop(w.handle):
                return w
        if sys.platform == "win32":
            return None
    fg = privacy.foreground_window()
    if fg is not None and (fg.title or "").strip() == BAR_TITLE:
        return None  # the bar itself is in front: nothing to say about the window behind it without an order
    if fg is not None and fg.rect is None and wins:
        same = next((w for w in wins if w.title == fg.title and w.rect is not None), None)
        if same is not None:
            return same
    return fg


def _picture(rect: tuple[int, int, int, int] | None) -> str:
    from PIL import Image

    from alice.tools.imaging import image_to_png_b64, screen_capture

    with screen_capture() as sct:
        if rect is None:
            area = sct.monitors[1]
        else:
            left, top, right, bottom = rect
            area = {"left": left, "top": top, "width": right - left, "height": bottom - top}
        shot = sct.grab(area)  # the privacy guard paints excluded windows black here
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    b64, _scale = image_to_png_b64(img, MAX_WIDTH)
    return b64


def _text(title: str) -> str:
    """The window's words, from its accessibility tree: names and values of what it shows. "" when it can't be read."""
    from alice.tools.desktop import collect_ui_elements

    try:
        _title, items = collect_ui_elements(SimpleNamespace(state={}), title=title or None, limit=200, budget=2.0)
    except Exception:  # noqa: BLE001 - the picture alone is still worth attaching
        return ""
    lines: list[str] = []
    seen: set[str] = set()
    for it in items:
        words = " ".join(str(x) for x in (it.get("name"), it.get("value")) if x).strip()
        if words and words not in seen:
            seen.add(words)
            lines.append(words)
    text = "\n".join(lines)
    return text[:MAX_TEXT]


def capture(cfg: Any, whole: bool = False) -> dict[str, Any]:
    """The window in front: {"kind", "title", "app", "image" (PNG, base64), "text"}. "selection": the text selected in
    it, without a picture ("cut" when it was longer than is taken); "window": all of it, when nothing is selected or
    `whole` is asked for. AttachError when there is none, or it belongs to an app the user excluded from captures."""
    from alice.app import selected_text
    from alice.safety import privacy

    win = front_window()
    if win is None:
        raise AttachError(_("no window to attach: click the window you mean first, then press attach"))
    pol = privacy.current_policy()
    if pol.active and privacy.excluded_app(win, pol):
        raise AttachError(_("{app} is excluded from screen captures (Settings > Privacy)",
                            app=win.process or win.title or _("this app")))
    names = {"title": (win.title or win.process or "").strip()[:120], "app": (win.process or "").strip()[:60]}
    words = "" if whole else selected_text.read(win.title, win.process, win.handle)
    if words:
        return {"kind": "selection", **names, "image": "", "text": words[:selected_text.MAX_TEXT],
                "cut": len(words) > selected_text.MAX_TEXT}
    try:
        image = _picture(win.rect)
    except Exception as e:  # noqa: BLE001 - no mss, no display: say so instead of sending nothing silently
        raise AttachError(_("could not take a picture of the window: {error}", error=type(e).__name__)) from None
    return {"kind": "window", **names, "image": image, "text": _text(win.title)}


_picking = threading.Lock()


def area(cfg: Any, run: Any = None) -> dict[str, Any] | None:
    """A part of the screen, picked with the mouse: {"kind": "area", "image", "w", "h"}, or None when the user pressed
    Esc. Excluded apps in it are painted black, as in every capture."""
    from alice.runtime import console_python
    from alice.safety import privacy

    if privacy.current_policy().active and privacy.visible_windows(fresh=True) is None:
        # the bar is in front and nothing tells what is behind it: an excluded app could be in the picture
        raise AttachError(_("can't pick an area here: this system doesn't tell which windows are open, so the apps you "
                            "excluded from screen captures couldn't be left out"))
    if not _picking.acquire(blocking=False):
        raise AttachError(_("already picking an area: choose it on the screen, or press Esc"))
    try:
        r = (run or subprocess.run)([str(console_python()), "-m", "alice.app.pick_area"], capture_output=True,
                                    timeout=PICK_SECONDS, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return None  # nobody picked: the screen is given back
    except OSError as e:
        raise AttachError(_("could not select an area: {error}", error=e)) from None
    finally:
        _picking.release()
    if r.returncode != 0:
        why = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise AttachError(_("could not select an area: {error}", error=why[-1] if why else r.returncode))
    png = r.stdout or b""
    if not png.startswith(b"\x89PNG") or len(png) < 24:
        return None
    w, h = struct.unpack(">II", png[16:24])
    return {"kind": "area", "title": "", "app": "", "image": base64.b64encode(png).decode(), "text": "", "w": w, "h": h}
