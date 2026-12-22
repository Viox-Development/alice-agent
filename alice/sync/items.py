"""Values of any size as vault items, and the two ways to reach a vault (#1054 step 4).

A vault item holds at most vault.MAX_ITEM bytes and one answer of the account server at most a few megabytes, so a
value is compressed and, when it is still too large, split:

    <name>              b"Z" + zlib(value)                                     small value, one item
    <name>              b"C" + JSON {"ver", "n", "sha", "size"}                large value: the head
    <name>~<ver>.<i>    b"P" + part i of zlib(value)                           its parts, written before the head

ver is the start of the value's SHA-256, so a new value never overwrites the parts an older head still points at; the
old parts are deleted after the new head is in. A reader checks the SHA-256 of what it put together and refuses a
value that doesn't match (a head and parts of two different writes).

Since #1284 a head carries a revision inside the sealed bytes: b"z"/b"c" + 8 bytes rev + the same body (b"Z"/b"C" heads
from before read as rev 0). A write takes rev = max(last rev seen + 1, now in ms); each side keeps the highest rev it
saw per item (RevBook) and refuses an older one, so the server can't hand a device an older copy of an item it already
saw newer. And a write of an item this side read in the same pass is conditional (the server's expect): when another
side wrote it meanwhile the server refuses with ConflictError, and the next pass reads and merges again.

VaultIO is one vault as one side sees it: ClientIO for a device (through AccountClient), StoreIO for the server,
which opens the cloud vault with its own device keys straight from the account store.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import zlib
from collections.abc import Iterable
from typing import Any, Protocol

from alice.account import vault

log = logging.getLogger(__name__)

CHUNK = 700 * 1024  # compressed bytes per part: sealed and in base64 it stays under the 1,000,000 characters the
#                     account API takes for one item (crypto.unb64), and so under vault.MAX_ITEM
MAX_VALUE = 64 * 1024 * 1024  # a value never opens to more than this (a broken or hostile item)
MAX_NAME = 160  # leaves room for "~<ver>.<i>" under vault.check_name's 200


class SyncError(Exception):
    pass


class ConflictError(SyncError):
    """The item changed in the vault since this side read it: nothing was written; the next pass merges again."""


class RevBook:
    """The highest revision this side has seen per item of one vault (#1284), kept in path (none: in memory only).
    untracked: name prefixes not tracked (values that check themselves, like content-addressed blobs)."""

    def __init__(self, path: Any = None, account: str = "", untracked: tuple[str, ...] = ()):
        self.path, self.account, self.untracked = path, account, tuple(untracked)
        self.revs: dict[str, int] = {}
        self.dirty = False
        if path is not None:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and data.get("v") == 1 and data.get("account") == account \
                    and isinstance(data.get("revs"), dict):
                self.revs = {str(k): v for k, v in data["revs"].items() if isinstance(v, int) and v >= 0}

    def tracked(self, name: str) -> bool:
        return not (self.untracked and name.startswith(self.untracked))

    def get(self, name: str) -> int:
        return self.revs.get(name, 0) if self.tracked(name) else 0

    def see(self, name: str, rev: int) -> None:
        if self.tracked(name) and rev > self.revs.get(name, 0):
            self.revs[name] = rev
            self.dirty = True

    def save(self) -> None:
        if self.path is None or not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"v": 1, "account": self.account, "revs": self.revs}, sort_keys=True),
                       encoding="utf-8")
        os.replace(tmp, self.path)
        self.dirty = False


def _book(io: Any) -> RevBook:
    book = getattr(io, "book", None)
    if book is None:  # a VaultIO written before #1284: a book for this object's life
        book = RevBook()
        try:
            io.book = book
        except AttributeError:  # an IO that takes no new attributes (__slots__): the book lasts for this call only
            pass
    return book


def _digest(io: Any, name: str) -> str | None:
    seen = getattr(io, "seen", None)
    return seen(name) if callable(seen) else None


class VaultIO(Protocol):
    vault: str

    def list(self) -> dict[str, int]:
        """{item name: sealed size}."""
        ...

    def get(self, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]: ...

    def put(self, name: str, value: bytes) -> None: ...

    def delete(self, name: str) -> None: ...


class ClientIO:
    """A vault through a device's AccountClient."""

    def __init__(self, client: Any, name: str, book: RevBook | None = None):
        self.client, self.vault = client, name
        self.by: dict[str, str] = {}  # {item: id of the device that last wrote it, "server", or "" when not told}
        self.book = book if book is not None else RevBook()

    def seen(self, name: str) -> str | None:
        return (getattr(self.client, "digests", None) or {}).get((self.vault, name))

    def list(self) -> dict[str, int]:
        listed = self.client.list_items(self.vault)
        self.by = {k: str(v.get("by") or "") for k, v in listed.items()}
        return {k: int(v.get("size") or 0) for k, v in listed.items()}

    def get(self, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]:
        return self.client.get_items(self.vault, list(names), sizes) if names else {}

    def put(self, name: str, value: bytes, expect: str | None = None) -> None:
        try:
            if expect is None:
                self.client.put(self.vault, name, value)
            else:
                self.client.put(self.vault, name, value, expect=expect)
        except Exception as e:
            if getattr(e, "status", None) == 409:
                raise ConflictError(f"{name} changed in the {self.vault} vault meanwhile") from None
            raise

    def delete(self, name: str, expect: str | None = None) -> None:
        try:
            if expect is None:
                self.client.delete(self.vault, name)
            else:
                self.client.delete(self.vault, name, expect=expect)
        except Exception as e:
            if getattr(e, "status", None) == 409:
                raise ConflictError(f"{name} changed in the {self.vault} vault meanwhile") from None
            raise


class StoreIO:
    """The cloud vault of one account as the server sees it: straight from the account store, opened with the
    server's own device keys (the server is a holder of the cloud vault, never of the devices vault)."""

    def __init__(self, store: Any, account: str, keys: Any, name: str = "cloud"):
        if not vault.may_hold(name, vault.SERVER_KIND):
            raise SyncError("the server never holds the devices vault")
        self.store, self.account, self.keys, self.vault = store, account, keys, name
        self._key: vault.VaultKey | None = None
        self.book = RevBook()  # the server keeps no book across passes: the rollback it would guard against is its own
        self._digests: dict[str, str] = {}

    def seen(self, name: str) -> str | None:
        return self._digests.get(name)

    def key(self, fresh: bool = False) -> vault.VaultKey:
        from alice.account import store as st

        if self._key is None or fresh:
            held = self.store.vault_keys(self.account, st.SERVER).get(self.vault)
            if held is None:
                raise SyncError("the server holds no key of this account's cloud vault yet")
            self._key = vault.unwrap(self.keys, self.account, self.vault, held[0], held[1])
        return self._key

    def _stored(self, names: list[str] | None) -> dict[str, bytes]:
        if names is not None:
            try:
                return self.store.items(self.account, self.vault, names=names)
            except TypeError:  # an older store: everything, then pick
                pass
        every = self.store.items(self.account, self.vault)
        return every if names is None else {n: every[n] for n in names if n in every}

    def list(self) -> dict[str, int]:
        index = getattr(self.store, "item_index", None)
        if index is not None:
            return {k: int(v[0]) for k, v in index(self.account, self.vault).items()}
        return {k: len(v) for k, v in self._stored(None).items()}

    def get(self, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]:
        if not names:
            return {}
        stored = self._stored(list(dict.fromkeys(names)))
        self._digests.update({k: hashlib.sha256(b).hexdigest() for k, b in stored.items()})
        key = self.key()
        if any(vault.item_generation(b) != key.generation for b in stored.values() if len(b) >= 4):
            key = self.key(fresh=True)
        return {k: vault.open_item(key, self.account, k, b) for k, b in stored.items()}

    def put(self, name: str, value: bytes, expect: str | None = None) -> None:
        from alice.account import store as st

        for attempt in (1, 2):
            key = self.key(fresh=attempt == 2)
            sealed = vault.seal_item(key, self.account, name, value)
            try:
                if expect is None:
                    self.store.put_item(self.account, st.SERVER, self.vault, name, sealed)
                else:
                    self.store.put_item(self.account, st.SERVER, self.vault, name, sealed, expect=expect)
                self._digests[name] = hashlib.sha256(sealed).hexdigest()
                return
            except st.ConflictError:
                raise ConflictError(f"{name} changed in the cloud vault meanwhile") from None
            except st.AccountError:
                if attempt == 2:
                    raise

    def delete(self, name: str, expect: str | None = None) -> None:
        from alice.account import store as st

        try:
            if expect is None:
                self.store.delete_item(self.account, st.SERVER, self.vault, name)
            else:
                self.store.delete_item(self.account, st.SERVER, self.vault, name, expect=expect)
        except st.ConflictError:
            raise ConflictError(f"{name} changed in the cloud vault meanwhile") from None
        self._digests.pop(name, None)


class MemoryIO:
    """A vault in memory, for tests and dry runs."""

    def __init__(self, name: str = "cloud"):
        self.vault = name
        self.data: dict[str, bytes] = {}
        self.writer = ""  # who put() writes as: tests set it to a device id or "server", as the account store would
        self.by: dict[str, str] = {}
        self.book = RevBook()
        self.read: dict[str, str] = {}  # {item: digest as this side last read or wrote it}

    @staticmethod
    def _digest(data: bytes | None) -> str:
        return hashlib.sha256(data).hexdigest() if data is not None else ""

    def seen(self, name: str) -> str | None:
        return self.read.get(name)

    def _expect(self, name: str, expect: str | None) -> None:
        if expect is not None and self._digest(self.data.get(name)) != expect:
            raise ConflictError(f"{name} changed meanwhile")

    def list(self) -> dict[str, int]:
        return {k: len(v) + 40 for k, v in self.data.items()}

    def get(self, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]:
        out = {n: self.data[n] for n in names if n in self.data}
        self.read.update({n: self._digest(v) for n, v in out.items()})
        return out

    def put(self, name: str, value: bytes, expect: str | None = None) -> None:
        vault.check_name(name)
        if len(value) > vault.MAX_ITEM:
            raise vault.VaultError("item too large")
        self._expect(name, expect)
        self.data[name] = value
        self.by[name] = self.writer
        self.read[name] = self._digest(value)

    def delete(self, name: str, expect: str | None = None) -> None:
        self._expect(name, expect)
        self.data.pop(name, None)
        self.by.pop(name, None)
        self.read.pop(name, None)


# ---------------------------------------------------------------------------------------------------- values
def _check(name: str) -> str:
    vault.check_name(name)
    if len(name) > MAX_NAME or "~" in name:
        raise SyncError(f"bad sync item name {name!r}")
    return name


def is_part(name: str) -> bool:
    return "~" in name


def parts_of(name: str, listing: Iterable[str]) -> list[str]:
    prefix = name + "~"
    return [n for n in listing if n.startswith(prefix)]


def _inflate(data: bytes, limit: int = MAX_VALUE) -> bytes:
    """data unpacked, refused when it would open to more than limit bytes (it stops there: a zip bomb never gets
    further than limit + 1 bytes into memory)."""
    d = zlib.decompressobj()
    try:
        out = d.decompress(data, limit + 1)
    except zlib.error:
        raise SyncError("a sync item doesn't decompress") from None
    if len(out) > limit or d.unconsumed_tail:
        raise SyncError("a sync item is too large")
    return out


def _put(io: Any, name: str, data: bytes, expect: str | None) -> None:
    if expect is None:
        io.put(name, data)  # a VaultIO from before #1284 takes no expect
    else:
        io.put(name, data, expect=expect)


def _delete(io: Any, name: str, expect: str | None) -> None:
    if expect is None:
        io.delete(name)
    else:
        io.delete(name, expect=expect)


def _next_rev(book: RevBook, name: str, clock: Any = time.time) -> int:
    """Newer than any rev this side saw of the item, and from the clock, so an item deleted and written again by a
    side that never saw it still comes out newer than its old copies."""
    return max(book.get(name) + 1, int(clock() * 1000))


def write(io: VaultIO, name: str, value: bytes, listing: Iterable[str] | None = None) -> int:
    """Store value under name, split when needed. listing: the vault's item names, to find the parts of an older
    value that are no longer needed (they are deleted). Returns how many items were written. When this side read the
    item earlier in the pass, the head is written only if nobody changed it since (else ConflictError, and the old
    value and its parts stay as they were)."""
    _check(name)
    book = _book(io)
    rev = _next_rev(book, name)
    tag = rev.to_bytes(8, "big")
    expect = _digest(io, name)
    packed = zlib.compress(value, 6)
    old = parts_of(name, listing if listing is not None else io.list())
    if len(packed) + 1 + 8 <= CHUNK:
        _put(io, name, b"z" + tag + packed, expect)
        book.see(name, rev)
        book.save()
        for n in old:
            io.delete(n)
        return 1
    sha = hashlib.sha256(value).hexdigest()
    ver = sha[:12]
    pieces = [packed[i:i + CHUNK] for i in range(0, len(packed), CHUNK)]
    for i, piece in enumerate(pieces):
        io.put(f"{name}~{ver}.{i}", b"P" + piece)
    _put(io, name, b"c" + tag + json.dumps({"ver": ver, "n": len(pieces), "sha": sha, "size": len(value)}).encode(),
         expect)
    book.see(name, rev)
    book.save()
    for n in old:
        if not n.startswith(f"{name}~{ver}."):
            io.delete(n)
    return len(pieces) + 1


def _head(raw: bytes) -> tuple[bytes, int, bytes]:
    """(kind b"Z"/b"C", rev, body) of a head; rev 0 for a head written before revisions."""
    tag = raw[:1]
    if tag in (b"z", b"c"):
        if len(raw) < 9:
            raise SyncError("a sync item is cut off")
        return tag.upper(), int.from_bytes(raw[1:9], "big"), raw[9:]
    return tag, 0, raw[1:]


def read_many(io: VaultIO, names: list[str], sizes: dict[str, int] | None = None,
              limit: int = MAX_VALUE) -> dict[str, bytes]:
    """The values under names (missing ones, ones that don't check out and ones larger than limit are left out)."""
    limit = min(limit, MAX_VALUE)
    most_parts = limit // CHUNK + 2  # zlib never grows data by more than a few bytes per 16 KB
    heads = io.get(list(names), sizes)
    book = _book(io)
    out: dict[str, bytes] = {}
    want: dict[str, dict[str, Any]] = {}
    for name, raw in heads.items():
        try:
            tag, rev, body = _head(raw)
            if rev < book.get(name):
                # older than a copy this side already saw: the server handing back an old item (#1284)
                log.warning("sync: %s in the %s vault is older than one seen before (rev %d < %d); not used",
                            name, getattr(io, "vault", "?"), rev, book.get(name))
                continue
            book.see(name, rev)
            if tag == b"Z":
                out[name] = _inflate(body, limit)
            elif tag == b"C":
                head = json.loads(body)
                if not (isinstance(head, dict) and isinstance(head.get("n"), int) and 0 < head["n"] <= most_parts
                        and isinstance(head.get("ver"), str) and isinstance(head.get("sha"), str)
                        and isinstance(head.get("size"), int) and 0 <= head["size"] <= limit):
                    continue
                if not (head["ver"].isalnum() and len(head["ver"]) <= 64):
                    continue
                want[name] = head
        except (SyncError, ValueError, RecursionError):
            continue
    if want:
        part_names = [f"{n}~{h['ver']}.{i}" for n, h in want.items() for i in range(h["n"])]
        parts = io.get(part_names, sizes)
        for name, head in want.items():
            pieces = [parts.get(f"{name}~{head['ver']}.{i}") for i in range(head["n"])]
            if any(p is None or p[:1] != b"P" for p in pieces):
                continue
            try:
                value = _inflate(b"".join(p[1:] for p in pieces), limit)  # type: ignore[index]
            except SyncError:
                continue
            if hashlib.sha256(value).hexdigest() == head["sha"]:
                out[name] = value
    book.save()
    return out


def read(io: VaultIO, name: str, sizes: dict[str, int] | None = None, limit: int = MAX_VALUE) -> bytes | None:
    return read_many(io, [name], sizes, limit).get(name)


def remove(io: VaultIO, name: str, listing: Iterable[str] | None = None) -> None:
    """Delete a value and its parts. The head goes first, and only if nobody changed it since this side read it
    (ConflictError otherwise, and nothing is deleted): parts deleted before a refused head would break a newer value."""
    names = list(listing if listing is not None else io.list())
    if name in names:
        _delete(io, name, _digest(io, name))
    for n in parts_of(name, names):
        io.delete(n)


def write_json(io: VaultIO, name: str, value: Any, listing: Iterable[str] | None = None) -> int:
    return write(io, name, json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(),
                 listing)


def read_json(io: VaultIO, names: list[str], sizes: dict[str, int] | None = None,
              limit: int = MAX_VALUE) -> dict[str, Any]:
    out = {}
    for name, raw in read_many(io, names, sizes, limit).items():
        try:
            out[name] = json.loads(raw)
        except (ValueError, RecursionError):
            continue
    return out
