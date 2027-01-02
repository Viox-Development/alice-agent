"""What the hooks did and the ones nobody waits for.

History: the last run of each hook (when, how long, exit code, the last error, failures in a row) in
~/.alice/hooks-history.json, for the Settings page and the hooks tool. A hook is found by what it is (event, matcher,
command); only a hash of that is written, since a command can hold something private.

Later: hooks that only tell somebody something run in the background. Runs of one hook keep their order and never
overlap, so a slow one can't fill the computer with processes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
FAILS_TO_TELL = 3
TELL_AGAIN = 24 * 3600.0  # s; a hook that fails on and off is not said every time
KEEP = 200  # hooks in the history; the longest unused go first
QUEUE = 100  # waiting runs of one background hook
_lock = threading.Lock()


def path() -> Path:
    from alice.config import alice_home

    return alice_home() / "hooks-history.json"


def key(event: str, matcher: str, command: str) -> str:
    return hashlib.sha256(json.dumps([event, matcher, command]).encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _read() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def last(k: str) -> dict[str, Any]:
    """The last run of a hook: at, secs, code, fails (in a row), error and error_at (kept after a good run). {}: never ran."""
    return {x: v for x, v in _read().get(k, {}).items() if x != "told"}


def note(k: str, code: int, secs: float, error: str = "") -> bool:
    """Write down one run; error: why it failed, "" when it didn't. True: it has failed so often that the user should
    hear it now."""
    now = time.time()
    with _lock:
        rows = _read()
        row = rows.get(k, {})
        fails = int(row.get("fails") or 0) + 1 if error else 0
        row.update(at=now, secs=round(secs, 2), code=code, fails=fails)
        if error:
            row.update(error=error[:500], error_at=now)
        tell = fails == FAILS_TO_TELL and now - float(row.get("told") or 0) > TELL_AGAIN
        if tell:
            row["told"] = now
        rows[k] = row
        if len(rows) > KEEP:
            rows = dict(sorted(rows.items(), key=lambda r: float(r[1].get("at") or 0))[-KEEP:])
        p = path()
        tmp = p.with_suffix(".json.tmp")
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except OSError:  # a full disk, or another program reading it: the hook itself ran
            log.debug("could not write the hook history", exc_info=True)
    return tell


class Later:
    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._jobs: dict[str, deque[Callable[[], None]]] = {}  # a hook is in here while a run of it waits or works

    def add(self, k: str, job: Callable[[], None]) -> bool:
        """Run job after the earlier ones of this hook. False: too many are waiting, it is left out."""
        with self._changed:
            jobs = self._jobs.get(k)
            if jobs is not None:
                if len(jobs) >= QUEUE:
                    return False
                jobs.append(job)
                return True
            self._jobs[k] = deque([job])
        threading.Thread(target=self._work, args=(k,), daemon=True, name="alice-hook").start()
        return True

    def _work(self, k: str) -> None:
        while True:
            with self._changed:
                jobs = self._jobs[k]
                if not jobs:
                    del self._jobs[k]
                    self._changed.notify_all()
                    return
                job = jobs.popleft()
            try:
                job()
            except Exception:  # noqa: BLE001 - one broken run must not hold up the next
                log.warning("a background hook failed", exc_info=True)

    def wait(self, keys: set[str], timeout: float) -> bool:
        """Wait until nothing of these hooks is left to run."""
        with self._changed:
            return self._changed.wait_for(lambda: not keys & self._jobs.keys(), timeout)


later = Later()
