"""Reads the TOML files in which the user writes what ALICE must do or may not do: hooks.toml (alice/hooks.py) and the
permission rules (alice/permission_file.py).

One typo in such a file used to turn off everything in it without a word. Now a file that can't be read leaves what it
held before in place, and each thing that can't be used is a Problem: which file, which line, what. The chat, Settings
and `alice doctor` show them. A text never holds the value it is about: an address in there can be a key."""

from __future__ import annotations

import difflib
import logging
import re
import threading
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Generic, NamedTuple, TypeVar

from alice.i18n import _, english

log = logging.getLogger(__name__)
T = TypeVar("T")
MAX_BYTES = 300_000
GONE = 10.0  # s: an editor may delete or empty the file for a moment before it writes the new one


class Problem(NamedTuple):
    file: str
    line: int  # 0: not known
    what: Callable[[], str]  # translated when it is shown

    def text(self) -> str:
        what = " ".join(self.what().split())[:300]  # a name from a cloned project's file must not pass for a message of its own
        return _("{file}, line {line}: {what}", file=self.file, line=self.line, what=what) if self.line else f"{self.file}: {what}"


class Unreadable(Exception):
    """The file is not valid TOML."""

    def __init__(self, problem: Problem, text: str):
        super().__init__(english(problem.text))
        self.problem, self.text = problem, text


class NotSaved(ValueError):
    """The file holds something that ALICE can't use. Saving writes the whole file anew, so that would be gone."""

    def __init__(self, problem: Callable[[], str]):
        say = lambda: _("Nothing was changed. {problem}", problem=problem())  # noqa: E731
        super().__init__(say())
        self.english = english(say)


def load(path: Path, shown: str = "") -> tuple[dict[str, Any], str]:
    """The data of a TOML file and its text. Raises Unreadable, and OSError when it can't be opened."""
    shown = shown or path.name
    raw = path.read_bytes()[:MAX_BYTES + 1]
    wide = raw[:2] in (b"\xff\xfe", b"\xfe\xff")  # "Unicode" in Notepad, and what `>` writes in PowerShell 5
    text = raw.decode("utf-16" if wide else "utf-8-sig", "replace")
    text = re.sub("\r\n?", "\n", text)
    seen = text.replace("\0", "")  # for whoever looks for what can still be made out
    if len(raw) > MAX_BYTES:  # a cloned project's file must not keep ALICE busy
        raise Unreadable(Problem(shown, 0, lambda: _("the file is larger than {n} KB", n=MAX_BYTES // 1000)), seen[:MAX_BYTES // 10])
    try:
        raw.decode("utf-8")
        return tomllib.loads(text), text
    except UnicodeDecodeError as e:
        raise Unreadable(Problem(shown, 0, lambda: _("the file isn't saved as UTF-8")), seen) from e
    except (ValueError, RecursionError) as e:  # TOMLDecodeError, and what int() says to a number with 5000 digits
        raise Unreadable(toml_problem(shown, text, str(e)), seen) from e


@dataclass(frozen=True)
class Read(Generic[T]):
    value: T
    problems: tuple[Problem, ...] = ()
    broken: bool = False  # the file can't be read: value is what it held when it last could be
    stamp: tuple[int, int] = (0, 0)
    text: str = ""  # of a file that isn't valid TOML


class Reader(Generic[T]):
    """One kind of file. parse makes a value of its data, its text and its path, and adds to the problems. A value counts
    as something to keep when it is true."""

    def __init__(self, empty: T, parse: Callable[[dict[str, Any], str, Path, list[Problem]], T], shown: str = ""):
        self.empty, self.parse, self.shown = empty, parse, shown
        self._lock = threading.Lock()
        self.clear()

    def clear(self) -> None:
        self._files: dict[str, Read[T]] = {}  # by path: what was read last
        self._closed: dict[str, tuple[float, Read[T]]] = {}  # can't be opened, and until when it isn't tried again
        self._had: dict[str, tuple[float, T]] = {}  # the last value that could be read, and until when it still counts

    def read(self, path: Path) -> Read[T]:
        name = str(path)
        with self._lock:
            now = monotonic()
            until, closed = self._closed.get(name, (0.0, None))
            if closed is not None and now < until:
                return closed
            for attempt in (0, 1):  # an editor may be in the middle of writing it
                stamp = (0, 0)
                try:
                    st = path.stat()
                    stamp = (st.st_mtime_ns, st.st_size)
                    if name in self._files and self._files[name].stamp == stamp:
                        return self._files[name]
                    data, text = load(path, self.shown)
                    if attempt or text.strip() or self._had.get(name, (0.0,))[0] != float("inf"):
                        break
                except (FileNotFoundError, NotADirectoryError):
                    if attempt or name not in self._files:
                        self._files.pop(name, None)
                        self._gone(name, now)
                        return Read(self.empty)
                except OSError as e:
                    if attempt:
                        reason = e.strerror or type(e).__name__
                        problem = Problem(self.shown or path.name, 0, lambda reason=reason: _(
                            "the file can't be opened ({error})", error=reason))
                        self._closed[name] = now + 2, Read(self._kept(name, now), (problem,), True, stamp)
                        return self._closed[name][1]
                except Unreadable as e:
                    if attempt:
                        self._files[name] = Read(self._kept(name, now), (e.problem,), True, stamp, e.text)
                        return self._files[name]
                sleep(0.05)
            problems: list[Problem] = []
            try:
                value = self.parse(data, text, path, problems)
            except Exception:  # noqa: BLE001 - valid TOML of a kind nobody thought of: as strict as one that isn't
                log.warning("%s could not be understood", path, exc_info=True)
                strange = Problem(self.shown or path.name, 0, lambda: _("the file can't be understood"))
                self._files[name] = Read(self._kept(name, now), (strange,), True, stamp, text)
                return self._files[name]
            if value:
                self._had[name] = float("inf"), value
            else:
                self._gone(name, now)
            self._files[name] = Read(value, tuple(problems), False, stamp)
            return self._files[name]

    def write(self, path: Path, value: T, put: Callable[[], Any], stamp: tuple[int, int] | None = None) -> bool:
        """put() writes the file with this value: what ALICE herself took out of it must not come back. stamp: of the file
        that the value was made from. When it is another one by now, nothing is written and the answer is False."""
        with self._lock:
            if stamp is not None:
                try:
                    st = path.stat()
                    now = st.st_mtime_ns, st.st_size
                except FileNotFoundError:
                    now = 0, 0
                if now != stamp:
                    return False
            put()
            self._files.pop(str(path), None)
            self._had[str(path)] = float("inf") if value else 0.0, value
        return True

    def _gone(self, name: str, now: float) -> None:
        until, value = self._had.get(name, (0.0, self.empty))
        if until == float("inf"):
            self._had[name] = now + GONE, value

    def _kept(self, name: str, now: float) -> T:
        until, value = self._had.get(name, (0.0, self.empty))
        if now >= until:
            return self.empty
        self._had[name] = float("inf"), value
        return value


def parses(text: str) -> dict[str, Any] | None:
    try:
        return None if "\ufffd" in text else tomllib.loads(text)  # \ufffd: it isn't UTF-8
    except (ValueError, RecursionError):
        return None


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
