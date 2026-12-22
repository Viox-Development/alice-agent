"""What was on the screen when the user began to speak (#1602).

"Şuna tıkla" is about the screen of that moment. A list may scroll, an advert change or a notification open before the last
word, and a live model that looks at its newest picture then picks what took the place of the thing meant.

The model is shown a still picture of that moment (alice/voice/one_model.py `_look`). `Moment` keeps the names of what was
there, on this computer only and only until the request's first step. A step for something that was not there yet is not
done: the model is told to look at that picture again, or to ask. The click itself always goes by name on the screen as it
is now (alice/reflex/target.py), so a thing that moved is found where it is.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Callable

from alice.reflex.target import on_screen_request, same_word, tokens

_QUOTED = re.compile(r"[\"“”«»]([^\"“”«»]{2,}?)[\"“”«»]")
WAIT = 0.3  # s for a reading that is still running; it began with the user's first word

NOT_THERE = ("NOT DONE: \"{name}\" was not on the screen when the user began to speak; it came up while they were talking. "
             "Look at the still picture from that moment and take the thing they meant there. If it is gone, ask them.")


def named(goal: str) -> str:
    """The thing between quotes in a step's goal."""
    m = _QUOTED.search(goal or "")
    return m.group(1).strip() if m else ""


def shows(labels: list[list[str]], name: str) -> bool:
    """Is one of these labels this name, or does it hold it?"""
    want = tokens(name)
    return bool(want) and any(all(any(same_word(w, t) for t in label) for w in want) for label in labels)


class Moment:
    def __init__(self, capture: Callable[[], Any] | None, log: Callable[[str], None] = lambda s: None):
        self._capture, self.log = capture, log
        self._read: dict[str, Any] | None = None

    @property
    def kept(self) -> bool:
        return self._read is not None

    def begin(self) -> None:
        """The user begins to speak. The screen is read on a thread of its own; nothing leaves the computer."""
        if self._capture is None:
            return
        read: dict[str, Any] = {"done": threading.Event(), "labels": []}
        self._read = read

        def run() -> None:
            read["labels"] = self._labels()
            read["done"].set()

        threading.Thread(target=run, daemon=True, name="alice-live-moment").start()

    def drop(self) -> None:
        self._read = None

    def _labels(self) -> list[list[str]]:
        try:
            return [t for i in self._capture().items if (t := tokens(i.full or i.label))] if self._capture else []
        except Exception as e:  # noqa: BLE001 - a window that can't be read: nothing to compare with
            self.log(f"live moment: the screen could not be read ({type(e).__name__}: {e})")
            return []

    def not_meant(self, goal: str, words: str) -> str:
        """Why this first step of a request is not for the thing the user meant ("" = go on). Only sure when they pointed
        ("şu", "ikinci video") instead of naming it, and the thing can be read on the screen now but could not then."""
        read, name = self._read, named(goal)
        if read is None or not name or not on_screen_request(words):
            return ""
        said, called = tokens(words), tokens(name)
        if any(len(t) > 2 and any(same_word(s, t) for s in said) for t in called) or all(any(same_word(s, t) for s in said) for t in called):
            return ""  # they said its name; of a short one ("Aç", "OK") all of it
        if not read["done"].wait(WAIT) or not read["labels"] or shows(read["labels"], name):
            return ""
        if not shows(self._labels(), name):
            return ""  # read from the picture alone, on a window that tells no names
        self.log("live moment: the step is for something that was not there when the user began to speak")
        return NOT_THERE.format(name=name)
