"""Folders that a test run, an eval or a script makes in the system's temp folder, and that are gone when it is over (#1967).

Each name says whose it is: `<prefix><process id>-<8 random characters>`. A process removes its own folders when it ends.
One that was killed can't, so the next run removes what is left: only such names, only directly in the temp folder, only
older than a day, and never those of a process that still runs. A link is never followed.
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

DAY = 24 * 3600.0
_made: list[tuple[int, Path]] = []  # (the process that made it, the folder)
_handed_over: set[Path] = set()


def make(prefix: str, owner: int | None = None, where: str | None = None) -> Path:
    """A new folder that is removed when this process ends. `owner`: the process that the name gives, if not this one.
    `where`: the temp folder it goes into, if not the one in use."""
    folder = Path(tempfile.mkdtemp(prefix=f"{prefix}{owner or os.getpid()}-", dir=where))
    if not _made:
        atexit.register(clear)
    _made.append((os.getpid(), folder))
    return folder


def script_folder(prefix: str) -> Path:
    """`make`, for a script: what killed runs of it left behind goes as well."""
    sweep(names(prefix))
    return make(prefix)


def clear() -> None:
    """Remove this process's folders. By hand only before os._exit, which skips atexit."""
    # a forked child has the same list, and its end is not the end of the run
    finish([folder for pid, folder in _made if pid == os.getpid()])


def finish(folders: list[Path]) -> None:
    """Remove them as the last thing this process does. Windows deletes no file that a thread of this process still holds
    open: a process of its own waits for the end of this one and removes the rest."""
    rest = [str(f) for f in folders if f not in _handed_over and not remove(f, (0, 0, 0.1, 0.3))]
    if rest:
        _handed_over.update(map(Path, rest))
        subprocess.Popen([sys.executable, __file__, str(os.getpid()), *rest], cwd=os.path.dirname(rest[0]),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), start_new_session=True)


def _after(pid: int, folders: list[Path]) -> None:
    import psutil

    try:
        psutil.Process(pid).wait(60)
    except psutil.Error:
        pass  # it has ended already, or it stays: then what can go goes now, and the rest a day later
    for folder in folders:
        remove(folder)


def names(prefix: str) -> re.Pattern[str]:
    return re.compile(re.escape(prefix) + r"(?P<pid>\d{1,9})-[a-z0-9_]{8}")


def found(name: re.Pattern[str], where: str | None = None) -> list[tuple[Path, re.Match[str]]]:
    """The folders with such a name in the temp folder. No links, and nobody else's."""
    try:
        with os.scandir(where or tempfile.gettempdir()) as entries:
            return [(Path(e.path), m) for e in entries if (m := name.fullmatch(e.name)) and _plain(Path(e.path))]
    except OSError:
        return []


def sweep(name: re.Pattern[str], where: str | None = None) -> None:
    """Remove what runs that are over left behind: older than a day, and its process, if the name gives one, has ended."""
    for folder, m in found(name, where):
        pid = m.groupdict().get("pid")
        if _age(folder) > DAY and not (pid and _runs(int(pid))):
            remove(folder, (0, 0))


def remove(folder: Path, waits: tuple[float, ...] = (0, 0, 0.1, 0.3, 0.6, 1)) -> bool:
    """Whether the folder is gone. More than one try: a thread or a process that is just ending may still hold a file open
    on Windows, and a read-only file or folder goes only once `allow` has changed that."""
    top = str(folder)

    def allow(_call: Any, path: str, _error: Any) -> None:
        for p in (str(path), os.path.dirname(str(path))):
            if (p == top or p.startswith(top + os.sep)) and not _link(p):
                try:
                    os.chmod(p, 0o700)
                except OSError:
                    pass

    how: dict[str, Any] = {"onexc": allow} if sys.version_info >= (3, 12) else {"onerror": allow}
    for wait in waits:
        time.sleep(wait)
        if _plain(folder):
            shutil.rmtree(folder, **how)
        if not os.path.lexists(folder):
            return True
    return False


def _link(path: str | Path) -> bool:
    """A link, or a junction of Windows. What can't be looked at counts as one."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0))


def _plain(folder: Path) -> bool:
    """A real folder, and this user's: /tmp is everybody's."""
    try:
        st = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not _link(folder) and (sys.platform == "win32" or st.st_uid == os.getuid())


def _age(folder: Path) -> float:
    try:
        return time.time() - os.lstat(folder).st_mtime
    except OSError:
        return 0.0


def _runs(pid: int) -> bool:
    try:
        import psutil
    except ImportError:
        return True
    return psutil.pid_exists(pid)


if __name__ == "__main__":
    _after(int(sys.argv[1]), [Path(f) for f in sys.argv[2:]])
