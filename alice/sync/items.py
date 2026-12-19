"""Values of any size as vault items, and the two ways to reach a vault (#1054 step 4).

A vault item holds at most vault.MAX_ITEM bytes and one answer of the account server at most a few megabytes, so a
value is compressed and, when it is still too large, split:

    <name>              b"Z" + zlib(value)                                     small value, one item
    <name>              b"C" + JSON {"ver", "n", "sha", "size"}                large value: the head
    <name>~<ver>.<i>    b"P" + part i of zlib(value)                           its parts, written before the head

ver is the start of the value's SHA-256, so a new value never overwrites the parts an older head still points at; the
old parts are deleted after the new head is in. A reader checks the SHA-256 of what it put together and refuses a
value that doesn't match (a head and parts of two different writes).

VaultIO is one vault as one side sees it: ClientIO for a device (through AccountClient), StoreIO for the server,
which opens the cloud vault with its own device keys straight from the account store.
"""

from __future__ import annotations

import hashlib
import json
import zlib
from collections.abc import Iterable
from typing import Any, Protocol

from alice.account import vault

CHUNK = 700 * 1024  # compressed bytes per part: sealed and in base64 it stays under the 1,000,000 characters the
#                     account API takes for one item (crypto.unb64), and so under vault.MAX_ITEM
MAX_VALUE = 64 * 1024 * 1024  # a value never opens to more than this (a broken or hostile item)
MAX_NAME = 160  # leaves room for "~<ver>.<i>" under vault.check_name's 200


class SyncError(Exception):
    pass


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

    def __init__(self, client: Any, name: str):
        self.client, self.vault = client, name
        self.by: dict[str, str] = {}  # {item: id of the device that last wrote it, "server", or "" when not told}

    def list(self) -> dict[str, int]:
        listed = self.client.list_items(self.vault)
        self.by = {k: str(v.get("by") or "") for k, v in listed.items()}
        return {k: int(v.get("size") or 0) for k, v in listed.items()}

    def get(self, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]:
        return self.client.get_items(self.vault, list(names), sizes) if names else {}

    def put(self, name: str, value: bytes) -> None:
        self.client.put(self.vault, name, value)

    def delete(self, name: str) -> None:
        self.client.delete(self.vault, name)


class StoreIO:
    """The cloud vault of one account as the server sees it: straight from the account store, opened with the
    server's own device keys (the server is a holder of the cloud vault, never of the devices vault)."""

    def __init__(self, store: Any, account: str, keys: Any, name: str = "cloud"):
        if not vault.may_hold(name, vault.SERVER_KIND):
            raise SyncError("the server never holds the devices vault")
        self.store, self.account, self.keys, self.vault = store, account, keys, name
        self._key: vault.VaultKey | None = None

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
        key = self.key()
        if any(vault.item_generation(b) != key.generation for b in stored.values() if len(b) >= 4):
            key = self.key(fresh=True)
        return {k: vault.open_item(key, self.account, k, b) for k, b in stored.items()}

    def put(self, name: str, value: bytes) -> None:
        from alice.account import store as st

        for attempt in (1, 2):
            key = self.key(fresh=attempt == 2)
            try:
                self.store.put_item(self.account, st.SERVER, self.vault, name,
                                    vault.seal_item(key, self.account, name, value))
                return
            except st.AccountError:
                if attempt == 2:
                    raise

    def delete(self, name: str) -> None:
        from alice.account import store as st

        self.store.delete_item(self.account, st.SERVER, self.vault, name)


class MemoryIO:
    """A vault in memory, for tests and dry runs."""

    def __init__(self, name: str = "cloud"):
        self.vault = name
        self.data: dict[str, bytes] = {}
        self.writer = ""  # who put() writes as: tests set it to a device id or "server", as the account store would
        self.by: dict[str, str] = {}

    def list(self) -> dict[str, int]:
        return {k: len(v) + 40 for k, v in self.data.items()}

    def get(self, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]:
        return {n: self.data[n] for n in names if n in self.data}

    def put(self, name: str, value: bytes) -> None:
        vault.check_name(name)
        if len(value) > vault.MAX_ITEM:
            raise vault.VaultError("item too large")
        self.data[name] = value
        self.by[name] = self.writer

    def delete(self, name: str) -> None:
        self.data.pop(name, None)
        self.by.pop(name, None)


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


def write(io: VaultIO, name: str, value: bytes, listing: Iterable[str] | None = None) -> int:
    """Store value under name, split when needed. listing: the vault's item names, to find the parts of an older
    value that are no longer needed (they are deleted). Returns how many items were written."""
    _check(name)
    packed = zlib.compress(value, 6)
    old = parts_of(name, listing if listing is not None else io.list())
    if len(packed) + 1 <= CHUNK:
        io.put(name, b"Z" + packed)
        for n in old:
            io.delete(n)
        return 1
    sha = hashlib.sha256(value).hexdigest()
    ver = sha[:12]
    pieces = [packed[i:i + CHUNK] for i in range(0, len(packed), CHUNK)]
    for i, piece in enumerate(pieces):
        io.put(f"{name}~{ver}.{i}", b"P" + piece)
    io.put(name, b"C" + json.dumps({"ver": ver, "n": len(pieces), "sha": sha, "size": len(value)}).encode())
    for n in old:
        if not n.startswith(f"{name}~{ver}."):
            io.delete(n)
    return len(pieces) + 1


def read_many(io: VaultIO, names: list[str], sizes: dict[str, int] | None = None,
              limit: int = MAX_VALUE) -> dict[str, bytes]:
    """The values under names (missing ones, ones that don't check out and ones larger than limit are left out)."""
    limit = min(limit, MAX_VALUE)
    most_parts = limit // CHUNK + 2  # zlib never grows data by more than a few bytes per 16 KB
    heads = io.get(list(names), sizes)
    out: dict[str, bytes] = {}
    want: dict[str, dict[str, Any]] = {}
    for name, raw in heads.items():
        tag, body = raw[:1], raw[1:]
        try:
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
        except (SyncError, ValueError):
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
    return out


def read(io: VaultIO, name: str, sizes: dict[str, int] | None = None, limit: int = MAX_VALUE) -> bytes | None:
    return read_many(io, [name], sizes, limit).get(name)


def remove(io: VaultIO, name: str, listing: Iterable[str] | None = None) -> None:
    """Delete a value and its parts."""
    names = list(listing if listing is not None else io.list())
    for n in parts_of(name, names):
        io.delete(n)
    if name in names:
        io.delete(name)


def write_json(io: VaultIO, name: str, value: Any, listing: Iterable[str] | None = None) -> int:
    return write(io, name, json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(),
                 listing)


def read_json(io: VaultIO, names: list[str], sizes: dict[str, int] | None = None,
              limit: int = MAX_VALUE) -> dict[str, Any]:
    out = {}
    for name, raw in read_many(io, names, sizes, limit).items():
        try:
            out[name] = json.loads(raw)
        except ValueError:
            continue
    return out
