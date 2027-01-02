"""The running watches on disk (~/.alice/watches.json), so that they go on after ALICE was started again (#1968).

A row is written when its watch starts, after every message and every few seconds while there is new output, and it goes
when the watch ends. What a saved `command` watch may do when it is started again is decided in alice/tools/monitor.py,
not by what stands here.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from alice import state_file
from alice.config import alice_home

MARK = 64  # bytes before the position that are kept, to see whether the log is still the same one


def path() -> Path:
    return alice_home() / "watches.json"


def entry(r: Any) -> dict[str, Any]:
    if not isinstance(r, dict) or not isinstance(r.get("id"), int):
        raise ValueError("not a watch")
    return r


def load() -> list[dict[str, Any]]:
    """Raises state_file.Closed when the file can't be opened now. Taken for an empty one, the watches in it would be lost."""
    rows = state_file.load(path(), entry)
    if rows is None:
        raise state_file.Closed(path())
    return rows


def _change(wid: int, row: dict[str, Any] | None) -> None:
    def to(rows: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
        rest = [r for r in rows if r["id"] != wid]
        return [*rest, row] if row is not None else rest if len(rest) != len(rows) else None

    state_file.change(path(), entry, to)


def put(row: dict[str, Any]) -> None:
    _change(row["id"], row)


def drop(wid: int) -> None:
    _change(wid, None)


def me() -> list[float]:
    """This run of ALICE: its pid, and when it began, since a pid is given out again."""
    return [os.getpid(), began(os.getpid())]


def began(pid: int) -> float:
    """When the process with this pid started; 0 when there is none."""
    import psutil

    try:
        return float(psutil.Process(pid).create_time())
    except (psutil.Error, OSError, ValueError):
        return 0.0


def held_elsewhere(row: dict[str, Any]) -> bool:
    """Does another running ALICE with the same home still look after this watch?"""
    owner = row.get("owner")
    if row.get("paused") or not isinstance(owner, list) or len(owner) != 2 or owner[0] == os.getpid():
        return False
    start = began(int(owner[0]))
    return bool(start) and abs(start - float(owner[1])) < 2


def mark(log: Path, pos: int) -> str:
    """The bytes right before the position in the log."""
    try:
        with open(log, "rb") as f:
            f.seek(max(0, pos - MARK))
            return f.read(min(pos, MARK)).hex()
    except OSError:
        return ""
