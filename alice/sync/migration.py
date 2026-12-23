"""Bringing an existing PC into an account (#1050 step 13): a look at what goes up first, then the upload on the user's
word, and a way back.

A PC that signs in to an ALICE account keeps everything it has and keeps working as before. Its chats stay PC chats.
What the account sync would send (alice/sync/pc.py: the memory notes, the provider sign-ins and the .env keys the user
marks for the cloud) goes up only after Settings → Connections → Cloud and phone showed the list (preview) and the
user chose Upload (start). Until then the sync only writes the PC's chat list, which the phone needs to see this PC's
chats and which only the account's devices can read.

Stop takes the word back: nothing more goes up (what is already in the account stays there until removed from it), the
PC keeps all its data, and signing out (unpairing) leaves it a local install as before. A sign-in or key the user takes
back leaves the cloud vault with the next pass (logins.py). The notes are deleted there only when the user asks for it
(forget_memory here, clear_memory on the server), since a pass that only sees them gone would delete them on other PCs.

A PC whose memory sync already ran before this step (it synced under the old rule) counts as having said yes.

The state is ALICE_HOME/sync/upload.json: {"v": 1, "account": <id>, "at": <time>} for the account the user said yes to,
with "all_keys": true when that yes was to every API key, the ones added later included (logins.marked). Another account
(signed out and in elsewhere) asks again, and a stop ends all of it. asked.json holds the accounts for which the one
question ("Should it all work in the cloud too?") was answered on this PC, whatever the answer was.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from alice.sync import items
from alice.sync import memory as mem

VERSION = 1
WEB_FORGET = "web-forget"  # in accounts/<id>/sync: the account's ALICE in the browser is still to delete hers (web_notes.py)
FORGET = "mem.forget"  # in the cloud vault: the user wants the server's copy of the memory deleted
ASKED = "asked.json"
SHOWN = 200  # memory files listed by name in the preview; the rest are counted


def _path(home: Path) -> Path:
    return home / "upload.json"


def _read(home: Path, name: str = "upload.json") -> dict[str, Any]:
    try:
        data = json.loads((home / name).read_text(encoding="utf-8"))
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


def start(home: Path, account: str, now: float | None = None, memory: bool = True, new_logins: str = "cloud",
          every_key: bool = False) -> None:
    """The user's yes: the next sync pass sends the sign-ins and, with memory, the notes. new_logins: the vault for a
    sign-in the user hasn't decided about ("devices": the server can't read it). every_key: the yes was to all API keys,
    so one that is added later goes too."""
    if not account:
        raise ValueError("not signed in")
    if new_logins not in ("cloud", "devices"):
        raise ValueError("bad place")
    _write(home, {"account": account, "at": time.time() if now is None else now, "memory": memory is True,
                  "new_logins": new_logins, **({"all_keys": True} if every_key is True else {})})


def choices(home: Path, account: str) -> dict[str, Any]:
    """What the user's yes covers: {"memory": bool, "new_logins": vault}. A yes from before there was a choice covered
    both, with new sign-ins in the cloud vault."""
    data = _read(home) if approved(home, account) else {}
    return {"memory": data.get("memory") is not False, "new_logins": "devices" if data.get("new_logins") == "devices"
            else "cloud"}


def all_keys(home: Path, account: str) -> bool:
    """Does the user's yes to this account cover every API key of this PC, also one added later?"""
    return approved(home, account) and _read(home).get("all_keys") is True


def asked(home: Path, account: str) -> bool:
    """Was the one question answered on this PC for this account?"""
    accounts = _read(home, ASKED).get("accounts")
    return isinstance(accounts, list) and account in accounts


def set_asked(home: Path, account: str) -> None:
    if not account or asked(home, account):
        return
    accounts = _read(home, ASKED).get("accounts")
    accounts = [a for a in accounts if isinstance(a, str)] if isinstance(accounts, list) else []
    mem._write_atomic(home / ASKED, json.dumps({"v": VERSION, "accounts": [*accounts, account][-50:]}).encode("utf-8"),
                      private=True)


def stop(home: Path, account: str, now: float | None = None) -> None:
    """The user's stop: nothing more goes up from this PC to this account. Nothing is deleted anywhere."""
    _write(home, {"account": account, "at": time.time() if now is None else now, "stopped": True})


def cloud_notes(listing: dict[str, int]) -> int:
    """How many notes' contents the cloud vault holds. 0 once their deletion was asked for."""
    return 0 if FORGET in listing else sum(1 for n in listing if n.startswith(mem.BLOB) and not items.is_part(n))


def forget_memory(client: Any, home: Path, side: str) -> list[str]:
    """Have the notes deleted that are in the cloud already. The server does it on its next pass (clear_memory), its own
    copy included; this PC's notes stay. While another PC of the account still sends its notes they stay, and that PC's
    device id is in the answer: taking the server's copy away under it would read there as deleted notes."""
    io = items.ClientIO(client, "cloud")
    listing = io.list()
    own = mem.MANIFEST + side
    names = [n for n in listing if n.startswith(mem.MANIFEST + "pc:") and not items.is_part(n) and n != own]
    pcs = {i: k for i, (k, kind) in client.log_state().approved.items() if kind == "pc"}
    others = {mem.signed_by_pc(n, client.account, v, pcs)
              for n, v in items.read_json(io, names, listing, limit=mem.MAX_MANIFEST).items()}
    items.remove(io, own, listing)
    (home / "memory.json").unlink(missing_ok=True)  # sent again some day, this PC starts with a dry run and no bases
    others -= {"", client.keys.device_id}
    if not others:
        items.write_json(io, FORGET, {"v": VERSION, "at": time.time()}, listing)
    return sorted(others)


def clear_memory(io: items.VaultIO, home: Path) -> int:
    """The server's side of forget_memory, before its memory sync looks at an account: once the user asked for it, delete
    the account's copy of the notes (accounts/<id>/kasa, what beyin itself put there left alone), what the sync kept of
    replaced ones, and every memory item of the cloud vault. Its ALICE in the browser deletes hers when she next runs. Returns how many files went. It can be run again after it
    was cut off: the request goes last."""
    listing = io.list()
    if FORGET not in listing:
        return 0
    folder, gone = home / "kasa", 0
    for path in sorted(folder.rglob("*"), reverse=True):
        rel = path.relative_to(folder).as_posix()
        if path.is_dir() and not path.is_symlink():
            if not mem.skipped_dir(rel):
                try:
                    path.rmdir()
                except OSError:
                    pass  # something of beyin's is in it
        elif not mem.skipped(rel):
            path.unlink(missing_ok=True)
            gone += 1
    shutil.rmtree(home / "sync" / "memory-trash", ignore_errors=True)
    for name in ("memory.json", "memory-dry-run.txt"):
        (home / "sync" / name).unlink(missing_ok=True)
    for name in listing:
        if name.startswith("mem.") and name != FORGET and not items.is_part(name):
            items.remove(io, name, listing)
    mem._write_atomic(home / "sync" / WEB_FORGET, str(time.time()).encode("ascii"), private=True)
    items.remove(io, FORGET, listing)
    return gone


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
        in_cloud = cloud_notes(listing)
        have = {n[len(mem.BLOB):] for n in listing if n.startswith(mem.BLOB)}
        new = {rel: e for rel, e in mine.items() if e[0] not in have}
        out["memory"] = {"on": True, "in_cloud": in_cloud, "files": len(mine), "bytes": sum(e[1] for e in mine.values()),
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
