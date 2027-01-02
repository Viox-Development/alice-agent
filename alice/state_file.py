"""The files that ALICE keeps for the user in her home folder: scheduled tasks, rules, wake-ups, watches, notes, chat names and
more. They hold entries: a list, the pairs of an object, or lines (Form).

A file that couldn't be read used to count as an empty one, and the next save wrote that over it. Now there are three
different answers:

- It isn't there: no entries.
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
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple, TypeVar

from alice.filelock import file_lock
from alice.i18n import _

log = logging.getLogger(__name__)
T = TypeVar("T")
NOTES = "damaged-files.json"
LISTS = ("tasks.json", "rules.json", "rules-removed.json", "wakes.json", "watches.json", "kneeboard-notes.json")
CHATS = "sessions"  # the folder of the chats (alice/session.py); they are no lists, but are set aside and noted in the same way
_WINDOWS = sys.platform == "win32"
PATIENCE = 1.0  # s: Windows refuses to open or replace a file for the moment in which another process writes or reads it
SETTLE = 2.0  # s: a file that was written less long ago may only look damaged, because it isn't written to its end yet
_threads = threading.RLock()
_held: set[Path] = set()  # the folders whose lock the thread in _threads has
_listeners: list[Callable[[], Any]] = []
_said: set[Path] = set()  # in the log


class Closed(OSError):
    """The file is there and can't be opened now. What is in it isn't known, so nothing may be written over it."""

    def __init__(self, path: Path):
        super().__init__(_("{file} can't be opened or changed right now, so nothing was changed. Close what is using it, or try again in a moment.",
                           file=path.name))


class _Damaged(ValueError):
    def __init__(self, raw: bytes, good: list[Any], lost: set[Any] | None):
        super().__init__("damaged")
        self.raw = raw
        self.good = good  # the entries that can be used, as they stand in the file
        self.lost = lost  # the ids of the others; None: the text is broken, so nobody knows which ones were in it


class _Writing(Exception):
    """Another program is writing the file."""


def _patiently(do: Callable[[], T]) -> T:
    until = time.monotonic() + PATIENCE
    while True:
        try:
            return do()
        except PermissionError:
            if not _WINDOWS or time.monotonic() >= until:
                raise
            time.sleep(0.05)


def read(path: Path) -> bytes:
    return _patiently(path.read_bytes)


@contextmanager
def alone(path: Path) -> Iterator[None]:
    """One lock for a folder. Whoever has it may ask again: a second handle on the lock file would wait for the first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _threads:
        if path.parent in _held:
            yield
            return
        with file_lock(path.parent / "state-files.lock"):
            _held.add(path.parent)
            try:
                yield
            finally:
                _held.discard(path.parent)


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


def _pairs(text: str) -> tuple[list[Any], bool]:
    """The same for a JSON object: its (key, value) pairs."""
    try:
        data = json.loads(text)
        return (list(data.items()), True) if isinstance(data, dict) else ([], False)
    except (ValueError, RecursionError):
        pass
    good: list[Any] = []
    start = re.match(r"[\s\0]*\{", text)
    at, decoder, colon = start.end() if start else 0, json.JSONDecoder(), re.compile(r"\s*:\s*")
    while at:
        while at < len(text) and text[at] in " \n\r\t,":
            at += 1
        try:
            key, at = decoder.raw_decode(text, at)
            between = colon.match(text, at)
            if not isinstance(key, str) or between is None:
                break
            value, at = decoder.raw_decode(text, between.end())
        except (ValueError, RecursionError):
            break
        good.append((key, value))
    return good, False


def _lines(text: str) -> tuple[list[Any], bool]:
    """The same for a file with a JSON value in each line. Here what comes after the damage can be read too."""
    good, whole = [], True
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            good.append(json.loads(line))
        except (ValueError, RecursionError):
            whole = False
    return good, whole


class Form(NamedTuple):
    """How a file holds its entries."""

    entries: Callable[[str], tuple[list[Any], bool]]
    text: Callable[..., str]  # (rows, ensure_ascii=...)


LIST = Form(_entries, lambda rows, **kw: json.dumps(rows, indent=2, **kw))
DICT = Form(_pairs, lambda rows, **kw: json.dumps(dict(rows), indent=1, **kw))  # an entry is (key, value)
FLAT = Form(_pairs, lambda rows, **kw: json.dumps(dict(rows), **kw))  # the same in one line, for large ones
LINES = Form(_lines, lambda rows, **kw: "".join(json.dumps(r, **kw) + "\n" for r in rows))


def _read(path: Path, make: Callable[[Any], T] | None, form: Form = LIST) -> tuple[list[T], list[Any]]:
    """(made, as they stand in the file). Raises _Damaged, and OSError when the file can't be opened."""
    raw = read(path)
    try:
        text, whole = raw.decode("utf-8-sig"), True
    except UnicodeDecodeError:
        text, whole = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace"), False
    entries, listed = form.entries(text)
    made: list[Any] = []
    good: list[Any] = []
    for entry in entries:
        try:
            if not whole and form is not LINES and "\ufffd" in json.dumps(entry, ensure_ascii=False):
                continue  # a word in it is lost; a note is still worth reading then
            made.append(make(entry) if make else entry)
            good.append(entry)
        except Exception:  # noqa: BLE001 - whatever such an entry does to the code that makes something of it
            log.warning("an entry of %s can't be used", path.name)
    if not whole or not listed or len(good) != len(entries):
        bad = [e for e in entries if isinstance(e, dict) and e not in good]
        raise _Damaged(raw, good, {str(e.get("id")) for e in bad} if whole and listed else None)
    return made, good


def put(path: Path, rows: Any, over: bytes | None = None, indent: int = 2) -> None:
    _put(path, rows, over, lambda rows, **kw: json.dumps(rows, indent=indent, **kw))


def _put(path: Path, rows: Any, over: bytes | None, text: Callable[..., str]) -> None:
    try:
        raw = text(rows, ensure_ascii=False).encode()
    except UnicodeEncodeError:  # half of an emoji, written as \\ud83d
        raw = text(rows, ensure_ascii=True).encode()
    put_bytes(path, raw, over)


def _put_whole(path: Path, rows: list[Any], form: Form) -> None:
    try:
        _put(path, rows, None, form.text)
    except OSError as e:  # it can be read and not replaced, or the disk is full
        raise Closed(path) from e


def put_bytes(path: Path, raw: bytes, over: bytes | None = None) -> None:
    """over: what the file holds now. Raises _Writing when it doesn't any more."""
    if path.is_symlink():  # the user keeps the file somewhere else
        path = path.resolve()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.touch(0o600)  # a new file is the user's alone, from its first byte
        tmp.write_bytes(raw)
        _same_rights(path, tmp)
        _instead(path, over, lambda: os.replace(tmp, path))
    finally:
        tmp.unlink(missing_ok=True)


def _same_rights(path: Path, other: Path) -> None:
    """A file that only the user may read stays one."""
    if sys.platform == "win32":
        return  # there only "read-only" is copied, and then the temporary file can't be taken away
    try:
        shutil.copymode(path, other)
    except OSError:
        pass  # a new file, or a disk that knows no rights


def _instead(path: Path, over: bytes | None, do: Callable[[], Any]) -> None:
    def once() -> None:
        # Looked at before every try: while this waited, the program that held the file may have finished writing it.
        if over is not None and (not path.exists() or path.read_bytes() != over):
            raise _Writing
        do()

    _patiently(once)


def when_calm(path: Path, do: Callable[[], T]) -> T:
    """do() alone. A file that somebody is writing at this moment looks damaged too: then again a little later, and Closed
    when that doesn't end. One that rests longer than SETTLE in the middle of it is taken for damaged; where an open file can be
    replaced (not on Windows), what that program writes after this is lost."""
    until = time.monotonic() + 2 * SETTLE + 1
    while True:
        try:
            with alone(path):
                return do()
        except _Writing:
            if time.monotonic() >= until:
                raise Closed(path) from None
        time.sleep(0.05)


def _replace_damaged(path: Path, raw: bytes, rows: list[Any], form: Form, home: Path | None, empty: bool = False) -> None:
    """Write rows in place of the damaged file (empty: take it away)."""
    replace_damaged(path, raw, lambda _copy: _instead(path, raw, path.unlink) if empty else _put(path, rows, raw, form.text), len(rows),
                    home or path.parent)


def replace_damaged(path: Path, raw: bytes, write: Callable[[str], Any], kept: int, home: Path, told: bool = False) -> None:
    """Keep a copy of the damaged file, note it in home for the user, then let write(name of the copy) put something in its
    place, with over=raw. told: the user hears of it elsewhere. Inside when_calm. Raises OSError when that isn't possible:
    then the file stays as it is."""
    if _fresh(path):
        raise _Writing
    with alone(home / NOTES):  # a file in a folder of its own has another lock, but the notes are those of all files
        _replace(path, raw, write, kept, home, told)


def _fresh(path: Path) -> bool:
    return abs(time.time() - path.stat().st_mtime) < SETTLE


def settle(path: Path) -> None:
    """Wait until a file that looks damaged is at rest, for a caller that is about to take a lock others wait for."""
    until = time.monotonic() + SETTLE
    try:
        while _fresh(path) and time.monotonic() < until:
            time.sleep(0.05)
    except OSError:
        pass  # gone, or closed: the caller finds out


def _replace(path: Path, raw: bytes, write: Callable[[str], Any], kept: int, home: Path, told: bool) -> None:
    noted = {n["copy"]: n for n in _notes(home, to_change=True)}
    copy = ""
    for old in path.parent.glob(_copy_name(path, "*")):
        # Copied before, but ALICE ended or the file couldn't be replaced: that copy will do.
        note = noted.get(old.relative_to(home).as_posix(), {})
        if not (note.get("done") or note.get("told")) and old.read_bytes() == raw:
            copy = old.name
    if not copy:
        copy = _copy(path, raw)
        log.warning("%s was damaged; it is kept as %s", path, copy)
    name = path.with_name(copy).relative_to(home).as_posix()
    if name not in noted:
        put(home / NOTES, [*noted.values(), {"file": path.relative_to(home).as_posix(), "copy": name, "at": time.time(), "kept": kept}])
    try:
        write(copy)
    except _Writing:  # it wasn't damaged, only half written
        put(home / NOTES, [n for n in _notes(home, to_change=True) if n["copy"] != name])
        raise
    done = {"done": True, "told": True} if told else {"done": True}
    put(home / NOTES, [{**n, **done} if n["copy"] == name else n for n in _notes(home, to_change=True)])
    for tell in [] if told else list(_listeners):  # in a thread of its own: whoever holds the list may hold what tell needs
        threading.Thread(target=tell, daemon=True, name="alice-damaged-file").start()


def _copy_name(path: Path, stamp: str) -> str:
    # In the folder of the chats every *.json is a chat, so there the ending changes.
    return f"{path.name}.damaged-{stamp}" if path.parent.name == CHATS else f"{path.stem}.damaged-{stamp}{path.suffix}"


def _copy(path: Path, raw: bytes) -> str:
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    while (copy := path.with_name(_copy_name(path, f"{stamp}-{n}" if n > 1 else stamp))).exists():
        n += 1
    f = copy.open("xb")
    try:
        with f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())  # the original goes next, and the power may go too
        _same_rights(path, copy)
    except OSError:
        copy.unlink(missing_ok=True)  # the disk is full: half a copy is none
        raise
    return copy.name


def load(path: Path, make: Callable[[Any], T], known: list[dict[str, Any]] | None = None, form: Form = LIST, home: Path | None = None,
         mark: Callable[[list[Any]], list[Any]] | None = None) -> list[T] | None:
    """What make() makes of each entry; None when the file can't be opened now. known: entries the caller still has from
    before, for a damaged file. When another process finds the damage first, only what is in the file can be kept.
    home: where the note of a damaged file goes, when that isn't the file's folder. mark: changes the entries of a damaged
    file before they go back into it, so that the file says itself that something is missing."""
    try:
        return _read(path, make, form)[0]
    except FileNotFoundError:
        return []
    except OSError:
        return None
    except _Damaged:
        pass  # once more, alone
    try:
        return when_calm(path, lambda: _mended(path, make, known or [], form, home, mark))
    except OSError as e:
        if not isinstance(e, Closed) and path not in _said:
            _said.add(path)
            log.warning("%s is damaged and could not be set aside", path, exc_info=True)
        return None


def _mended(path: Path, make: Callable[[Any], T], known: list[dict[str, Any]], form: Form, home: Path | None,
            mark: Callable[[list[Any]], list[Any]] | None) -> list[T]:
    try:
        return _read(path, make, form)[0]  # another process was faster
    except FileNotFoundError:
        return []
    except _Damaged as e:
        have = {r.get("id") for r in e.good if isinstance(r, dict)}
        # One that is missing from a text that is in order was taken out on purpose.
        rows = e.good + [r for r in known if r.get("id") not in have and (e.lost is None or str(r.get("id")) in e.lost)]
        rows = mark(rows) if mark else rows
        # Without any it goes as if it had never been there: the rules begin with the ones that come with ALICE.
        _replace_damaged(path, e.raw, rows, form, home, empty=not rows)
        return [make(r) for r in rows]


def save(path: Path, rows: list[Any], form: Form = LIST) -> None:
    """Write the list. A file that was damaged since it was read is set aside first. Raises Closed."""
    def write() -> None:
        try:
            _read(path, None, form)
        except FileNotFoundError:
            pass  # the first save
        except _Damaged as e:
            try:
                return _replace_damaged(path, e.raw, rows, form, None)
            except OSError as error:
                raise Closed(path) from error
        except OSError as e:
            raise Closed(path) from e
        _put_whole(path, rows, form)

    when_calm(path, write)


def change(path: Path, make: Callable[[Any], T], to: Callable[[list[T]], list[Any] | None], form: Form = LIST, home: Path | None = None,
           mark: Callable[[list[Any]], list[Any]] | None = None) -> None:
    """Read, change and write in one go, so that two processes don't drop each other's entries. to() may give None:
    leave it. Raises Closed."""
    def write() -> None:
        try:
            rows = _mended(path, make, [], form, home, mark)
        except OSError as e:
            raise Closed(path) from e
        new = to(rows)
        if new is not None:
            _put_whole(path, new, form)

    when_calm(path, write)


def forget(path: Path, without: Callable[[str], str]) -> None:
    """The user deleted something from the file: it goes from the damaged copies too. without() gives a copy's text without it.
    The delete itself is done by now, so a copy that can't be changed stops nothing."""
    for copy in path.parent.glob(_copy_name(path, "*")):
        try:
            with alone(path):
                raw = read(copy)
                new = without(raw.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")
                if new != raw:
                    put_bytes(copy, new)
        except (OSError, ValueError):
            log.warning("what was deleted could not be taken out of %s", copy, exc_info=True)


def _json(value: Any) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, indent=1)
        text.encode("utf-8", "surrogateescape")
        return text
    except UnicodeEncodeError:  # half of an emoji
        return json.dumps(value, indent=1)


def blank(text: str, gone: Callable[[str], bool]) -> str:
    """A piece of damaged JSON without the strings that are gone; the last one may be cut short."""
    def one(m: re.Match[str]) -> str:
        try:
            value = json.loads(m[0] if m[1] else m[0] + '"', strict=False)
        except ValueError:
            return m[0]
        return '""' if gone(value) else m[0]

    return re.sub(r'"(?:[^"\\]|\\.)*("|\\?$)', one, text, flags=re.S)


def change_value(text: str, key: str, to: Callable[[Any], Any], cut: Callable[[str], str] = lambda _text: "{}") -> str:
    """The text of a JSON object, damaged or not, with another value for a key of it: to() gets the value. cut() gets the text
    of one that can't be read, up to the next key, and gives what stands there then."""
    following = re.compile(r'\n "' if '\n "' in text else r'(?<=[}\]])\s*,\s*"(?:[^"\\]|\\.)*"\s*:')  # as ALICE writes it, or in one line
    decoder, at = json.JSONDecoder(strict=False), 0
    for name in {json.dumps(key), json.dumps(key, ensure_ascii=False)}:
        at = 0
        while m := re.compile(re.escape(name) + r"\s*:\s*").search(text, at):
            try:
                value, end = decoder.raw_decode(text, m.end())
                new = _json(to(value))
            except (ValueError, RecursionError):
                there = following.search(text, m.end())
                end = there.start() if there else len(text)
                new = cut(text[m.end():end])
            text = text[:m.end()] + new + text[end:]
            at = m.end() + len(new)
    return text


# ------------------------------------------------------------------------------------------------ telling the user
def listen(tell: Callable[[], Any]) -> Callable[[], None]:
    """tell() is called, in a thread of its own, when this process has set a file aside. Gives what ends it."""
    _listeners.append(tell)
    return lambda: _listeners.remove(tell)


def _notes(home: Path, to_change: bool = False) -> list[dict[str, Any]]:
    try:
        return [r for r in _read(home / NOTES, None)[1] if isinstance(r, dict) and r.get("copy")]
    except _Damaged as e:
        return [r for r in e.good if isinstance(r, dict) and r.get("copy")]
    except FileNotFoundError:
        return []
    except OSError:
        if to_change:
            raise
        return []


def _what(file: str) -> str:
    return {"tasks.json": _("scheduled tasks"), "rules.json": _("rules"), "rules-removed.json": _("deleted rules"),
            "wakes.json": _("wake-ups"), "watches.json": _("watches"), "kneeboard-notes.json": _("kneeboard notes"),
            "session_meta.json": _("chat names and pins"), "app-notes.json": _("notes for apps"), "notes.jsonl": _("notes"),
            "feeds.toml": _("feeds")}.get(file, _("settings"))


def text(note: dict[str, Any], home: Path | None = None) -> str:
    """home: say the whole path of the copy. A notification has no room for it."""
    file, kept, at = Path(str(note.get("file"))).name, int(note.get("kept") or 0), _place(str(note["copy"]), home or Path())
    words = {"what": _what(file), "file": file, "copy": at if home else at.name}
    if file.endswith(".checkpoints"):
        return _("The undo records of a chat were damaged ({file}), so some of its changes may not be undone any more. The damaged file is "
                 "kept beside it: {copy}", **words)
    if file == "selftools.json":
        return _("The file with the limits of the tools ALICE wrote ({file}) was damaged. A tool whose limits are lost asks before each use. "
                 "The damaged file is kept beside it: {copy}", **words)
    if file == "logins-prefs.json":
        return _("The file with what may go to the cloud ({file}) was damaged. No other key or sign-in goes there until you choose again. "
                 "The damaged file is kept beside it: {copy}", **words)
    if is_chat(note):
        return _("The file of a chat ({file}) was damaged. ALICE goes on with the {n} messages that could still be read. The "
                 "damaged file is kept beside it: {copy}", n=kept, **words)
    if kept:
        return _("The file with your {what} ({file}) was damaged. ALICE goes on with what could still be read ({n}); some may be "
                 "missing. The damaged file is kept beside it: {copy}", n=kept, **words)
    return _("The file with your {what} ({file}) was damaged and nothing in it could be read, so ALICE begins a new one. The "
             "damaged file is kept beside it: {copy}", **words)


def problem(path: Path, make: Callable[[Any], Any] | None = None, form: Form = LIST) -> str:
    """What is wrong with the file as it is now, for a look that changes nothing. "": nothing."""
    try:
        if path.suffix != ".toml":
            _read(path, make, form)
        elif b"\0" in (raw := read(path)) and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            raise _Damaged(raw, [], None)  # the user's own text: only zeros are damage (alice/core/feedfile.py), and not in UTF-16
    except FileNotFoundError:
        return ""
    except _Damaged:
        return _("{file} is damaged. ALICE keeps a copy of it when she opens it next.", file=path.name)
    except OSError:
        return str(Closed(path))
    return ""


def _place(name: str, home: Path) -> Path:
    """Where a note's file is: in the home folder or one of these two in it, whatever else the note may say."""
    p = Path(name)
    return home / p.parts[0] / p.name if p.parts[:1] in ((CHATS,), ("sync",)) else home / p.name


def is_chat(note: dict[str, Any]) -> bool:
    p = Path(str(note.get("file")))
    return p.parts[:1] == (CHATS,) and p.suffix == ".json"


def notes(home: Path) -> list[dict[str, Any]]:
    """The damaged files that are still kept."""
    return [n for n in _notes(home) if (is_chat(n) or _over(n, home)) and _place(str(n["copy"]), home).exists()]


def _over(note: dict[str, Any], home: Path) -> bool:
    """Is the file in order again? Until then ALICE doesn't go on with anything, so it would be wrong to say so."""
    if note.get("done"):
        return True
    at = _place(str(note.get("file")), home)
    form = LINES if at.suffix == ".jsonl" else LIST if at.name in LISTS else DICT
    return not problem(at, form=form)


def untold(home: Path) -> list[str]:
    """What the user hasn't heard of yet. Asking counts as telling: of the app and the core only one gets it."""
    new = lambda rows: [n for n in rows if not n.get("told") and not is_chat(n) and _over(n, home)]  # noqa: E731
    if not (home / NOTES).exists() or not new(_notes(home)):
        return []
    try:
        with alone(home / NOTES):
            rows = _notes(home, to_change=True)
            say = new(rows)
            put(home / NOTES, [{**n, "told": True} if n in say else n for n in rows])
        return [text(n) for n in say]
    except OSError:
        return []  # the next look tries again
