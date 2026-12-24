"""When does this ALICE next have something to do by herself?

On the web she is stopped while nobody is there (alice/account/webapps.py), and the account server starts her again for
what is planned. It needs one number for that, and gets nothing else: no name, no text, not even what it is for.

What has a time of its own counts with it (scheduled jobs, tasks, KAIROS, the night's review and memory care). What only
looks somewhere again and again (feeds, watched pull requests, tasks on GitHub or a folder) counts as once in POLL.
"""

from __future__ import annotations

import math
import time
import zlib
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any

POLL = 3600.0
NIGHT, SPREAD = (3, 5), 150  # the night's jobs: from this time on, within so many minutes (night.NIGHT_HOURS)


def _scheduled(cfg: Any, now: float) -> Iterator[float]:
    from alice.core.schedule import TaskStore

    for task in TaskStore().tasks:
        if task.pending:
            yield now
        elif task.enabled:
            try:
                yield task.next_run().timestamp()
            except ValueError:
                continue  # a date that never comes


def _tasks(cfg: Any, now: float) -> Iterator[float]:
    from alice.core.schedule import Cron
    from alice.core.tasks import SOURCE_EVERY, TaskBook, db_path

    if not db_path().exists():
        return
    with TaskBook() as book:
        if book.answered():
            yield now
        for task in book.list():
            if not task.enabled:
                continue
            state, kind = book.state(task.id), task.trigger.get("type", "manual")
            if state.get("run_now"):
                yield now
            elif kind == "schedule":
                since = state.get("last_fire") or state.get("armed") or task.created
                try:
                    yield Cron(str(task.trigger.get("cron", ""))).next_after(datetime.fromtimestamp(since)).timestamp()
                except ValueError:
                    continue
            elif kind in ("github", "folder"):
                every = float(task.trigger.get("every_minutes") or SOURCE_EVERY / 60) * 60
                yield float(state.get("polled") or now) + max(POLL, every)


def _kairos(cfg: Any, now: float) -> Iterator[float]:
    from alice import kairos

    state = kairos.load_state()
    if kairos.is_enabled(cfg, state):
        yield now if state.get("forced") else float(state.get("next") or now)


def _night(cfg: Any, now: float) -> Iterator[float]:
    """The night's review and memory care, after a day on which there was a chat. Not at the same minute for everybody."""
    from alice import hosts, kasa, kasa_care, night
    from alice.session import sessions_dir

    today = datetime.fromtimestamp(now)
    care = kasa.enabled(cfg) and kasa_care.due(now)
    review = bool((cfg.data.get("night") or {}).get("enabled", True)) and night._state().get("ran") != today.strftime("%Y-%m-%d")
    runs = kasa_care.runs() if kasa.enabled(cfg) else []
    last = max((float(r.get("at") or 0) for r in runs), default=0.0)
    if not any(f.stat().st_mtime > last for f in sessions_dir().glob("*.json")):
        return
    at = today.replace(hour=NIGHT[0], minute=NIGHT[1], second=0, microsecond=0) + timedelta(
        minutes=zlib.crc32(hosts.this_host().encode()) % SPREAD)
    if (care or review) and today < at + timedelta(hours=1):
        yield max(now, at.timestamp())
    else:
        yield (at + timedelta(days=1)).timestamp()


def _polls(cfg: Any, now: float) -> Iterator[float]:
    from alice import prwatch
    from alice.core import feeds
    from alice.tools import gmail

    if ((cfg.data.get("gmail") or {}).get("notify", True) and gmail.accounts()) or (prwatch.store_path().exists() and any(not w.finished for w in prwatch.load())) or \
            any(f.enabled for f in feeds.load_feeds()[0]):
        yield now + POLL


SOURCES: tuple[Callable[[Any, float], Iterator[float]], ...] = (_scheduled, _tasks, _kairos, _night, _polls)


def next_due(cfg: Any, now: float | None = None) -> float | None:
    """The earliest of them, or None when there is nothing. A source that can't be read is left out."""
    now = time.time() if now is None else now
    found: list[float] = []
    for source in SOURCES:
        try:
            found += [t for t in source(cfg, now) if not math.isnan(t)]
        except Exception:  # noqa: BLE001 - a broken file of the person's: the others still count
            continue
    return max(now, min(found)) if found else None
