"""Notes: "Alice, take a note…" and later "what notes did I take last week?".

~/.alice/notes.jsonl, one note per line: {"ts": epoch, "text": "..."}.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from alice import state_file
from alice.config import alice_home


@dataclass
class Note:
    ts: float
    text: str

    def line(self) -> str:
        return f"{datetime.fromtimestamp(self.ts):%d.%m.%Y %H:%M}  {self.text}"


def path() -> Path:
    return alice_home() / "notes.jsonl"


def add(text: str, ts: float | None = None) -> Note:
    n = Note(time.time() if ts is None else ts, text.strip())
    with state_file.alone(path()):
        path().touch(0o600)  # a new file is the user's alone
        _append(n)
    return n


def _append(n: Note) -> None:
    with open(path(), "a+b") as f:
        # After a line that was cut short (crash, power cut) this one would be lost with it.
        f.seek(max(0, f.seek(0, 2) - 1))
        cut = f.read(1) not in (b"", b"\n")
        f.write((b"\n" if cut else b"") + json.dumps(_row(n), ensure_ascii=False).encode() + b"\n")


def _row(n: Note) -> dict[str, Any]:
    return {"ts": n.ts, "text": n.text}


def entry(d: Any) -> Note:
    return Note(float(d["ts"]), str(d["text"]))


def all_notes() -> list[Note]:
    """A line that can't be read costs no other note, and the file is set aside before it goes (alice/state_file.py). Raises
    state_file.Closed when the file can't be opened now."""
    notes = state_file.load(path(), entry, form=state_file.LINES)
    if notes is None:
        raise state_file.Closed(path())
    return notes


def _change(to: Callable[[list[Note]], list[Note] | None]) -> None:
    def rows(notes: list[Note]) -> list[Any] | None:
        new = to(notes)
        return None if new is None else [_row(n) for n in new]

    state_file.change(path(), entry, rows, form=state_file.LINES)


def _fold(s: str) -> str:
    s = s.lower().replace("ı", "i")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def search(query: str = "", since: float | None = None, until: float | None = None) -> list[Note]:
    words = _fold(query).split()
    return [n for n in all_notes()
            if (since is None or n.ts >= since) and (until is None or n.ts <= until)
            and all(w in _fold(n.text) for w in words)]


def remove_last() -> Note | None:
    return _remove(lambda notes: notes[-1] if notes else None)


def remove(ts: float) -> Note | None:
    """Delete a single note by timestamp (Delete in the app)."""
    return _remove(lambda notes: next((n for n in notes if abs(n.ts - ts) < 1e-6), None))


def _remove(which: Callable[[list[Note]], Note | None]) -> Note | None:
    gone: list[Note] = []

    def to(notes: list[Note]) -> list[Note] | None:
        hit = which(notes)
        if hit is None:
            return None
        gone.append(hit)
        return [n for n in notes if n is not hit]

    _change(to)
    if gone:
        state_file.forget(path(), lambda text: "\n".join(line for line in text.split("\n") if not _of(gone[0].ts, line)))
    return gone[0] if gone else None


def _of(ts: float, line: str) -> bool:
    """Is this line, whole or damaged, the note of that time?"""
    m = re.search(r'"ts"\s*:\s*"?(-?[\d.]+(?:[eE][+-]?\d+)?)', line)
    try:
        return m is not None and abs(float(m[1]) - ts) < 1e-6
    except ValueError:
        return False


def restore(ts: float, text: str) -> Note:
    """Put a deleted note back with its own time, among the others in time order (Undo in the app, #1151), so the
    last note stays the newest one."""
    n = Note(float(ts), text.strip())

    def to(rows: list[Note]) -> list[Note]:
        notes = [x for x in rows if abs(x.ts - n.ts) >= 1e-6]
        i = next((i for i, x in enumerate(notes) if x.ts > n.ts), len(notes))
        return [*notes[:i], n, *notes[i:]]

    _change(to)
    return n
