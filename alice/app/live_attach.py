"""ALICE Live: attach the window in front (#1558). One press in the bar takes the window the user was using (the one
in front of everything but the bar itself): a picture of it and the text its accessibility tree reads (UI
Automation on Windows, AT-SPI on Linux, Accessibility on macOS). The bar shows what was taken and sends it with the
next message, so "what is this?" needs no extra screenshot step.

Every picture goes through the screen capture guard (alice.safety.privacy): a window of an app the user excluded
([safety] never_capture_apps) is never taken, and any excluded window overlapping it is painted black.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

from alice.i18n import _

BAR_TITLE = "ALICE Live"
MAX_TEXT = 6000  # characters of window text: enough for a page of a chat or a form, small next to the picture
MAX_WIDTH = 1366  # the picture's width, as the computer tool's screenshots
MIN_SIZE = 40  # px: a window smaller than this is a tooltip or a shadow, not what the user was looking at


class AttachError(RuntimeError):
    """Why nothing was attached, in words for the user."""


def front_window(windows: list[Any] | None = None) -> Any:
    """The window the user was using: the top one that is not the bar. Windows lists them front to back; elsewhere,
    where the list has no order, the window the system says is in front."""
    from alice.safety import privacy

    wins = privacy.visible_windows(fresh=True) if windows is None else windows
    if wins is not None and sys.platform == "win32":
        for w in wins:
            if (w.title or "").strip() == BAR_TITLE or w.rect is None:
                continue
            left, top, right, bottom = w.rect
            if right - left >= MIN_SIZE and bottom - top >= MIN_SIZE and (w.title or w.process):
                return w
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


def capture(cfg: Any) -> dict[str, Any]:
    """The window in front: {"title", "app", "image" (PNG, base64), "text"}. AttachError when there is none, or it
    belongs to an app the user excluded from captures."""
    from alice.safety import privacy

    win = front_window()
    if win is None:
        raise AttachError(_("no window to attach: click the window you mean first, then press attach"))
    pol = privacy.current_policy()
    if pol.active and privacy.excluded_app(win, pol):
        raise AttachError(_("{app} is excluded from screen captures (Settings > Privacy)",
                            app=win.process or win.title or _("this app")))
    try:
        image = _picture(win.rect)
    except Exception as e:  # noqa: BLE001 - no mss, no display: say so instead of sending nothing silently
        raise AttachError(_("could not take a picture of the window: {error}", error=type(e).__name__)) from None
    return {"title": (win.title or win.process or "").strip()[:120], "app": (win.process or "").strip()[:60],
            "image": image, "text": _text(win.title)}
