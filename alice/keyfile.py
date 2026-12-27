"""A small JSON file of sign-ins that several ALICE processes read and change (the app, the core, `alice` in a terminal).

Losing it signs the user out everywhere, so a file that can't be read is never taken for an empty one: on Windows
another process or a virus scanner that has it open is enough for a failed read, and saving after that used to write
back a file with one entry in it. Reading, changing and writing are one step, also between processes: a token that was
just renewed must not be replaced by the older one another process still had.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alice.filelock import file_lock

PATIENCE = 1.0  # seconds a file that is in use, or half written, is tried again
LOCK_WAIT = 5.0  # seconds to wait for another process that is changing it


def hide(path: Path) -> None:
    """Keep commands in the sandbox from reading a file or folder with a key in it. alice.sandbox lists them too
    (SECRET_NAMES), but only looks when a command starts: one that already runs would find a file written later."""
    try:
        from alice.sandbox import hide_from_sandbox

        hide_from_sandbox(path)
    except Exception:  # noqa: BLE001 - without the label the key still works
        pass


def write_private(path: Path, text: str) -> None:
    """Write a file that holds a key, in place: the user's alone, and hidden from the sandbox before the key is in it.
    It is not emptied first, so that who reads it meanwhile (the window follows app.json) doesn't find it empty."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        if hasattr(os, "fchmod"):
            try:
                os.fchmod(f.fileno(), 0o600)  # an older file may be readable by others
            except OSError:
                pass  # best effort; some file systems don't support these permissions
        hide(path)
        f.write(text)
        f.truncate()


class KeyFile:
    def __init__(self, path: Callable[[], Path]):
        self._path = path  # asked each time: ALICE_HOME can change (tests, another profile)
        self._lock = threading.RLock()
        self._depth = 0  # changing() inside changing(): the file lock is taken once
        self._good: tuple[Path, str] | None = None  # what the last good read or write held

    @contextmanager
    def changing(self) -> Iterator[None]:
        """Everything between a read and the write that follows from it."""
        with self._lock:
            if self._depth:
                yield
                return
            p = self._path()
            p.parent.mkdir(parents=True, exist_ok=True)
            with file_lock(p.with_name(p.name + ".lock"), LOCK_WAIT):
                self._depth = 1
                try:
                    yield
                finally:
                    self._depth = 0

    def read(self) -> dict[str, Any]:
        """The file's object; {} when there is no file. Inside changing() a file that stays unreadable raises OSError,
        since what is written next is built on this. Elsewhere the last good content is the better answer."""
        with self._lock:
            p = self._path()
            until = time.monotonic() + PATIENCE
            while True:
                try:
                    text = p.read_text(encoding="utf-8-sig")
                    data = json.loads(text)
                    break
                except FileNotFoundError:
                    self._good = None
                    return {}
                except (OSError, ValueError) as e:
                    if time.monotonic() < until:
                        time.sleep(0.05)
                        continue
                    if self._depth:
                        if isinstance(e, OSError):
                            raise
                        self._put_aside(p)
                    return self._last_good(p)
            if isinstance(data, dict):
                self._good = (p, text)
                return data
            if self._depth:
                self._put_aside(p)
            return self._last_good(p)

    def write(self, data: dict[str, Any]) -> None:
        """Replace the file in one step, readable only by the user."""
        text = json.dumps(data, ensure_ascii=False, indent=1)
        with self._lock:
            p = self._path()
            p.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=str(p.parent), prefix=f".{p.stem}-", suffix=".tmp")  # made with mode 600
            tmp = Path(name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    hide(tmp)
                    f.write(text)
                self._replace(tmp, p, text)
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass  # in use; a stray temporary file does no harm
            self._good = (p, text)

    @staticmethod
    def _replace(tmp: Path, p: Path, text: str) -> None:
        until = time.monotonic() + PATIENCE
        while True:
            try:
                os.replace(tmp, p)
                return
            except PermissionError:  # Windows: a file that another process has open can't be replaced
                if time.monotonic() >= until:
                    break
                time.sleep(0.05)
        # Better a write that could be interrupted than a renewed token that is lost for certain.
        write_private(p, text)

    @staticmethod
    def _put_aside(p: Path) -> None:
        """Keep a file that isn't JSON: it is about to be written anew, and its keys may be all the user has."""
        os.replace(p, p.with_name(f"{p.stem}.broken-{int(time.time())}{p.suffix}"))

    def _last_good(self, p: Path) -> dict[str, Any]:
        return json.loads(self._good[1]) if self._good and self._good[0] == p else {}
