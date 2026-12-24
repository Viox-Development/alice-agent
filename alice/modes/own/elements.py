"""What the thing under a point offers to accessibility software (UI Automation), for toolkits that take neither messages nor
a finger well. Each returns False when the thing offers nothing of the kind; nothing was done then."""

from __future__ import annotations

import time
from typing import Any, Callable

UP = 5  # a text or an icon inside a button has the button above it
PAGE = 5  # notches: about a page
NO_BUTTON = (50004, 50030, 50032, 50033)  # Edit, Document, Window, Pane: a press there is for the place, not for the thing
TAKE_FOCUS = 1  # SELFLAG_TAKEFOCUS
TAKES = 0.3  # s a field has to say that it has the keyboard
FIELDS = (50004, 50030, 50003)  # Edit, Document, ComboBox
_written: dict[str, Any] = {"at": None, "text": None}  # what ALICE has put into the field so far


def _chain(x: int, y: int, up: int = UP) -> list[Any]:
    import ctypes.wintypes as wintypes

    from alice import uia

    uia.ready()
    from pywinauto.uia_defines import IUIA

    iuia = IUIA().iuia
    el, out = iuia.ElementFromPoint(wintypes.POINT(int(x), int(y))), []
    walker = iuia.ControlViewWalker
    while el and len(out) < up:
        out.append(el)
        el = walker.GetParentElement(el)
    return out


def _pattern(el: Any, name: str) -> Any:
    from alice import uia

    uia.ready()
    from pywinauto.uia_defines import NoPatternInterfaceError, get_elem_interface

    try:
        return get_elem_interface(el, name)
    except (NoPatternInterfaceError, ValueError, OSError):
        return None


def press(x: int, y: int) -> bool:
    _written["at"] = None
    try:
        for el in _chain(x, y):
            if not el.CurrentIsEnabled or el.CurrentControlType in NO_BUTTON:
                return False
            if (p := _pattern(el, "Invoke")) is not None:
                p.Invoke()
                return True
            if (p := _pattern(el, "Toggle")) is not None:
                p.Toggle()
                return True
            if (p := _pattern(el, "SelectionItem")) is not None:
                p.Select()
                return True
            if (p := _pattern(el, "ExpandCollapse")) is not None:
                (p.Collapse if p.CurrentExpandCollapseState == 1 else p.Expand)()
                return True
    except Exception:  # noqa: BLE001 - it went away, or its accessibility side is broken
        return False
    return False


def _quietly(el: Any, act: Callable[[Any], Any]) -> bool:
    """Through the pattern that doesn't bring the element's window to the front (#1846). UI Automation's own SetFocus and
    SetValue do. False: it has no such pattern, or that refused."""
    from alice.modes.background import win32

    try:
        act(win32._legacy(el))
        return True
    except Exception:  # noqa: BLE001 - then the other way
        return False


def _cursor(el: Any, x: int, y: int) -> bool:
    """The text cursor to the point."""
    import ctypes.wintypes as wintypes

    p = _pattern(el, "Text")
    if p is None:
        return False
    try:
        there = p.RangeFromPoint(wintypes.POINT(int(x), int(y)))
        there.MoveEndpointByRange(1, there, 0)  # its end to its start: nothing selected
        there.Select()
        return True
    except Exception:  # noqa: BLE001 - it can't say what is there
        return False


def focus(x: int, y: int, wake: Callable[[], None]) -> bool | None:
    """The keyboard to the field at the point, and the cursor there. wake: makes its window active for itself, without which a
    WPF field in a window behind doesn't take it. None: it has the keyboard, but where the cursor stands is for a finger to say."""
    try:
        for el in _chain(x, y, up=2):
            if el.CurrentControlType in FIELDS and el.CurrentIsKeyboardFocusable:
                for _ in range(2):  # a program that has just started may miss the first
                    wake()
                    if not _quietly(el, lambda p: p.Select(TAKE_FOCUS)):
                        break
                    end = time.monotonic() + TAKES
                    while time.monotonic() < end:
                        if el.CurrentHasKeyboardFocus:
                            return _cursor(el, x, y) or None
                        time.sleep(0.01)
                el.SetFocus()
                return None
    except Exception:  # noqa: BLE001
        return False
    return False


def scroll(x: int, y: int, notches: float, sideways: bool = False) -> bool:
    try:
        for el in _chain(x, y, up=12):
            p = _pattern(el, "Scroll")
            if p is None or not (p.CurrentHorizontallyScrollable if sideways else p.CurrentVerticallyScrollable):
                continue
            big, small = divmod(abs(notches), PAGE)
            forward = notches > 0 if sideways else notches < 0
            for amount, count in ((3 if forward else 0, int(big)), (4 if forward else 1, round(small) * 3)):  # large, then small steps
                for _ in range(count):
                    p.Scroll(*((amount, 2) if sideways else (2, amount)))  # 2: not in this direction
            return True
    except Exception:  # noqa: BLE001
        return False
    return False


def write(at: tuple[int, int] | None, text: str) -> bool:
    """Text into the field at the point, when it is empty or holds only what ALICE has put there: where the cursor stands in
    other text can't be told from here."""
    if at is None or "\n" in text:
        return False
    try:
        for el in _chain(*at, up=3):
            p = _pattern(el, "Value")
            if p is None or p.CurrentIsReadOnly:
                continue
            now = str(p.CurrentValue or "")
            if now and not (_written["at"] == at and _written["text"] == now):
                return False
            whole = now + text
            if not _quietly(el, lambda quiet, whole=whole: quiet.SetValue(whole)) or str(p.CurrentValue or "") == now:
                p.SetValue(whole)
            _written.update(at=at, text=whole)
            return str(p.CurrentValue or "") == whole
    except Exception:  # noqa: BLE001
        return False
    return False


def field(root: int, at: tuple[int, int] | None) -> tuple[str, str]:
    """(name, role) of the field that has the keyboard in a window that is not in front. Where it can't be told which one that
    is, but the window has a field that hides its text, the role is "password": then the user is asked."""
    if not root:
        return "", ""
    try:
        from alice import uia

        uia.ready()
        from pywinauto.uia_defines import IUIA

        iuia = IUIA().iuia
        if at is not None:
            for el in _chain(*at, up=3):
                if el.CurrentIsPassword:
                    return str(el.CurrentName or "")[:120], "password"
        window, focused, hides = iuia.ElementFromHandle(root), iuia.CreatePropertyCondition(30008, True), iuia.CreatePropertyCondition(30019, True)
        el = window.FindFirst(4, focused)  # 4: everything in it
        if el and el.CurrentControlType in FIELDS:
            return str(el.CurrentName or "")[:120], "password" if el.CurrentIsPassword else ""
        return ("", "password") if window.FindFirst(4, hides) else ("", "")
    except Exception:  # noqa: BLE001 - no accessibility side: as for the window in front
        return "", ""
