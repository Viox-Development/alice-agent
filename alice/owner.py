"""One ALICE of several that run with the same home looks after a thing (the wakes, #1970): it holds a lock on a file, which the
system lets go of when it ends, also after a crash."""

from __future__ import annotations

import os
from pathlib import Path


class Owner:
    def __init__(self, path: Path):
        self.path = path
        self._fd: int | None = None

    def take(self) -> bool:
        """True: this process has it, now or already."""
        if self._fd is not None:
            return True
        fd = -1
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            _lock(fd)
        except OSError:
            if fd >= 0:
                os.close(fd)
            return False
        self._fd = fd
        return True

    def leave(self) -> None:
        if self._fd is not None:
            os.close(self._fd)  # the lock goes with it
            self._fd = None


if os.name == "nt":
    import msvcrt

    def _lock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
