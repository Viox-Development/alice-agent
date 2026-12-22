"""How a note in the chat reads (#1120): "" a plain note, "warn" something stopped or was held back, "err" something
failed. The screens colour a note and decide whether to keep it by this level, never by its words, which follow the
interface language.

Note is still a str, so the many emit callbacks that take one string keep working; whoever shows it reads the level
with level_of()."""

from __future__ import annotations

from typing import Any

LEVELS = ("", "warn", "err", "live")  # "live": for ALICE Live's bar, which shows it for a few seconds; plain elsewhere


class Note(str):
    level = ""

    def __new__(cls, text: str, level: str = "") -> Note:
        note = super().__new__(cls, text)
        note.level = level if level in LEVELS else ""
        return note


def level_of(msg: Any, level: str = "") -> str:
    """The level given, else the one a Note carries, else plain."""
    got = level or getattr(msg, "level", "")
    return got if got in LEVELS else ""
