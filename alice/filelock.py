"""One process at a time round a file that several ALICE processes write (the core, the app, `alice` in a terminal)."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def file_lock(path: Path, seconds: float = 3.0) -> Iterator[bool]:
    """Best effort: if the lock file can't be opened or taken in this time, the caller goes on without it (False)."""
    f = None
    try:
        f = path.open("a+b")
    except OSError:
        pass  # the caller goes on without the lock
    locked = False
    until = time.monotonic() + seconds
    try:
        while f is not None and not locked:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    if f.seek(0, os.SEEK_END) == 0:
                        f.write(b"0")
                        f.flush()
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError:
                if time.monotonic() > until:
                    break
                time.sleep(0.01)
            except ImportError:  # neither module on this system
                break
        yield locked
    finally:
        if f is not None:
            try:
                if locked and sys.platform == "win32":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except (OSError, ImportError):
                pass  # closing the file below gives it back too
            f.close()  # elsewhere closing it gives the lock back
