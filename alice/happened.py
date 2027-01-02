"""What ends or comes in while nobody asks: a background command, a task, a report of a watch, a feed's message (#1970).

The places where it happens tell it here, and whoever is interested listens (alice/core/wakes.py). It is told in the
thread where it happened, so a listener comes back quickly.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any, Callable

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Happening:
    kind: str  # one of alice/core/wakes.py ON
    name: str = ""  # the command line, the task's title, the file, the message's title
    text: str = ""  # what came out of it: somebody else's words, never an instruction
    sid: str = ""  # the chat it belongs to
    key: str = ""  # which one: the pid, the task's chat, the number of the watch
    ok: bool | None = None  # did it end well? None: that can't be said of it
    code: int | None = None  # a command's exit code
    by: str = ""  # a hook event: the wake that began the turn it happened in

    def row(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Happening":
        return cls(**{k: v for k, v in row.items() if k in cls.__dataclass_fields__})


_listeners: list[Callable[[Happening], Any]] = []


def listen(fn: Callable[[Happening], Any]) -> Callable[[], None]:
    """Returns what takes the listener off again."""
    _listeners.append(fn)
    return lambda: _listeners.remove(fn) if fn in _listeners else None


def tell(h: Happening) -> bool:
    """True: somebody brings it to its chat, so the usual report isn't needed."""
    taken = False
    for fn in list(_listeners):
        try:
            taken = bool(fn(h)) or taken
        except Exception:  # noqa: BLE001 - whoever listens must not stop what happened from being reported
            log.exception("a listener failed at %s", h.kind)
    return taken
