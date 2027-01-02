"""The lists that ALICE keeps for the user in her home folder: scheduled tasks, rules, wake-ups, watches, kneeboard notes.

A file that couldn't be read used to count as an empty one, and the next save wrote that over it. Now there are three
different answers:

- It isn't there: an empty list.
- It can't be opened now (another program holds it, no access): load() gives None, nothing is moved, and save() refuses
  until it could be read again.
- It is damaged (cut short, zeros, not a list, an entry nobody can use): it is copied to `<name>.damaged-<time>.json`
  beside it first. Then the entries that could be read go back into the file, with those the caller still knows. The
  copies are listed in damaged-files.json: the user is told once (untold), and `alice doctor` shows them (notes).

The app and the core are two processes and may find the damage at the same time. One lock for the folder covers looking
again, copying and writing, and every save, so the second one finds a file that is in order.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

from alice.filelock import file_lock
from alice.i18n import _

log = logging.getLogger(__name__)
T = TypeVar("T")
NOTES = "damaged-files.json"
FILES = ("tasks.json", "rules.json", "rules-removed.json", "wakes.json", "watches.json", "kneeboard-notes.json")
PATIENCE = 1.0  # s: Windows refuses to open or replace a file for the moment in which another process writes or reads it
_threads = threading.RLock()


class Closed(OSError):
    """The file is there and can't be opened now. What is in it isn't known, so nothing may be written over it."""

    def __init__(self, path: Path):
        super().__init__(_("{file} can't be opened right now, so nothing was changed. Close what is using it, or try again in a moment.",
                           file=path.name))


class _Damaged(ValueError):
    def __init__(self, good: list[Any], lost: set[Any] | None):
        super().__init__("damaged")
        self.good = good  # the entries that can be used, as they stand in the file
        self.lost = lost  # the ids of the others; None: the text is broken, so nobody knows which ones were in it


def _patiently(do: Callable[[], T]) -> T:
    until = time.monotonic() + PATIENCE
    while True:
        try:
            return do()
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() >= until:
                raise
            time.sleep(0.05)


@contextmanager
def _alone(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _threads, file_lock(path.parent / "state-files.lock"):
        yield


def _entries(text: str) -> tuple[list[Any], bool]:
    """The entries of a JSON list, and whether the text is one as a whole. Of a damaged one those before the damage."""
    try:
        data = json.loads(text)
        return (data, True) if isinstance(data, list) else ([], False)
    except (ValueError, RecursionError):
        pass  # one by one, then
    good: list[Any] = []
    start = re.match(r"[\s\0]*\[", text)  # anything else before it: that bracket may belong to an entry
    at, decoder = start.end() if start else 0, json.JSONDecoder()
    while at:
        while at < len(text) and text[at] in " \n\r\t,":
            at += 1
        try:
            entry, at = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            break
        good.append(entry)
    return good, False


def _read(path: Path, make: Callable[[Any], T] | None) -> tuple[list[T], list[Any]]:
    """(made, as they stand in the file). Raises _Damaged, and OSError when the file can't be opened."""
    raw = _patiently(path.read_bytes)
    try:
        text, whole = raw.decode("utf-8-sig"), True
    except UnicodeDecodeError:
        text, whole = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace"), False
    entries, listed = _entries(text)
    made: list[Any] = []
    good: list[Any] = []
    for entry in entries:
        try:
            if not whole and "\ufffd" in json.dumps(entry, ensure_ascii=False):
                continue  # a word in it is lost
            made.append(make(entry) if make else entry)
            good.append(entry)
        except Exception:  # noqa: BLE001 - whatever such an entry does to the code that makes something of it
            log.warning("an entry of %s can't be used", path.name)
    if not whole or not listed or len(good) != len(entries):
        bad = [e for e in entries if isinstance(e, dict) and e not in good]
        raise _Damaged(good, {str(e.get("id")) for e in bad} if whole and listed else None)
    return made, good


def _put(path: Path, rows: list[Any]) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        _patiently(lambda: os.replace(tmp, path))
    finally:
        tmp.unlink(missing_ok=True)


def _set_aside(path: Path, kept: int) -> None:
    """Copy the file, and note it for the user. Raises OSError when that isn't possible: then it must stay as it is."""
    raw, stamp, n = _patiently(path.read_bytes), time.strftime("%Y%m%d-%H%M%S"), 1
    for old in path.parent.glob(f"{path.stem}.damaged-*{path.suffix}"):
        if time.time() - old.stat().st_mtime < 3600 and old.read_bytes() == raw:
            return  # copied a moment ago, and then the file itself couldn't be written
    while (copy := path.with_name(f"{path.stem}.damaged-{stamp}{f'-{n}' if n > 1 else ''}{path.suffix}")).exists():
        n += 1
    f = copy.open("xb")
    try:
        with f:
            f.write(raw)
    except OSError:
        copy.unlink(missing_ok=True)  # the disk is full: half a copy is none
        raise
    log.warning("%s was damaged; it is kept as %s", path, copy.name)
    try:
        _put(path.with_name(NOTES), [*_notes(path.parent), {"file": path.name, "copy": copy.name, "at": time.time(), "kept": kept}])
    except OSError:
        log.warning("could not note that %s was damaged", path, exc_info=True)


def load(path: Path, make: Callable[[Any], T], known: list[dict[str, Any]] | None = None) -> list[T] | None:
    """What make() makes of each entry; None when the file can't be opened now. known: entries the caller still has from
    before, for a damaged file."""
    try:
        return _read(path, make)[0]
    except FileNotFoundError:
        return []
    except OSError:
        return None
    except _Damaged:
        pass  # once more, alone
    try:
        with _alone(path):
            return _mended(path, make, known or [])
    except FileNotFoundError:
        return []
    except OSError:
        log.warning("%s is damaged and could not be set aside", path, exc_info=True)
        return None


def _mended(path: Path, make: Callable[[Any], T], known: list[dict[str, Any]]) -> list[T]:
    try:
        return _read(path, make)[0]  # another process was faster
    except _Damaged as e:
        have = {r.get("id") for r in e.good if isinstance(r, dict)}
        # One that is missing from a text that is in order was taken out on purpose.
        rows = e.good + [r for r in known if r.get("id") not in have and (e.lost is None or str(r.get("id")) in e.lost)]
        _set_aside(path, len(rows))
        if rows:
            _put(path, rows)
        else:  # as if it had never been there: the rules begin with the ones that come with ALICE
            _patiently(path.unlink)
        return [make(r) for r in rows]


def save(path: Path, rows: list[Any]) -> None:
    """Write the list. A file that was damaged since it was read is set aside first. Raises Closed."""
    with _alone(path):
        try:
            _read(path, None)
        except FileNotFoundError:
            pass  # the first save
        except _Damaged:
            _set_aside(path, len(rows))
        except OSError as e:
            raise Closed(path) from e
        _put(path, rows)


def change(path: Path, make: Callable[[Any], T], to: Callable[[list[T]], list[T] | None]) -> None:
    """Read, change and write in one go, so that two processes don't drop each other's entries. to() may give None:
    leave it. Raises Closed."""
    with _alone(path):
        try:
            rows = _mended(path, make, [])
        except FileNotFoundError:
            rows = []
        except OSError as e:
            raise Closed(path) from e
        new = to(rows)
        if new is not None:
            _put(path, new)


# ------------------------------------------------------------------------------------------------ telling the user
def _notes(home: Path) -> list[dict[str, Any]]:
    try:
        return [r for r in _read(home / NOTES, None)[1] if isinstance(r, dict) and r.get("copy")]
    except _Damaged as e:
        return [r for r in e.good if isinstance(r, dict) and r.get("copy")]
    except OSError:
        return []


def _what(file: str) -> str:
    return {"tasks.json": _("scheduled tasks"), "rules.json": _("rules"), "rules-removed.json": _("deleted rules"),
            "wakes.json": _("wake-ups"), "watches.json": _("watches"), "kneeboard-notes.json": _("kneeboard notes")}.get(file, _("settings"))


def text(note: dict[str, Any], home: Path) -> str:
    file, kept = str(note.get("file")), int(note.get("kept") or 0)
    words = {"what": _what(file), "file": file, "copy": home / Path(str(note["copy"])).name}
    if kept:
        return _("The file with your {what} ({file}) was damaged. ALICE goes on with the entries that could still be read ({n}); "
                 "some may be missing. The damaged file is kept as {copy}.", n=kept, **words)
    return _("The file with your {what} ({file}) was damaged and nothing in it could be read, so ALICE begins a new one. The "
             "damaged file is kept as {copy}.", **words)


def problem(path: Path) -> str:
    """What is wrong with the file as it is now, for a look that changes nothing. "": nothing."""
    try:
        _read(path, None)
    except FileNotFoundError:
        return ""
    except _Damaged:
        return _("{file} is damaged. ALICE keeps a copy of it when she opens it next.", file=path.name)
    except OSError:
        return str(Closed(path))
    return ""


def notes(home: Path) -> list[dict[str, Any]]:
    """The damaged files that are still kept."""
    return [n for n in _notes(home) if (home / Path(str(n["copy"])).name).exists()]


def untold(home: Path) -> list[str]:
    """What the user hasn't heard of yet. Asking counts as telling: of the app and the core only one gets it."""
    if not (home / NOTES).exists() or all(n.get("told") for n in _notes(home)):
        return []
    try:
        with _alone(home / NOTES):
            rows = _notes(home)
            new = [n for n in rows if not n.get("told")]
            _put(home / NOTES, [{**n, "told": True} for n in rows])
        return [text(n, home) for n in new]
    except OSError:
        return []  # the next look tries again
