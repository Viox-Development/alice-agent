"""The running watches on disk (~/.alice/watches.json), so that they go on after ALICE was started again (#1968).

A row is written when its watch starts, after every message and every few seconds while there is new output, and it goes
when the watch ends. What a saved `command` watch may do when it is started again is decided in alice/tools/monitor.py,
not by what stands here.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from alice.config import alice_home
from alice.session import _atomic_write, _read_text

_lock = threading.Lock()
MARK = 64  # bytes before the position that are kept, to see whether the log is still the same one


def path() -> Path:
    return alice_home() / "watches.json"


def load(to_change: bool = False) -> list[dict[str, Any]]:
    """to_change: a file that is there but can't be read raises. Taken for an empty one, saving would drop the other rows."""
    try:
        data = json.loads(_read_text(path()))
    except (FileNotFoundError, ValueError):
        return []
    except OSError:
        if to_change:
            raise
        return []
    return [r for r in data if isinstance(r, dict) and isinstance(r.get("id"), int)] if isinstance(data, list) else []


def _change(wid: int, row: dict[str, Any] | None) -> None:
    with _lock:
        rows = [r for r in load(to_change=True) if r["id"] != wid]
        if row is not None:
            rows.append(row)
        elif not path().exists():
            return
        path().parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path(), json.dumps(rows, ensure_ascii=False, indent=1))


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
