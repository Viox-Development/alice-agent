"""The text selected in a window, for the ALICE Live bar's attach button (#1588).

Read through accessibility only: UI Automation's TextPattern on Windows, AXSelectedText through System Events on macOS,
the text interface of AT-SPI on Linux. A window keeps its selection while the bar is in front, so nothing has to be
pressed in it. The clipboard is not used: copying means pressing Ctrl+C in the user's window, which stops the program
running in a terminal and copies a whole line in some editors when nothing is selected.

An app that doesn't tell what is selected in it reads as "nothing selected": the bar then attaches the whole window.
"""

from __future__ import annotations

import subprocess
import sys
import time
from typing import Any

MAX_TEXT = 20_000  # characters: several pages; more than this is a file to attach, not a passage to point at
BUDGET = 1.2  # seconds to look for the selection, before the whole window is taken instead
MAX_DEPTH = 14


def read(title: str, app: str = "", handle: int = 0, budget: float = BUDGET) -> str:
    """The selected text of the window with this title (and, on Windows, handle), or "" (nothing selected, or the app doesn't say)."""
    try:
        if sys.platform == "win32":
            text = _windows(title, handle, budget)
        elif sys.platform == "darwin":
            text = _mac(app)
        elif sys.platform.startswith("linux"):
            text = _linux(title, budget)
        else:
            text = ""
    except Exception:  # noqa: BLE001 - no accessibility here: the window itself can still be attached
        return ""
    return text if text.strip() else ""


# ------------------------------------------------------------------ Windows
def _windows(title: str, handle: int, budget: float) -> str:
    import ctypes

    from alice import uia

    uia.ready()
    from pywinauto import Desktop

    deadline = time.monotonic() + budget
    # without a handle, by its exact title: listing every window to find one takes about a second
    hwnd = handle or (ctypes.windll.user32.FindWindowW(None, title) if title else 0)  # type: ignore[attr-defined]
    if not hwnd:
        return ""
    return uia_selection(Desktop(backend="uia").window(handle=hwnd).wrapper_object(), deadline)


def uia_selection(win: Any, deadline: float) -> str:
    """The first selection found in a UI Automation tree. Only documents and fields are asked: every piece of text on a
    page has the pattern too, and each question goes to the other program and back."""
    for el in win.iter_descendants(depth=MAX_DEPTH):
        if time.monotonic() > deadline:
            return ""
        try:
            info = el.element_info
            if info.control_type not in ("Document", "Edit") and "Term" not in (info.class_name or ""):
                continue
            if info.element.CurrentIsPassword:
                continue
            if info.class_name == "Edit" and info.handle:  # the old kind of field (Notepad's, dialogs') has no TextPattern
                parts = [field_selection(info.handle)]
            else:
                ranges = el.iface_text.GetSelection()
                parts = [ranges.GetElement(i).GetText(MAX_TEXT + 1) for i in range(ranges.Length)]
        except Exception:  # noqa: BLE001 - no TextPattern, or the element is gone: look further
            continue
        # a terminal's lines come padded with spaces to its full width
        lines = "\n".join(p for p in parts if p).replace("\r\n", "\n").replace("\r", "\n").split("\n")
        text = "\n".join(line.rstrip() for line in lines)
        if text.strip():
            return text
    return ""


def field_selection(hwnd: int) -> str:
    """The selected part of a standard Windows text field, asked with its own messages."""
    import ctypes
    from ctypes import wintypes

    def ask(msg: int, a: Any, b: Any) -> int:
        out = ctypes.c_size_t(0)
        ok = ctypes.windll.user32.SendMessageTimeoutW(  # type: ignore[attr-defined]
            wintypes.HWND(hwnd), msg, a, b, 2, 500, ctypes.byref(out))  # SMTO_ABORTIFHUNG, half a second
        return out.value if ok else 0

    start, end = wintypes.DWORD(0), wintypes.DWORD(0)
    ask(0xB0, ctypes.byref(start), ctypes.byref(end))  # EM_GETSEL
    if end.value <= start.value:
        return ""
    size = min(ask(0x0E, None, None), end.value) + 1  # WM_GETTEXTLENGTH
    text = ctypes.create_unicode_buffer(size)
    ask(0x0D, ctypes.c_size_t(size), text)  # WM_GETTEXT
    units = text.value.encode("utf-16-le", "surrogatepass")  # Windows counts UTF-16 units: an emoji is two
    return units[2 * start.value:2 * end.value].decode("utf-16-le", "ignore")


# ------------------------------------------------------------------ macOS
# The app's own focused element keeps its selection while the bar has the keyboard.
MAC_SCRIPT = '''on run argv
  tell application "System Events"
    set p to first application process whose name is (item 1 of argv)
    set f to value of attribute "AXFocusedUIElement" of p
    if subrole of f is "AXSecureTextField" then return ""
    return value of attribute "AXSelectedText" of f
  end tell
end run'''


def _mac(app: str, run: Any = None) -> str:
    if not app:
        return ""
    r = (run or subprocess.run)(["osascript", "-e", MAC_SCRIPT, app], capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=3)
    out = (r.stdout or "").removesuffix("\n") if r.returncode == 0 else ""
    return "" if out == "missing value" else out


# ------------------------------------------------------------------ Linux
def _linux(title: str, budget: float, atspi: Any = None) -> str:
    from alice.tools import atspi as tree

    atspi = atspi or tree.load()
    deadline = time.monotonic() + budget
    queue = [(tree.find_window(atspi, title), 0)]
    while queue and time.monotonic() < deadline:
        acc, d = queue.pop(0)
        if d < MAX_DEPTH:
            queue.extend((c, d + 1) for c in tree._children(acc))
        try:
            if (acc.get_role_name() or "").lower() == "password text":
                continue
            t = acc.get_text_iface()
            ranges = [t.get_selection(i) for i in range(t.get_n_selections())] if t is not None else []
            parts = [t.get_text(r.start_offset, r.end_offset) for r in ranges if r.end_offset > r.start_offset]
        except Exception:  # noqa: BLE001 - elements can disappear while they are read
            continue
        text = "\n".join(p for p in parts if p)
        if text.strip():
            return text
    return ""
