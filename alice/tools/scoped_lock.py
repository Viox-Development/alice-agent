"""Resource-scoped desktop lock (issue #1376): chats that use different parts of the machine run at the same time.

One global lock made a headless browser task, or a Background task on app A, wait for any other chat's screen work.
The machine is now several resources, each a key:

- `physical_hid`: the real mouse, keyboard and foreground focus (Drive mode, the visible desktop): one owner;
- `browser_profile:<name>`: one browser profile (one persistent Chromium profile, the app's built-in browser): one
  owner, independent from `physical_hid` when the browser is not on the user's screen;
- `app_target:<id>`: one bound Background target app: one owner, so Background tasks on different apps overlap;
- `hud_guide:<id>`: an overlay ALICE draws: shared, it never makes anyone wait.

A tool call takes all the keys it needs at once (all or none), and an owner keeps them until its turn ends, as before.
Taking a key while already holding others can close a cycle (chat A holds X and waits for Y, chat B holds Y and wants
X): the request that would close it is refused with `LockCycle` instead of waiting forever.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Iterable

PHYSICAL_HID = "physical_hid"
DEFAULT_PROFILE = "alice"
SHARED_PREFIXES = ("hud_guide:",)


def browser_profile(name: str = DEFAULT_PROFILE) -> str:
    return f"browser_profile:{name}"


def app_target(target: Any) -> str:
    return f"app_target:{target}"


def hud_guide(overlay: Any) -> str:
    return f"hud_guide:{overlay}"


# What a tool that drives the screen takes when it says nothing more: the whole desktop, as the old global lock did.
EVERYTHING: tuple[str, ...] = (PHYSICAL_HID, browser_profile())


def shared(key: str) -> bool:
    return key.startswith(SHARED_PREFIXES)


class LockCycle(RuntimeError):
    """Waiting for these keys would deadlock: their owner is waiting for a key this owner holds."""


class ScopedResourceLock:
    """Exclusive keys with one owner each (shared keys are never held). on_handoff(prev, new) runs, outside the
    lock, when a key passes to a different owner than the one that held it last."""

    def __init__(self, on_handoff: Callable[[Any, Any], None] | None = None) -> None:
        self._cond = threading.Condition()
        self._owners: dict[str, Any] = {}
        self._last: dict[str, Any] = {}
        self._waiting: dict[int, tuple[Any, frozenset[str]]] = {}  # id(owner) -> (owner, keys it waits for)
        self.on_handoff = on_handoff

    # ------------------------------------------------------------------ queries
    @property
    def owner(self) -> Any:
        """Who drives the real mouse and keyboard now (None: nobody)."""
        return self._owners.get(PHYSICAL_HID)

    def owner_of(self, key: str) -> Any:
        return self._owners.get(key)

    def owners(self) -> list[Any]:
        """Who holds something now."""
        with self._cond:
            return list({id(o): o for o in self._owners.values()}.values())

    def held(self, owner: Any) -> set[str]:
        with self._cond:
            return {k for k, o in self._owners.items() if o is owner}

    def held_by(self, owner: Any, keys: Iterable[str] = EVERYTHING) -> bool:
        with self._cond:
            return all(self._owners.get(k) is owner for k in keys if not shared(k))

    # ------------------------------------------------------------------ acquire / release
    def acquire(self, owner: Any, cancelled: Callable[[], bool], on_wait: Callable[[], None] | None = None,
                keys: Iterable[str] = EVERYTHING) -> bool:
        """Wait until every exclusive key is free (or already ours), then take them all; False if cancelled.
        Raises LockCycle when waiting would deadlock."""
        want = frozenset(k for k in keys if not shared(k))
        handoffs: list[Any] = []
        with self._cond:
            told = False
            try:
                while True:
                    busy = self._others(want, owner)
                    if not busy:
                        break
                    if self._cycle(owner, busy):
                        raise LockCycle("another chat holds what this step needs and is waiting for this chat")
                    if cancelled():
                        return False
                    self._waiting[id(owner)] = (owner, want)
                    if not told and on_wait is not None:
                        on_wait()
                        told = True
                    self._cond.wait(0.25)
            finally:
                self._waiting.pop(id(owner), None)
            for k in want:
                prev = self._last.get(k)
                if prev is not None and prev is not owner and not any(p is prev for p in handoffs):
                    handoffs.append(prev)
                self._owners[k] = self._last[k] = owner
            self._cond.notify_all()  # others' cycle checks see the new holder
        if self.on_handoff is not None:
            for prev in handoffs:
                self.on_handoff(prev, owner)
        return True

    def release(self, owner: Any, keys: Iterable[str] | None = None) -> None:
        """Give back the keys (all of the owner's when None). A key held by someone else is left alone."""
        with self._cond:
            for k in list(self._owners) if keys is None else list(keys):
                if self._owners.get(k) is owner:
                    del self._owners[k]
            self._cond.notify_all()

    def _others(self, keys: Iterable[str], owner: Any) -> list[Any]:
        """The other owners of these keys, by identity (a ToolContext is a dataclass: two chats can compare equal)."""
        out: list[Any] = []
        for k in keys:
            o = self._owners.get(k)
            if o is not None and o is not owner and not any(x is o for x in out):
                out.append(o)
        return out

    def _cycle(self, owner: Any, busy: list[Any]) -> bool:
        """Whether one of `busy` waits, directly or through others, for a key `owner` holds."""
        mine = {k for k, o in self._owners.items() if o is owner}
        if not mine:
            return False
        seen: set[int] = set()
        todo = list(busy)
        while todo:
            o = todo.pop()
            if id(o) in seen:
                continue
            seen.add(id(o))
            entry = self._waiting.get(id(o))
            if entry is None:
                continue
            wanted = entry[1]
            if wanted & mine:
                return True
            todo.extend(self._others(wanted, o))
        return False
