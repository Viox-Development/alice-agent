"""What is wrong in a hooks file, in words: which file, which line, what.

One typo in hooks.toml used to turn off every hook in it without a word, also the ones that check what ALICE does. Now
alice/hooks.py collects a Problem for each thing it can't use, and the chat, Settings, `alice doctor` and the hooks tool
show them. A text never holds the value it is about: an address in there can be a key."""

from __future__ import annotations

import difflib
import re
import tomllib
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, NamedTuple

from alice.i18n import _, english

class Problem(NamedTuple):
    file: str
    line: int  # 0: not known
    what: Callable[[], str]  # translated when it is shown

    def text(self) -> str:
        if self.line:
            return _("{file}, line {line}: {what}", file=self.file, line=self.line, what=self.what())
        return f"{self.file}: {self.what()}"


class Unreadable(Exception):
    """The file is not valid TOML."""

    def __init__(self, problem: Problem):
        super().__init__(english(problem.text))
        self.problem = problem


def load(path: Path) -> tuple[dict[str, Any], str]:
    """The data of a TOML file and its text. Raises Unreadable, and OSError when it can't be opened."""
    try:
        text = path.read_text(encoding="utf-8-sig")
        return tomllib.loads(text), text
    except UnicodeDecodeError as e:
        raise Unreadable(Problem(path.name, 0, lambda: _("the file isn't saved as UTF-8"))) from e
    except (ValueError, RecursionError) as e:  # TOMLDecodeError, and what int() says to a number with 5000 digits
        raise Unreadable(toml_problem(path.name, text, str(e))) from e


def parses(text: str) -> dict[str, Any] | None:
    try:
        return None if "\ufffd" in text else tomllib.loads(text)  # \ufffd: it isn't UTF-8
    except (ValueError, RecursionError):
        return None


def not_opened(path: Path, e: OSError) -> Problem:
    reason = e.strerror or type(e).__name__
    return Problem(path.name, 0, lambda: _("the file can't be opened ({error})", error=reason))


def toml_problem(file: str, text: str, error: str) -> Problem:
    at = re.search(r"\s*\(at (?:line (\d+), column \d+|end of document)\)$", error)
    line = int(at[1]) if at and at[1] else len(text.splitlines()) if at else 0
    error = error[:at.start()] if at else error
    if "Unescaped '\\'" in error or "Invalid hex value" in error:  # ".\lint.cmd", "C:\Users"
        return Problem(file, line, lambda: _("{error}. In double quotes each \\ is written twice; in single quotes once",
                                               error=error))
    return Problem(file, line, lambda: error)


def line_of(text: str, name: str, index: int, total: int) -> int:
    """The line of the index-th [[hooks.name]] in the text, or 0 when the text doesn't show it that way."""
    header = re.compile(rf"""^[ \t]*\[\[?[ \t]*(?:["']?hooks["']?[ \t]*\.[ \t]*)?["']?{re.escape(name)}["']?[ \t]*\]""", re.M)
    found = [m.start() for m in header.finditer(text)]
    return text.count("\n", 0, found[index]) + 1 if len(found) == total else 0


def first_line(text: str, name: str, in_hooks: bool) -> int:
    """The first line that begins with this name as a table or a key; in_hooks: also hooks.name."""
    before = r"""["']?hooks["']?[ \t]*\.[ \t]*""" if in_hooks else ""
    m = re.search(rf"""^[ \t]*\[?\[?[ \t]*{before}["']?{re.escape(name)}["']?[ \t]*[\].=]""", text, re.M)
    return text.count("\n", 0, m.start()) + 1 if m else first_line(text, name, False) if in_hooks else 0


def like(name: str, names: Iterable[str]) -> str:
    """The name that was probably meant, or ""."""
    lower = {n.lower(): n for n in names}
    return next((lower[n] for n in difflib.get_close_matches(name.lower(), lower, 1, 0.75)), "")
