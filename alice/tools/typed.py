"""Did the text get into the field, and is it a field at all?

`hands` typed blind: into whatever had the keyboard, and the answer was that the screen had changed. Here Windows is asked
(UI Automation) what has the keyboard before the first character, and what stands in front of the caret after the last.

Nothing is refused on a guess. Only a thing that takes no text for certain, a button or a link, or another field than the one
that was just clicked, stops the text; and "it is not there" is said only of a field that can be read and has not changed.
A game, a canvas or a terminal says nothing, and there the picture decides as before.

A password field is not read, neither before nor after, and what a field holds is never part of an answer or of a log.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator

FOCUS = 0.5  # s for the field that was clicked to get the keyboard
KEEPS = 0.15  # s after a click on a button, until the field that had the keyboard before is believed to have kept it
LANDS = 0.4  # s for the last characters to be in the field
LOOK = 0.02  # s between two looks
BACK = 400  # characters read back at most
TAIL = 60  # of the text that must be there

# UI Automation's numbers
_VALUE, _TEXT = 10002, 10014
EDIT, COMBO, DOCUMENT = 50004, 50003, 50030
TAKES_NONE = {50000: "button", 50002: "check box", 50005: "link", 50006: "picture", 50011: "menu entry", 50013: "choice",
              50019: "tab", 50031: "button"}

IN, NOT_IN, OTHER = "in", "not in", "other"
LANDED = "the text is in the field."
# Told after LANDED. A click into a text that stands there puts the caret where it hit, and what is typed goes into the middle of it
ALREADY = ("It stood there already, word for word, so it was not typed a second time. Only if they want it there twice: press ctrl+end "
           "before the text.")
TWICE = ("But the field holds it twice now: the same text stood there before. If once is meant, press ctrl+a before the text, that "
         "replaces everything in the field.")
MIDDLE = ("But it went into other text, there is more behind it in that field. If that is not meant, press ctrl+a before the text to "
          "replace everything, or ctrl+end to add it at the end.")


@dataclass
class Focus:
    """What has the keyboard."""

    name: str = ""
    kind: int = 0
    password: bool = False
    writable: bool | None = None  # None: it doesn't say
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    el: Any = None

    @property
    def field(self) -> bool:
        return self.writable is True or self.kind == EDIT and self.writable is not False

    def holds(self, at: tuple[int, int]) -> bool:
        left, top, right, bottom = self.rect
        return left - 4 <= at[0] <= right + 4 and top - 4 <= at[1] <= bottom + 4


def _uia() -> Any:
    from alice import uia

    uia.ready()
    from pywinauto.uia_defines import IUIA

    return IUIA()


def _pattern(el: Any, number: int, name: str) -> Any:
    from alice import uia

    uia.ready()
    from pywinauto.uia_defines import IUIA

    raw = el.GetCurrentPattern(number)
    return raw.QueryInterface(getattr(IUIA().ui_automation_client, name)) if raw else None


def _describe(el: Any) -> Focus:
    r = el.CurrentBoundingRectangle
    out = Focus(str(el.CurrentName or "")[:120], int(el.CurrentControlType), bool(el.CurrentIsPassword),
                rect=(r.left, r.top, r.right, r.bottom), el=el)
    if not out.password:
        try:
            value = _pattern(el, _VALUE, "IUIAutomationValuePattern")
            out.writable = None if value is None else not value.CurrentIsReadOnly
        except Exception:  # noqa: BLE001
            pass
    return out


def focus() -> Focus | None:
    """None: another system, or nobody says."""
    if sys.platform != "win32":
        return None
    try:
        return _describe(_uia().iuia.GetFocusedElement())
    except Exception:  # noqa: BLE001
        return None


def at_point(at: tuple[int, int]) -> Focus | None:
    if sys.platform != "win32":
        return None
    try:
        from ctypes.wintypes import tagPOINT

        return _describe(_uia().iuia.ElementFromPoint(tagPOINT(*at)))
    except Exception:  # noqa: BLE001
        return None


def before_caret(f: Focus, n: int) -> str | None:
    """The last `n` characters in front of the caret, or all of a short field. None: it can't be read."""
    if f.password or f.el is None:
        return None
    try:
        text = _pattern(f.el, _TEXT, "IUIAutomationTextPattern")
        if text is not None:
            chosen = text.GetSelection()
            if chosen is not None and chosen.Length:
                r = chosen.GetElement(chosen.Length - 1).Clone()
                r.MoveEndpointByRange(0, r, 1)  # from its end...
                r.MoveEndpointByUnit(0, 0, -n)  # ...so many characters back
                return str(r.GetText(n + 20) or "")
    except Exception:  # noqa: BLE001 - no caret to be had: the whole value then
        pass
    try:
        value = _pattern(f.el, _VALUE, "IUIAutomationValuePattern")
        return None if value is None else str(value.CurrentValue or "")
    except Exception:  # noqa: BLE001
        return None


def _all_of(f: Focus, n: int) -> Iterator[str]:
    """What the field holds, its first `n` characters at least, in the two ways a program may tell it."""
    if f.password or f.el is None:
        return
    try:
        text = _pattern(f.el, _TEXT, "IUIAutomationTextPattern")
        if text is not None:
            yield str(text.DocumentRange.GetText(n) or "")
    except Exception:  # noqa: BLE001
        pass
    try:
        value = _pattern(f.el, _VALUE, "IUIAutomationValuePattern")
        if value is not None:
            yield str(value.CurrentValue or "")
    except Exception:  # noqa: BLE001
        pass


def _exact(text: str) -> str:
    """Capitals, spaces and signs count here: whoever puts these right types nearly the same text again."""
    return re.sub("[\u200b\ufeff\ufffc]", "", text).replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ").strip("\n")


# ------------------------------------------------------------------ before
def stood(f: Focus | None, text: str) -> list[str]:
    """What a field held before this text is typed into it, as it is told in one way and the other."""
    return list(_all_of(f, 2 * len(text) + 40)) if f is not None and f.field else []


def stands(held: list[str], text: str) -> bool:
    """Is this very text all that the field held?"""
    if not (want := _exact(text)):
        return False
    # "milk", Enter, "milk", Enter: in a list the next line may well be the same
    return any(_exact(have) == want and not (text.endswith("\n") and have.endswith(("\n", "\r"))) for have in held)


def ready(clicked: tuple[int, int] | None, look: Callable[[], Focus | None], there: Callable[[tuple[int, int]], Focus | None],
          pause: Callable[[float], None]) -> tuple[Focus | None, str]:
    """(what has the keyboard, why the text must not go there). `clicked`: where the click right before it went. A field that is
    ready is seen at the first look; only another thing is given time to hand the keyboard over."""
    began = time.monotonic()
    end = began + FOCUS
    meant: Focus | None = None
    asked = False
    while True:
        f = look()
        if f is None:
            return None, ""
        wrong = ""
        if f.kind in TAKES_NONE and not f.field:
            wrong = f"a {TAKES_NONE[f.kind]} has the keyboard, no field"
        elif clicked is not None and f.field and not f.holds(clicked):
            if not asked:
                meant, asked = there(clicked), True
            if meant is not None and meant.field and meant.rect != f.rect:
                wrong = "another field than the one you clicked has the keyboard"
            elif meant is not None and meant.kind in TAKES_NONE and time.monotonic() - began < KEEPS:
                pause(LOOK)  # the button may take the keyboard yet; one in a toolbar leaves it where it is
                continue
        if not wrong or time.monotonic() >= end:
            return f, wrong
        pause(LOOK)


def wait_for_field(clicked: tuple[int, int], most: float = 0.12) -> None:
    """After a click: until the field has the keyboard, or as long as that takes where nobody says so."""
    end = time.monotonic() + most
    while (left := end - time.monotonic()) > 0:
        f = focus()
        if f is not None and f.field and f.holds(clicked):
            return
        time.sleep(min(left, LOOK))


# ------------------------------------------------------------------ after
_SAME = str.maketrans({"“": '"', "”": '"', "„": '"', "’": "'", "‘": "'", "–": "-", "—": "-", "…": "...", "\u200b": "", "\ufeff": "", "\ufffc": ""})


def plain(text: str) -> str:
    """Without what a program changes by itself: spaces and line ends, curly quotes, the capital letter at the start."""
    return re.sub(r"\s+", "", text.translate(_SAME)).replace("--", "-").replace("...", ".").casefold()


def judge(text: str, before: str | None, after: str | None) -> str:
    """IN, NOT_IN (nothing has changed), OTHER (something has, but this text is not to be seen there), "" = it can't be told."""
    if after is None:
        return ""
    want, have = plain(text)[-TAIL:], plain(after)
    if not want:
        return ""
    if want in have:
        # Already there before, and nothing new: "aaa" typed into a field that is full of them
        return "" if before is not None and before == after else IN
    digits = re.sub(r"\W", "", want)
    if digits and digits in re.sub(r"\W", "", have):  # a phone number, a date: the field puts its own signs between
        return IN
    if before is None:
        return ""
    return NOT_IN if plain(before) == have else OTHER


def beside(f: Focus, text: str, held: list[str]) -> str:
    """What the field holds besides the text that has just been typed, if that is hardly meant. Its words are not told.
    `held`: what it held before. What a browser has completed did not stand there, and is no other text."""
    want = _exact(text)
    if not want or not f.field:
        return ""
    for have in map(_exact, _all_of(f, 2 * len(text) + 40)):
        if len(have) == 2 * len(want) and any(have == want[:i] + want + want[i:] for i in range(len(want) + 1)):
            return TWICE
        behind = have.partition(want)[2]
        if f.kind == EDIT and behind and any(_exact(h).endswith(behind) for h in held):
            return MIDDLE
    return ""


def landed(f: Focus, text: str, before: str | None, pause: Callable[[float], None]) -> str:
    """Look until the text is there, for LANDS at most."""
    if f.password or before is None:
        return ""
    end = time.monotonic() + LANDS
    while True:
        after = before_caret(f, min(BACK, len(text) + 20))
        got = judge(text, before, after)
        # The same text stood there before and nothing is new yet: a browser tells of what was typed a moment later
        if got == IN or got == "" and after != before or time.monotonic() >= end:
            break
        pause(LOOK)
    if got == NOT_IN and not f.field:  # a terminal asks for a password without showing it
        return ""
    if got in (NOT_IN, OTHER) and "\n" in text:  # Enter sent it, and the field is empty again
        return ""
    return got
