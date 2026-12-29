"""The PC's chat list in the account's DEVICES vault (#1050 step 7).

A PC signed in to the ALICE account writes the list of its chats to the devices vault, so the user's other devices
(the phone, another PC) can show PC chats and cloud chats in one list even when the gateway is off. Only titles and
counts leave the PC, never the messages, and the devices vault is end-to-end encrypted to the user's devices: the
account server stores the item but holds no key to open it (vault.may_hold).

Item: one per PC, named ``chats.<host>`` where host is the PC's id from hosts.this_host() (``chats.pc:1a2b3c4d5e6f``),
stored with items.write (zlib, split into ``chats.<host>~<ver>.<i>`` parts if it ever passes ~700 KB). Its value is
UTF-8 JSON:

    {
      "v": 1,
      "host": "pc:1a2b3c4d5e6f",          # must equal the part of the name after "chats."
      "device": "<account device id>",     # the device that wrote it
      "name": "DESKTOP-ABC",              # the PC's name, for the list's group header
      "updated": 1797500000.0,             # when the list was made (unix seconds)
      "chats": [                           # newest first, at most MAX_CHATS
        {"id": "20261217-170000-k3f9",     # the chat's id (session file name), unique across hosts
         "title": "Kod incelemesi",       # the title the list shows (user's title, generated title or first prompt)
         "host": "pc:1a2b3c4d5e6f",        # where it runs; always the PC for now
         "status": "running" | "idle",     # running: saved in the last RUNNING_WINDOW seconds or reported running
         "last": 1797499990.0,             # last activity (session file's mtime)
         "messages": 12,                   # user + assistant messages, the archived ones included
         "kind": "chat" | "task" | "channel" | "main",
         "pinned": false}
      ]
    }

Readers (read_all here, the phone's Java client later) must treat every field as optional, ignore unknown ones and
drop an item whose "host" doesn't match its name. A PC deletes its own item when it signs out of the account.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from alice.sync import items

log = logging.getLogger(__name__)

PREFIX = "chats."
VERSION = 1
MAX_CHATS = 400  # newest first; a PC with more shows these
MAX_TITLE = 120
MIN_INTERVAL = 30.0  # seconds between two writes; a change waits for the rest of it
RUNNING_WINDOW = 90.0  # a chat saved this recently is shown as running (the agent saves at every step)


def item_name(host: str) -> str:
    return PREFIX + host


def _count(path: Path) -> int:
    """User and assistant messages in a session file and its archive."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    msgs = data.get("messages") if isinstance(data, dict) else None
    n = sum(1 for m in msgs or [] if isinstance(m, dict) and m.get("role") in ("user", "assistant")) \
        if isinstance(msgs, list) else 0
    try:
        with path.with_name(f"{path.stem}.archive.jsonl").open(encoding="utf-8") as f:
            for line in f:
                if '"role": "user"' in line or '"role":"user"' in line \
                        or '"role": "assistant"' in line or '"role":"assistant"' in line:
                    n += 1
    except OSError:
        pass  # no archive file yet, or not readable
    return n


_counts: dict[str, tuple[tuple[int, int, int, int], int]] = {}
_counts_lock = threading.Lock()


def _sig(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
    except OSError:
        return (0, 0)
    return (st.st_mtime_ns, st.st_size)


def _cached_count(path: Path) -> int:
    sig = _sig(path) + _sig(path.with_name(f"{path.stem}.archive.jsonl"))
    with _counts_lock:
        hit = _counts.get(str(path))
    if hit is not None and hit[0] == sig:
        return hit[1]
    n = _count(path)
    with _counts_lock:
        _counts[str(path)] = (sig, n)
    return n


def snapshot(running: Callable[[], list[str]] | None = None, now: float | None = None,
             limit: int = MAX_CHATS) -> list[dict[str, Any]]:
    """This PC's chats as the item lists them, newest first. running: ids the app reports running, if it can."""
    from alice import hosts
    from alice import session as sess

    now = time.time() if now is None else now
    here = hosts.this_host()
    live = set(running() if running else [])
    meta = sess.load_meta()
    try:
        main = __import__("alice.work", fromlist=["main_sid"]).main_sid()
    except Exception:  # noqa: BLE001 - the list is still right without the Everything chat marked
        main = ""
    rows = []
    for sid, _cwd, first in sess.list_sessions(limit):
        path = sess.sessions_dir() / f"{sid}.json"
        try:
            last = path.stat().st_mtime
        except OSError:
            continue
        got = meta.get(sid)
        m: dict[str, Any] = got if isinstance(got, dict) else {}
        title = str(m.get("title") or m.get("auto_title") or first or "").replace("\n", " ").strip()[:MAX_TITLE]
        kind = "main" if sid == main else "task" if isinstance(m.get("task"), dict) \
            else "channel" if isinstance(m.get("channel"), dict) else "chat"
        host, _account = sess.load_place(sid)
        rows.append({"id": sid, "title": title, "host": host if hosts.is_pc(host) else here,
                     "status": "running" if sid in live or 0 <= now - last < RUNNING_WINDOW else "idle",
                     "last": round(last, 3), "messages": _cached_count(path), "kind": kind,
                     "pinned": bool(m.get("pinned"))})
    rows.sort(key=lambda r: r["last"], reverse=True)
    return rows


def document(chats: list[dict[str, Any]], device: str, name: str, now: float) -> dict[str, Any]:
    from alice import hosts

    return {"v": VERSION, "host": hosts.this_host(), "device": device, "name": name, "updated": now, "chats": chats}


def _clean_chat(c: Any, host: str) -> dict[str, Any] | None:
    if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"]:
        return None
    num = lambda k: float(c[k]) if isinstance(c.get(k), (int, float)) else 0.0  # noqa: E731
    return {"id": c["id"][:64], "title": str(c.get("title") or "")[:MAX_TITLE],
            "host": c["host"] if isinstance(c.get("host"), str) else host,
            "status": c["status"] if c.get("status") in ("running", "idle") else "idle",
            "last": num("last"), "messages": int(num("messages")),
            "kind": c["kind"] if c.get("kind") in ("chat", "task", "channel", "main") else "chat",
            "pinned": c.get("pinned") is True}


def parse(name: str, value: Any) -> dict[str, Any] | None:
    """An item as read_all returns it, or None when it isn't a chat list or names another host than its own."""
    host = name[len(PREFIX):]
    if not name.startswith(PREFIX) or items.is_part(name) or not isinstance(value, dict) or value.get("host") != host:
        return None
    chats = [x for x in (_clean_chat(c, host) for c in value.get("chats") or [] if isinstance(value.get("chats"), list))
             if x is not None]
    return {"host": host, "device": str(value.get("device") or ""), "name": str(value.get("name") or "")[:60],
            "updated": float(value["updated"]) if isinstance(value.get("updated"), (int, float)) else 0.0,
            "chats": chats}


def read_all(io: items.VaultIO) -> list[dict[str, Any]]:
    """Every PC's chat list in the vault: [{"host", "device", "name", "updated", "chats": [...]}], newest PC first."""
    listing = io.list()
    names = [n for n in listing if n.startswith(PREFIX) and not items.is_part(n)]
    out = [p for p in (parse(n, v) for n, v in items.read_json(io, names, listing).items()) if p is not None]
    out.sort(key=lambda p: p["updated"], reverse=True)
    return out


def forget_device(io: items.VaultIO, device: str) -> int:
    """Remove the lists of a device that was taken out of the account: it can't do that itself any more."""
    gone = [p["host"] for p in read_all(io) if device and p["device"] == device]
    for host in gone:
        items.remove(io, item_name(host))
    return len(gone)


def merged(lists: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The chats of every list in one, newest activity first; each row also says which PC ("pc_name") has it."""
    rows = [{**c, "pc_name": p["name"]} for p in lists for c in p["chats"]]
    rows.sort(key=lambda r: r["last"], reverse=True)
    return rows


class ChatListPusher:
    """Writes this PC's chat list when it changed, at most every MIN_INTERVAL seconds. tick() is cheap when nothing
    changed: the list is made from the session files' cached stat, and only a different list is written."""

    def __init__(self, clock: Callable[[], float] = time.time, running: Callable[[], list[str]] | None = None):
        self.clock = clock
        self.running = running
        self._last_written = 0.0
        self._last_sig = ""
        self._last_host = ""
        # tick() and forget() never overlap: a pass that was writing when the user signed out would otherwise put
        # the list back right after forget() removed it, and no device would ever remove it again.
        self._lock = threading.Lock()

    def tick(self, io: items.VaultIO, device: str, name: str) -> bool:
        """Write the list if it changed and MIN_INTERVAL has passed. Returns True when it wrote."""
        with self._lock:
            return self._tick(io, device, name)

    def _tick(self, io: items.VaultIO, device: str, name: str) -> bool:
        from alice import hosts

        now = self.clock()
        if self._last_written and 0 <= now - self._last_written < MIN_INTERVAL:
            return False
        chats = snapshot(self.running, now)
        # "running" turns into "idle" just by time passing: part of the signature, so the list updates then too
        sig = json.dumps(chats, sort_keys=True)
        host = hosts.this_host()
        if sig == self._last_sig and host == self._last_host:
            return False
        items.write_json(io, item_name(host), document(chats, device, name, now))
        self._last_written, self._last_sig, self._last_host = now, sig, host
        log.info("chat list: %d chats written to the devices vault", len(chats))
        return True

    def forget(self, io: items.VaultIO) -> None:
        """Remove this PC's list (on sign-out)."""
        from alice import hosts

        with self._lock:
            # reset first: after signing in again the list is written at the next tick even if nothing changed
            self._last_written, self._last_sig, self._last_host = 0.0, "", ""
            items.remove(io, item_name(hosts.this_host()))
