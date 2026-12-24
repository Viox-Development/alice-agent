"""The memory of each account's ALICE in the browser, kept the same as on the account's computers and in its cloud chats.

An ALICE in the browser is a side of the memory sync, as a computer is ("web", alice/sync/memory.py). She has no key of
the account's cloud vault, which this server can open: so this carries the other sides' lists and notes to her, and hers
into the vault (alice/app/web_notes.py has her end and the steps). Notes stay in memory here and never reach a log.

Whatever she says is a program's of the person's: her list is read as any device's is (limits, plain paths), a note
must be what its hash says and be named by her list, and what she can put into the vault in a day has an end. She can
write nothing but her own list and notes, and no path of this server's comes from her.
"""

from __future__ import annotations

import base64
import json
import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alice import hosts
from alice.account import webapps
from alice.sync import items
from alice.sync import memory as mem
from alice.sync import migration
from alice.sync.server import has_cloud_key

if TYPE_CHECKING:
    from alice.account.webapps import App, WebApps

NOTES = "/api/web/notes"
SIDE = "web"
LOOK = 5.0  # s: is there an ALICE to ask?
EVERY = 30.0  # s from one look at an ALICE's memory to the next
STEP = 60.0  # s for one of her answers
WHOLE = 180.0  # s for all of them in one go; the rest next time
ROUNDS = 40
PIECE = 6 * 1024 * 1024  # bytes of notes in one request
LISTS = 12 * 1024 * 1024  # bytes of the other sides' lists in it
SAID = 14 * 1024 * 1024  # bytes of an answer
DAY = 512 * 1024 * 1024  # bytes of new notes that one ALICE may put into the vault in a day


class Said(Exception):
    """She didn't answer as she should."""


def read_list(text: Any, now: float) -> dict[str, Any]:
    """Her list, made again from what is well formed in it. Raises Said."""
    if not isinstance(text, str) or len(text) > mem.SERVER_MANIFEST or text.count("[") + text.count("{") > mem.MAX_LISTS \
            or text.count(",") > mem.MAX_COMMAS:
        raise Said("no list")
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        raise Said("no list") from None
    files = mem.parse_manifest(value)
    if files is None or sum({e[0]: e[1] for e in files.values()}.values()) > mem.MAX_TOTAL:
        raise Said("no list, or too much in it")
    at = value.get("updated")
    if type(at) not in (int, float) or not math.isfinite(at) or not 0 <= at <= mem.MAX_MTIME:
        at = now
    gone = mem.parse_gone(value)
    sure = sorted(mem.parse_sure(value) & set(gone))
    return {"v": mem.VERSION, "side": SIDE, "updated": at, "files": {k: list(v) for k, v in files.items()},
            "hist": {k: v for k, v in mem.parse_hist(value).items() if k in files},
            "gone": {k: list(v) for k, v in gone.items()}, **({"sure": sure} if sure else {})}


class WebNotes:
    def __init__(self, store: Any, root: Path, keys: Any, apps: WebApps, clock: Callable[[], float] = time.time):
        """keys: the server's own device keys, which open the cloud vaults."""
        self.store, self.root, self.keys, self.apps, self.clock = store, Path(root), keys, apps, clock
        self._over = threading.Event()
        self._at: dict[str, float] = {}  # when an account's was looked at
        self._busy: dict[str, threading.Thread] = {}
        self._same: dict[str, tuple[str, str]] = {}  # the vault's lists and her notes, when they last agreed
        self._put: dict[str, tuple[int, int]] = {}  # (day, bytes of new notes) of an account
        self._told: dict[str, float] = {}
        self._thread = threading.Thread(target=self._loop, daemon=True, name="web-notes")

    def begin(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._over.set()
        for t in [self._thread, *self._busy.values()]:
            if t.is_alive():
                t.join(5)

    def _loop(self) -> None:
        while not self._over.wait(LOOK):
            self.look()

    def look(self) -> None:
        """A thread for each ALICE that is due, so that a slow one is no other's affair."""
        now, running = time.monotonic(), self.apps.running()
        self._busy = {a: t for a, t in self._busy.items() if t.is_alive()}
        self._at = {a: at for a, at in self._at.items() if a in running}
        for account in running:
            if account not in self._busy and now - self._at.get(account, -EVERY) >= EVERY:
                self._at[account] = now
                self._busy[account] = t = threading.Thread(target=self._safely, args=(account,), daemon=True, name="web-notes-one")
                t.start()

    def _safely(self, account: str) -> None:
        try:
            self.run(account)
        except Exception as e:  # noqa: BLE001 - tried again soon; said once an hour, and only what kind it was
            now = time.monotonic()
            if now - self._told.get(account, -3600.0) >= 3600.0:
                self._told[account] = now
                why = str(e) if isinstance(e, Said) else type(e).__name__
                self.apps.log(f"[web] {account}: her memory wasn't shared: {why}")

    # -------------------------------------------------------------------------------------------- one account, once
    def run(self, account: str) -> bool:
        """Bring both to the same notes. False when there is nothing to do, or it isn't done yet."""
        app = self.apps.peek(account)
        if app is None or app.limited or hosts.is_closed(account, self.root):
            return False
        ends = time.monotonic() + WHOLE
        if not self._forgotten(app):
            return False
        if not has_cloud_key(self.store, account):
            return False  # no device of the account has shared its vault with this server
        io = items.StoreIO(self.store, account, self.keys, "cloud")
        index = {n: v for n, v in self.store.item_index(account, "cloud").items() if n.startswith("mem.")}
        if migration.FORGET in index:
            return False  # the sync deletes them first (migration.clear_memory)
        own = mem.MANIFEST + SIDE
        mark = json.dumps(sorted((n, v[0], v[1]) for n, v in index.items() if n.startswith(mem.MANIFEST) and not items.is_part(n)))
        look = self._ask(app, ends, {"do": "look"})
        if look.get("on") is not True:
            return False
        if self._same.get(account) == (mark, str(look.get("rev"))[:64]):
            return False
        listing = {n: v[0] for n, v in index.items()}
        have = [n[len(mem.BLOB):] for n in listing if n.startswith(mem.BLOB) and not items.is_part(n)]
        lists, left, stamp = {}, LISTS, None
        names = sorted(n for n in listing if n.startswith(mem.MANIFEST) and not items.is_part(n) and mem.safe_side(n[len(mem.MANIFEST):]))
        for name, value in mem.each_manifest(io, names[:mem.MAX_SIDES], listing, True):
            side = name[len(mem.MANIFEST):]
            if mem.parse_manifest(value) is None or value.get("side") != side:
                continue
            if name == own:
                stamp = value.get("updated")
                continue
            left -= len(json.dumps(value))
            if left >= 0:
                lists[side] = value
        notes: dict[str, str] = {}
        for _ in range(ROUNDS):
            said = self._ask(app, ends, {"do": "merge", "account": account, "have": have, "lists": lists, "stamp": stamp, "notes": notes})
            notes = self._read(io, listing, said.get("wants"))
            if not notes:
                break
        else:
            return False  # a lot of them: on with it next time
        if said.get("list") is not None and not self._take(app, io, read_list(said["list"], self.clock()), ends):
            return False
        if said.get("more") is not True:
            self._same[account] = (mark, str(said.get("rev"))[:64])
        return True

    def _ask(self, app: App, ends: float, data: dict[str, Any]) -> dict[str, Any]:
        left = ends - time.monotonic()
        if left <= 0 or self._over.is_set():
            raise Said("too slow")
        said = webapps.ask(app.path, app.token, NOTES, min(STEP, left), data, SAID)
        if not isinstance(said, dict) or said.get("ok") is not True:
            raise Said("she couldn't")
        return said

    def _forgotten(self, app: App) -> bool:
        """The person had the notes in the cloud deleted: hers go before anything is shared again."""
        asked = hosts.account_home(app.account, self.root) / "sync" / migration.WEB_FORGET
        try:
            when = asked.read_bytes()
        except OSError:
            return True
        self._ask(app, time.monotonic() + STEP, {"do": "forget"})
        with hosts.account_lock(app.account):
            if asked.exists() and asked.read_bytes() == when:
                asked.unlink()
        return True

    def _read(self, io: Any, listing: dict[str, int], wants: Any) -> dict[str, str]:
        """The notes she asked for that are there, as many as fit in one request."""
        out, size = {}, 0
        for sha in wants if isinstance(wants, list) else ():
            name = mem.BLOB + sha if isinstance(sha, str) else ""
            if name not in listing or sha in out:
                continue
            data = items.read(io, name, listing, limit=mem.MAX_FILE)
            if data is None or mem._sha(data) != sha:
                continue
            if out and size + len(data) > PIECE:
                break
            out[sha] = base64.b64encode(data).decode("ascii")
            size += len(data)
        return out

    def _take(self, app: App, io: Any, value: dict[str, Any], ends: float) -> bool:
        """Her list into the vault, after the notes in it that aren't there yet."""
        account, listing = app.account, io.list()
        sizes = {e[0]: e[1] for e in value["files"].values() if mem.BLOB + e[0] not in listing}
        day = int(self.clock() // 86400)
        was, used = self._put.get(account, (day, 0))
        used = used if was == day else 0
        if used + sum(sizes.values()) > DAY:
            raise Said("more new notes than fit in a day")
        while sizes:
            said = self._ask(app, ends, {"do": "send", "of": sorted(sizes)[:2000]}).get("notes")
            got = 0
            for sha, text in said.items() if isinstance(said, dict) else ():
                if sha not in sizes or not isinstance(text, str) or len(text) > mem.MAX_FILE * 4 // 3 + 4:
                    continue
                try:
                    data = base64.b64decode(text, validate=True)
                except ValueError:
                    continue
                if mem._sha(data) != sha:
                    continue
                with self._open(account, io) as there:
                    items.write(io, mem.BLOB + sha, data, there)
                del sizes[sha]
                got += len(data)
                used += len(data)
                self._put[account] = (day, used)
                if used > DAY:
                    raise Said("more new notes than fit in a day")
            if not got and sizes:
                return False  # changed there meanwhile: her next list says how
        with self._open(account, io) as there:
            items.write_json(io, mem.MANIFEST + SIDE, value, there)
        return True

    def _open(self, account: str, io: Any) -> _Open:
        return _Open(self, account, io)


class _Open:
    """The account's vault to write to, unless the account or its notes are being deleted."""

    def __init__(self, notes: WebNotes, account: str, io: Any):
        self.notes, self.account, self.io, self.lock = notes, account, io, hosts.account_lock(account)

    def __enter__(self) -> dict[str, int]:
        self.lock.acquire()
        try:
            there = self.io.list()
            if hosts.is_closed(self.account, self.notes.root) or migration.FORGET in there \
                    or (hosts.account_home(self.account, self.notes.root) / "sync" / migration.WEB_FORGET).exists():
                raise Said("the notes are being deleted")
            return there
        except BaseException:
            self.lock.release()
            raise

    def __exit__(self, *_: object) -> None:
        self.lock.release()
