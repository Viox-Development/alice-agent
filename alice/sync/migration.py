"""Bringing an existing PC into an account (#1050 step 13): a look at what goes up first, then the upload on the user's
word, and a way back.

A PC that signs in to an ALICE account keeps everything it has and keeps working as before. Its chats stay PC chats.
What the account sync would send (alice/sync/pc.py: the memory notes, the provider sign-ins and the .env keys the user
marks for the cloud) goes up only after Settings → Connections → Cloud and phone showed the list (preview) and the
user chose Upload (start). Until then the sync only writes the PC's chat list, which the phone needs to see this PC's
chats and which only the account's devices can read.

Stop takes the word back: nothing more goes up (what is already in the account stays there until removed from it), the
PC keeps all its data, and signing out (unpairing) leaves it a local install as before.

A PC whose memory sync already ran before this step (it synced under the old rule) counts as having said yes.

The state is ALICE_HOME/sync/upload.json: {"v": 1, "account": <id>, "at": <time>} for the account the user said yes to.
Another account (signed out and in elsewhere) asks again.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from alice.sync import items
from alice.sync import memory as mem

VERSION = 1
SHOWN = 200  # memory files listed by name in the preview; the rest are counted


def _path(home: Path) -> Path:
    return home / "upload.json"


def _read(home: Path) -> dict[str, Any]:
    try:
        data = json.loads(_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("v") == VERSION else {}


def _synced_before(home: Path, account: str) -> bool:
    """Did this PC's memory sync already run for this account (before the upload needed a yes)?"""
    try:
        state = json.loads((home / "memory.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(state, dict) and bool(state.get("dry_run")) and state.get("scope") == account \
        and state.get("own") is not None


def approved(home: Path, account: str) -> bool:
    """May the sync send this PC's memory and sign-ins to this account?"""
    if not account:
        return False
    data = _read(home)
    if data.get("account") == account:
        return not data.get("stopped")
    if data:
        return False  # a word given for another account, or a stop: ask again
    return _synced_before(home, account)


def _write(home: Path, data: dict[str, Any]) -> None:
    mem._write_atomic(_path(home), json.dumps({"v": VERSION, **data}).encode("utf-8"), private=True)


def start(home: Path, account: str, now: float | None = None, memory: bool = True, new_logins: str = "cloud") -> None:
    """The user's yes: the next sync pass sends the sign-ins and, with memory, the notes. new_logins: the vault for a
    sign-in the user hasn't decided about ("devices": the server can't read it)."""
    if not account:
        raise ValueError("not signed in")
    if new_logins not in ("cloud", "devices"):
        raise ValueError("bad place")
    _write(home, {"account": account, "at": time.time() if now is None else now, "memory": memory is True,
                  "new_logins": new_logins})


def choices(home: Path, account: str) -> dict[str, Any]:
    """What the user's yes covers: {"memory": bool, "new_logins": vault}. A yes from before there was a choice covered
    both, with new sign-ins in the cloud vault."""
    data = _read(home) if approved(home, account) else {}
    return {"memory": data.get("memory") is not False, "new_logins": "devices" if data.get("new_logins") == "devices"
            else "cloud"}


def stop(home: Path, account: str, now: float | None = None) -> None:
    """The user's stop: nothing more goes up from this PC to this account. Nothing is deleted anywhere."""
    _write(home, {"account": account, "at": time.time() if now is None else now, "stopped": True})


def state(home: Path, account: str) -> str:
    """"on" (the sync sends), "stopped" (the user stopped it), or "ask" (the preview and the yes are still to come)."""
    if approved(home, account):
        return "on"
    data = _read(home)
    return "stopped" if data.get("account") == account and data.get("stopped") else "ask"


def preview(client: Any, memory: mem.MemorySync | None, logins: dict[str, Any] | None) -> dict[str, Any]:
    """What goes up and what stays, for the page. memory: the PC's memory sync (None: the memory is off here).
    logins: alice.sync.logins.overview() of this PC. Reads the cloud vault's listing; sends nothing. Never a secret."""
    out: dict[str, Any] = {"memory": {"on": memory is not None}, "logins": [], "keys": [], "keys_left": []}
    if memory is not None:
        mine, too_large = memory.scan()
        listing = items.ClientIO(client, "cloud").list()
        have = {n[len(mem.BLOB):] for n in listing if n.startswith(mem.BLOB)}
        new = {rel: e for rel, e in mine.items() if e[0] not in have}
        out["memory"] = {"on": True, "files": len(mine), "bytes": sum(e[1] for e in mine.values()),
                         "new": len(new), "new_bytes": sum(e[1] for e in new.values()),
                         "names": sorted(new)[:SHOWN], "too_large": sorted(too_large)[:SHOWN],
                         "too_large_count": len(too_large)}
    for x in (logins or {}).get("logins", []):
        if x.get("here"):
            out["logins"].append({"name": x["name"], "provider": x.get("provider", ""),
                                  "where": "devices" if (x.get("moving_to") or x.get("where")) == "devices" else "cloud"})
    for k in (logins or {}).get("env", []):
        (out["keys"] if k.get("marked") else out["keys_left"]).append(k["name"])
    return out
