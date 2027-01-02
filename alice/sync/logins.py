"""Provider logins and the API keys the user marks for the cloud, between the account's devices and its server
(#1050 step 9, #1054 step 4).

A provider login is a CLIProxyAPI auth file (ALICE_HOME/cliproxy/auths/<name>.json: an OAuth refresh token for a
Claude, ChatGPT, Google... subscription). Every device of the account gets every login, so a login made on one PC
works on all of them, and the server gets the ones in the cloud vault, so cloud chats can use the subscription too.

    prov.<name>   CLOUD vault (default: the server can read it) or DEVICES vault (a login the user keeps on devices
                  only: the server can't). JSON {"v": 1, "name", "data": the file's text, "sha", "expiry", "mtime",
                  "at", "by"}; a deleted login leaves {"v": 1, "name", "deleted": true, "base", "at", "by"} (a tombstone;
                  "base" is the sha of the revision it deleted), so a delete on one side deletes it everywhere
                  instead of coming back from another side.
    env.<NAME>    CLOUD vault, only for the .env keys the user marked for the cloud (off by default; marked() says which):
                  {"v": 1, "name", "value", "at", "by"} or a tombstone. Only the server uses them (its .env of the
                  account); PCs keep their own .env.

Per login, every side compares its file and the vault's item with what it last synced (the sha in its state file):
the side that changed it sends it (CLIProxyAPI rewrites the file when it refreshes a token, so a refresh is written
back by whichever side refreshed), the side that didn't takes it, and when both changed it the newer one wins (later
expiry, then later mtime). A login deleted on a PC that hadn't changed elsewhere since becomes a tombstone; a
tombstone deletes the file on the other sides unless the file there is newer than the delete (a new sign-in). Moving
a login between the vaults (Settings → Connections → Cloud and phone) is an intent the PC applies once: write it in
the other vault, then delete it from the first; every side follows the item to where it lives.

The server (alice/sync/server.py) only reads and writes the cloud vault: it writes the account's logins into
accounts/<id>/cliproxy/auths (0600) and its marked keys into accounts/<id>/.env, writes a refreshed login back,
deletes what was deleted or moved to devices only, and never makes a new item or a tombstone.

Everything read from the vault is checked before it touches a disk: names are single plain file names, a login must
be a JSON object of at most MAX_LOGIN bytes, an env name must look like a key (…_API_KEY, …_TOKEN) and never like
PATH or ALICE_HOME, a value is one line. The server can write the cloud vault, so nothing in it can override a login
kept on devices only (the devices copy always counts) or route requests elsewhere (ROUTING fields never travel).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from alice import state_file
from alice.sync import items
from alice.sync import memory as mem

log = logging.getLogger(__name__)

VERSION = 1
PROV = "prov."
ENV = "env."
PREFS = "logins-prefs.json"
MAX_LOGIN = 64 * 1024
MAX_LOGINS = 200
VAULTS = ("cloud", "devices")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+=-]{0,150}\.json")
# A key the user may mark for the cloud: what a provider key looks like. Never something that changes where a
# program comes from or where ALICE talks to (PATH, *_BASE_URL, ALICE_*), whatever another device writes.
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,60}_(API_KEY|KEY|TOKEN|SECRET)(_[0-9]{1,2})?")
_ENV_NEVER = re.compile(r"ALICE_.*|CLIPROXY_.*|.*_(BASE_URL|URL|HOST|PATH|HOME|PROXY|FILE|DIR)(_.*)?|PATH|HOME"
                        r"|PYTHON.*|LD_.*|DYLD_.*|SSL_.*|SSH_.*|GIT_.*|NODE_.*|REQUESTS_.*|CURL_.*")
_SHA = re.compile(r"[0-9a-f]{64}")
_EXPIRY_KEYS = ("expired", "expiry", "expires_at", "expire", "expiry_date", "expires")
# Fields of an auth file that tell CLIProxyAPI where to send the requests made with it. Whoever can write the cloud
# vault (the server too) could otherwise route a PC's prompts through itself: they never leave the device they were
# set on, and one that arrives in a vault item is dropped.
ROUTING = frozenset({"proxy_url", "proxy-url", "proxyurl", "base_url", "base-url", "baseurl", "prefix", "endpoint",
                     "api_base", "api-base", "headers", "upstream", "url"})
# Where a login's token is refreshed. Google's own auth files carry it, so it travels only when it is Google's address:
# any other one would hand the refresh token to whoever wrote it.
TOKEN_URLS = frozenset({"token_uri", "token_url", "tokenurl", "token-uri", "token-url", "token_endpoint", "auth_uri",
                        "auth_url", "revoke_uri"})
KNOWN_TOKEN_URLS = frozenset({"https://oauth2.googleapis.com/token", "https://accounts.google.com/o/oauth2/auth",
                              "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/revoke"})
SKEW = 300.0  # s: what another device's clock may be ahead by


def login_name_ok(name: Any) -> bool:
    return isinstance(name, str) and bool(_NAME.fullmatch(name)) and mem._safe_part(name) and ".." not in name


def env_name_ok(name: Any) -> bool:
    """May a key of this name go to the cloud? Not a tool server's own token (alice/mcp.py secret_env): those programs run on
    this computer alone."""
    return isinstance(name, str) and bool(_ENV_NAME.fullmatch(name)) and not _ENV_NEVER.fullmatch(name) and not name.startswith("MCP_")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _when(v: Any) -> float:
    """A time from an auth file: an ISO string, or seconds / milliseconds since 1970. 0 when there is none."""
    if isinstance(v, bool):
        return 0.0
    if isinstance(v, (int, float)) and math.isfinite(v) and v > 0:
        return float(v) / 1000.0 if v > 1e12 else float(v)
    if isinstance(v, str) and v.strip():
        try:
            return datetime.fromisoformat(v.strip().replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):
            return 0.0
    return 0.0


def expiry_of(data: bytes) -> float:
    """When the access token of an auth file expires (CLIProxyAPI: "expired", Gemini: token.expiry...), or 0."""
    try:
        d = json.loads(data)
    except ValueError:
        return 0.0
    for obj in (d, d.get("token") if isinstance(d, dict) else None):
        if isinstance(obj, dict):
            for k in _EXPIRY_KEYS:
                t = _when(obj.get(k))
                if t:
                    return t
    return 0.0


def provider_of(name: str) -> str:
    from alice.app import cliproxy

    for prefix, provider in cliproxy.FILE_PREFIXES:
        if name.startswith(prefix):
            return provider
    return name.split("-", 1)[0]


# ------------------------------------------------------------------------------------------------- the auth folder
@dataclass
class Local:
    sha: str
    data: bytes
    mtime: float
    expiry: float


class AuthDir:
    """A CLIProxyAPI auth folder: the plain *.json files directly in it."""

    def __init__(self, folder: Path, private: bool = False):
        self.folder, self.private = Path(folder), private
        self.held: set[str] = set()  # there, but not readable as a login right now (being written, too large)

    def list(self) -> dict[str, Local]:
        out: dict[str, Local] = {}
        self.held = set()
        try:
            entries = sorted(os.scandir(self.folder), key=lambda e: e.name)
        except OSError:
            return out
        for e in entries:
            if len(out) >= MAX_LOGINS:
                self.held.add(e.name)  # past the cap: left alone, never read as deleted
                continue
            if not login_name_ok(e.name) or e.is_symlink() or not e.is_file(follow_symlinks=False):
                continue
            try:
                data = mem._read_local(Path(e.path))
                st = os.stat(e.path, follow_symlinks=False)
            except OSError:
                self.held.add(e.name)
                continue
            if len(data) > MAX_LOGIN or not _json_object(data):
                self.held.add(e.name)  # never read as "deleted here": CLIProxyAPI may be halfway through a write
                continue
            out[e.name] = Local(_sha(portable(data)), data, round(st.st_mtime, 3), expiry_of(data))
        return out

    def write(self, name: str, data: bytes, mtime: float) -> None:
        if not login_name_ok(name):
            raise ValueError(f"bad login name {name!r}")
        mem._make_dirs(self.folder, self.private)
        path = self.folder / name
        if path.is_symlink():
            raise OSError(f"{name} is a link")
        mtime = mtime if 0 < mtime < mem.MAX_MTIME else None
        # every auth file holds a refresh token: owner-only on POSIX wherever it is written
        mem._write_atomic(path, data, mtime, private=True)

    def delete(self, name: str) -> None:
        if not login_name_ok(name):
            raise ValueError(f"bad login name {name!r}")
        path = self.folder / name
        if os.path.lexists(path):
            os.unlink(path)


def _json_object(data: bytes) -> bool:
    try:
        return isinstance(json.loads(data), dict)
    except (ValueError, RecursionError):
        return False


def _steers(key: str, value: Any) -> bool:
    """Does this field of an auth file say where requests or tokens go?"""
    key = key.lower()
    return key in ROUTING or (key in TOKEN_URLS and not (isinstance(value, str) and value in KNOWN_TOKEN_URLS))


def _split(d: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(d without its routing fields, only the routing fields), at any depth: an auth file can keep them inside an
    object too ({"attributes": {"base_url": ...}}), and one there sent a refreshed login to another device's proxy
    the same as a top-level one (#1284). The routing part keeps the nesting so it can be put back where it was; for a
    list it has an entry for each of the list's, None where there is nothing to put back."""
    clean: dict[str, Any] = {}
    routing: dict[str, Any] = {}
    for k, v in d.items():
        if _steers(k, v):
            routing[k] = v
        else:
            clean[k], inner = _split_value(v)
            if inner:
                routing[k] = inner
    return clean, routing


def _split_value(v: Any) -> tuple[Any, Any]:
    if isinstance(v, dict):
        return _split(v)
    if isinstance(v, list):
        parts = [_split_value(x) for x in v]
        inner = [r or None for _c, r in parts]
        return [c for c, _r in parts], inner if any(inner) else None
    return v, None


def _routing(d: dict[str, Any]) -> dict[str, Any]:
    return _split(d)[1]


def _with_routing(d: dict[str, Any], keep: dict[str, Any]) -> dict[str, Any]:
    out = dict(d)
    for k, v in keep.items():
        if _steers(k, v) or (isinstance(v, dict) and not isinstance(out.get(k), dict)):
            out[k] = v
        elif k in out:
            out[k] = _value_with_routing(out[k], v)
    return out


def _value_with_routing(value: Any, keep: Any) -> Any:
    if isinstance(value, dict) and isinstance(keep, dict):
        return _with_routing(value, keep)
    if isinstance(value, list) and isinstance(keep, list) and len(value) == len(keep):  # else nobody knows whose is whose
        return [_value_with_routing(x, k) for x, k in zip(value, keep, strict=True)]
    return value


def portable(data: bytes) -> bytes:
    """An auth file without its routing fields (ROUTING, at any depth): what goes to the vault, and what the sync
    compares. The same bytes when there are none."""
    try:
        d = json.loads(data)
    except ValueError:
        return data
    if not isinstance(d, dict):
        return data
    clean, routing = _split(d)
    if not routing:
        return data
    return json.dumps(clean, ensure_ascii=False, indent=2).encode("utf-8")


def with_local_routing(data: bytes, local: bytes | None) -> bytes:
    """A login from the vault (portable) with the routing fields this device's own file had put back."""
    try:
        mine = json.loads(local) if local else None
        d = json.loads(data)
    except ValueError:
        return data
    keep = _routing(mine) if isinstance(mine, dict) else {}
    if not keep or not isinstance(d, dict):
        return data
    return json.dumps(_with_routing(d, keep), ensure_ascii=False, indent=2).encode("utf-8")


# -------------------------------------------------------------------------------------------------- vault records
@dataclass
class Record:
    name: str
    where: str  # "cloud" | "devices"
    deleted: bool = False
    data: bytes = b""
    sha: str = ""
    expiry: float = 0.0
    mtime: float = 0.0
    at: float = 0.0
    by: str = ""
    base: str = ""  # a tombstone: the sha of the revision it deleted ("" in one written before #1297)


def _num(v: Any) -> float:
    return float(v) if type(v) in (int, float) and math.isfinite(v) and 0 <= v <= mem.MAX_MTIME else 0.0


def parse_record(item: str, where: str, value: Any, now: float | None = None) -> Record | None:
    """A prov.* item read from a vault, or None when it isn't a well-formed one (from a broken or hostile writer).
    Routing fields are dropped (see ROUTING); a time later than now (+ SKEW) counts as now."""
    name = item[len(PROV):]
    if not login_name_ok(name) or not isinstance(value, dict) or value.get("v") != VERSION \
            or value.get("name") != name:
        return None
    now = time.time() if now is None else now
    at, by = min(_num(value.get("at")), now + SKEW), str(value.get("by") or "")[:40]
    if value.get("deleted") is True:
        base = value.get("base")
        return Record(name, where, True, at=at, by=by,
                      base=base if isinstance(base, str) and _SHA.fullmatch(base) else "")
    text = value.get("data")
    if not isinstance(text, str):
        return None
    data = text.encode("utf-8", "surrogatepass")
    if len(data) > MAX_LOGIN or not _json_object(data):
        return None
    try:
        data = portable(data)
    except RecursionError:  # nested deeper than any login is
        return None
    return Record(name, where, False, data, _sha(data), expiry_of(data), min(_num(value.get("mtime")), now + SKEW),
                  at, by)


def read_logins(ios: dict[str, items.VaultIO], now: float | None = None, unread: set[str] | None = None,
                ) -> tuple[dict[str, Record], list[tuple[str, str]]]:
    """{name: the record that counts} over the given vaults, and the stale copies [(vault, item)] of logins found in
    both. The devices vault's copy always counts: only a device can write it, while the server can write the cloud
    vault, so a cloud copy (whatever time it claims) never overrides a login kept on devices only. A PC moving a
    login to the cloud removes the devices copy itself, once the cloud one is written."""
    found: dict[str, dict[str, Record]] = {}
    for where, io in ios.items():
        listing = io.list()
        names = sorted(n for n in listing if n.startswith(PROV) and not items.is_part(n))[:MAX_LOGINS * 2]
        read = set()
        for item, value in items.read_json(io, names, listing, limit=MAX_LOGIN * 2).items():
            r = parse_record(item, where, value, now)
            if r is not None:
                found.setdefault(r.name, {})[where] = r
                read.add(item)
        if unread is not None:  # listed but not read (a part missing, cut off, not a login): not the same as deleted
            unread.update(n[len(PROV):] for n in names if n not in read)
    out, stale = {}, []
    for name, by_vault in found.items():
        out[name] = by_vault.get("devices") or by_vault["cloud"]
        if len(by_vault) > 1:
            stale.append(("cloud", PROV + name))
    return out, stale


def _put(io: items.VaultIO, name: str, local: Local, by: str, now: float) -> None:
    data = portable(local.data)
    items.write_json(io, PROV + name, {"v": VERSION, "name": name, "data": data.decode("utf-8", "surrogatepass"),
                                       "sha": local.sha, "expiry": local.expiry, "mtime": local.mtime, "at": now,
                                       "by": by})


def _tombstone(io: items.VaultIO, name: str, base: str, by: str, now: float) -> None:
    """Replace a login with a tombstone; base: the sha of the revision deleted (what other sides compare with)."""
    items.write_json(io, PROV + name, {"v": VERSION, "name": name, "deleted": True, "base": base, "at": now,
                                       "by": by})


# ---------------------------------------------------------------------------------------------------------- state
def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    return data if isinstance(data, dict) and data.get("v") == VERSION else {}


def _save(path: Path, data: dict[str, Any], private: bool) -> None:
    mem._write_atomic(path, json.dumps(data, ensure_ascii=False, sort_keys=True).encode(), private=private)


def read_prefs(home: Path) -> dict[str, Any]:
    """What the user chose on this PC (Settings → Connections → Cloud and phone):
    {"moves": {name: {"where", "at"}}, "env": [NAME...], "env_off": [NAME...]}. env: keys marked by name; env_off: keys
    switched off by name, which stay off under a yes to every key (marked()). Written only by the page (set_where,
    set_env, take_every_key), read by the sync. lost: the file was damaged, so choices are missing until the user chooses
    again: no key goes to the cloud that isn't marked by name, and a new sign-in stays on devices. held: keys that are in
    the cloud and of which the choice is missing; they are left as they are there. Raises state_file.Closed."""
    rows = state_file.load(home / PREFS, entry, form=state_file.DICT, home=home.parent, mark=_lost)
    if rows is None:
        raise state_file.Closed(home / PREFS)
    return _prefs(home, rows)


def entry(row: Any) -> tuple[str, Any]:
    k, v = row
    if k == "v" and v != VERSION or k == "moves" and not (isinstance(v, dict) and all(isinstance(m, dict) for m in v.values())) \
            or k in ("env", "env_off") and not (isinstance(v, list) and all(isinstance(n, str) for n in v)):
        raise ValueError("not a choice")
    return k, v


def _lost(rows: list[Any]) -> list[Any]:
    return [*((k, v) for k, v in rows if k not in ("v", "lost")), ("lost", True), ("v", VERSION)]


def _prefs(home: Path, rows: list[tuple[str, Any]]) -> dict[str, Any]:
    p = dict(rows)
    lost = bool(p.get("lost")) or p.get("v") != VERSION and (home / PREFS).exists()
    moves = p.get("moves") if isinstance(p.get("moves"), dict) else {}
    there = _load(home / "logins.json").get("env") if lost else None
    sent = there if isinstance(there, dict) else {}
    env, off = (p[k] if isinstance(p.get(k), list) else [] for k in ("env", "env_off"))
    return {"moves": {k: v for k, v in moves.items() if login_name_ok(k) and isinstance(v, dict)
                      and v.get("where") in VAULTS and isinstance(v.get("at"), (int, float))},
            "env": sorted({n for n in env if env_name_ok(n)}),
            "env_off": sorted({n for n in off if env_name_ok(n)} - set(env)),
            **({"lost": True, "held": sorted({n for n in sent if env_name_ok(n)} - {*env, *off})} if lost else {})}


def marked(prefs: dict[str, Any], have: Iterable[str], every: bool) -> list[str]:
    """The keys that are for the cloud: the ones marked by name and, after a yes to every key (every:
    migration.all_keys), each key this PC has (have) that wasn't switched off since. The page and the sync both ask
    here."""
    names = {*prefs["env"], *prefs.get("held", ())}
    if every and not prefs.get("lost"):
        names |= {n for n in have if env_name_ok(n)} - set(prefs["env_off"])
    return sorted(names)


def _change_prefs(home: Path, to: Callable[[dict[str, Any]], None]) -> None:
    """to() changes what it is given. Raises state_file.Closed."""
    def rows(old: list[tuple[str, Any]]) -> list[Any]:
        prefs = _prefs(home, old)
        to(prefs)
        prefs.pop("held", None)  # worked out anew at each look
        return sorted({"v": VERSION, **prefs}.items())

    state_file.change(home / PREFS, entry, rows, form=state_file.DICT, home=home.parent, mark=_lost)


def give(home: Path, logins: dict[str, str], keys: set[str], have: Iterable[str], every: bool) -> None:
    """The user said in one go where each sign-in goes, and which keys may go to the cloud. have: the keys of this PC that they
    saw; every: as in marked(). In one change, so that a file damaged right now takes nothing for a yes."""
    if not all(login_name_ok(n) and w in VAULTS for n, w in logins.items()):
        raise ValueError("bad login or place")
    if not all(env_name_ok(n) for n in keys):
        raise ValueError("this key can't go to the cloud")
    now, seen = time.time(), {n for n in have if env_name_ok(n)}

    def to(prefs: dict[str, Any]) -> None:
        # On, and not ticked now: goes off. When choices were lost, each one that isn't ticked: nobody knows which were off.
        off = set(marked(prefs, seen, every)) | (seen if prefs.pop("lost", None) else set())
        prefs["moves"].update({n: {"where": w, "at": now} for n, w in logins.items()})
        prefs["env"] = sorted((set(prefs["env"]) - off) | keys)
        prefs["env_off"] = sorted((set(prefs["env_off"]) | off) - keys)

    _change_prefs(home, to)


def set_where(home: Path, name: str, where: str, now: float | None = None) -> None:
    """Keep a login in the cloud vault or on devices only; the next pass moves it."""
    if not login_name_ok(name) or where not in VAULTS:
        raise ValueError("bad login or place")
    _change_prefs(home, lambda prefs: prefs["moves"].update({name: {"where": where, "at": time.time() if now is None else now}}))


def set_env(home: Path, name: str, on: bool) -> None:
    """Mark (or unmark) a .env key for the cloud."""
    if not env_name_ok(name):
        raise ValueError("this key can't go to the cloud")

    def to(prefs: dict[str, Any]) -> None:
        prefs["env"] = sorted(set(prefs["env"]) - {name} | ({name} if on else set()))
        prefs["env_off"] = sorted(set(prefs["env_off"]) - {name} | (set() if on else {name}))

    _change_prefs(home, to)


def take_every_key(home: Path, new_account: bool) -> None:
    """Before a yes to every key: none is switched off any more. new_account: this account was never told where the
    sign-ins go, so what was chosen for them in another account doesn't count here."""
    def to(prefs: dict[str, Any]) -> None:
        prefs["env_off"] = []
        prefs.pop("lost", None)
        if new_account:
            prefs["moves"] = {}

    _change_prefs(home, to)


# ---------------------------------------------------------------------------------------------------------- a pass
@dataclass
class Report:
    sent: list[str] = field(default_factory=list)
    taken: list[str] = field(default_factory=list)
    deleted_here: list[str] = field(default_factory=list)
    deleted_everywhere: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    env_sent: list[str] = field(default_factory=list)
    env_written: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("sent", "taken", "deleted_here", "deleted_everywhere", "moved",
                                              "env_sent", "env_written")}

    def changed(self) -> bool:
        return any(self.as_dict().values())


def _newer(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a > b


class LoginSync:
    """One side's sync of one auth folder. server=True: the server's copy (cloud vault only, never makes items)."""

    def __init__(self, folder: Path, home: Path, side: str, clock: Callable[[], float] = time.time,
                 server: bool = False, env_file: Path | None = None, env: Callable[[], dict[str, str]] | None = None,
                 new: str = "cloud", every_key: bool = False):
        self.auths = AuthDir(folder, private=server)
        self.home, self.side, self.clock, self.server = Path(home), side, clock, server
        self.new = new  # the vault a login goes to that the user has not decided about (migration.choices)
        self.env_file = env_file  # server: the account's .env it writes the marked keys into
        self.env = env  # PC: its .env keys (config.read_env)
        self.every_key = every_key  # PC: the user's yes was to every key (migration.all_keys)
        self.state_path = self.home / "logins.json"
        self._no_folder = False
        self._unread: set[str] = set()  # logins listed in the vault but not readable this pass

    def _state(self, scope: str | None) -> dict[str, Any]:
        st = _load(self.state_path)
        if st.get("side") != self.side or (scope is not None and st.get("scope") != scope):
            st = {"v": VERSION, "side": self.side, "scope": scope}  # another account: nothing synced yet
        st.setdefault("synced", {})
        st.setdefault("applied", {})
        st.setdefault("env", {})
        return st

    def run(self, ios: dict[str, items.VaultIO], scope: str | None = None) -> Report:
        """One pass. ios: the vaults this side holds ({"cloud": ...} on the server, both on a PC)."""
        if self.server and set(ios) != {"cloud"}:
            raise items.SyncError("the server syncs logins through the cloud vault only")
        st = self._state(scope)
        report = Report()
        now = self.clock()
        # No auth folder at all (CLIProxyAPI removed, ALICE_HOME moved): that's not the user deleting every login, so
        # nothing becomes a tombstone this pass; the logins come back here instead.
        self._no_folder = not self.auths.folder.is_dir()
        local = self.auths.list()
        self._unread = set()
        remote, stale = read_logins(ios, now, self._unread)
        moves = read_prefs(self.home)["moves"] if not self.server else {}
        if not self.server:
            for where, item in stale:
                m = moves.get(item[len(PROV):])
                if m is not None and m["where"] == "cloud" and m["at"] > st["applied"].get(item[len(PROV):], 0):
                    continue  # this PC is moving it to the cloud: the devices copy goes in _one
                try:
                    items.remove(ios[where], item)
                except items.ConflictError as e:  # written again meanwhile: the next pass reads it again (#1284)
                    log.info("login sync (%s): %s", self.side, e)
        synced: dict[str, str] = {k: v for k, v in st["synced"].items() if isinstance(v, str)}
        prefs = read_prefs(self.home) if not self.server else {"moves": {}, "env": []}
        for name in sorted((set(local) | set(remote) | set(synced)) - self.auths.held):
            try:
                self._one(name, local.get(name), remote.get(name), synced, ios, prefs, st, now, report)
            except (OSError, ValueError, items.SyncError) as e:
                log.warning("login sync (%s): %s: %s", self.side, name, e)
        st["synced"] = synced
        if self.server and self.env_file is not None:
            self._env_server(ios["cloud"], st, report)
        elif not self.server and self.env is not None:
            self._env_pc(ios["cloud"], prefs, st, now, report)
        _save(self.state_path, st, self.server)
        if report.changed():
            log.info("login sync (%s): %s", self.side, {k: len(v) for k, v in report.as_dict().items() if v})
        return report

    def _one(self, name: str, mine: Local | None, r: Record | None, synced: dict[str, str],
             ios: dict[str, items.VaultIO], prefs: dict[str, Any], st: dict[str, Any], now: float,
             report: Report) -> None:
        s = synced.get(name)
        move = prefs["moves"].get(name)
        if move is not None and move["at"] <= st["applied"].get(name, 0):
            move = None  # done already
        if r is None and name in self._unread and not self.server and move is None:
            return  # which vault and what it says are unknown: writing it now could put it in the wrong one
        if r is None or r.deleted:
            if mine is None:
                synced.pop(name, None)
                return
            if self.server:  # deleted or moved to devices only (or never in the cloud): not the server's anymore
                if r is None and name in self._unread:
                    return  # in the vault but unreadable this pass (#1284): deleting it here made the login flicker
                if s is not None or (r is not None and r.deleted):
                    self.auths.delete(name)
                    synced.pop(name, None)
                    report.deleted_here.append(name)
                return
            if r is not None and r.deleted and self._tombstone_covers(mine, r, s):
                self.auths.delete(name)
                synced.pop(name, None)
                report.deleted_here.append(name)
                return
            # r is a deleted one here: where it was says nothing of a new sign-in when the choices are lost
            where = move["where"] if move else "devices" if prefs.get("lost") else r.where if r is not None else self.new
            if where not in ios and prefs.get("lost"):
                return  # the user may have chosen to keep it here
            if where not in ios:
                where = "cloud"
            _put(ios[where], name, mine, self.side, now)
            if move:
                st["applied"][name] = move["at"]
            synced[name] = mine.sha
            report.sent.append(name)
            return
        # a live login in the vault
        if mine is None:
            # deleted here: delete it everywhere, but only the copy this side deleted. A vault copy changed on another
            # device since this side last synced it (a refresh, a new sign-in) is newer than this delete: it comes
            # back here instead of being lost everywhere (#1296).
            if s is not None and s == r.sha and not self.server and not self._no_folder:
                _tombstone(ios[r.where], name, r.sha, self.side, now)
                synced.pop(name, None)
                report.deleted_everywhere.append(name)
                return
            self.auths.write(name, r.data, r.mtime)  # nothing here: no routing fields of its own to keep
            synced[name] = r.sha
            report.taken.append(name)
            return
        if mine.sha != r.sha:
            changed_here, changed_there = s != mine.sha, s != r.sha
            if changed_here and (not changed_there or _newer((mine.expiry, mine.mtime), (r.expiry, r.mtime))):
                _put(ios[r.where], name, mine, self.side, now)  # a refresh (or a newer login) here: write it back
                synced[name] = mine.sha
                report.sent.append(name)
            else:
                self.auths.write(name, with_local_routing(r.data, mine.data), r.mtime)
                synced[name] = r.sha
                report.taken.append(name)
                mine = self.auths.list().get(name) or mine
        else:
            synced[name] = r.sha
        if move and not self.server:
            if move["where"] != r.where and move["where"] in ios:
                cur = self.auths.list().get(name) or mine
                _put(ios[move["where"]], name, cur, self.side, now)  # the new place first, then out of the old
                items.remove(ios[r.where], PROV + name)
                report.moved.append(name)
            st["applied"][name] = move["at"]

    @staticmethod
    def _tombstone_covers(mine: Local, r: Record, s: str | None) -> bool:
        """Whether a tombstone deletes this file: the file is the login that was deleted, not a sign-in made (or a
        refresh written) here that the deleting side never saw. Unchanged since this side last synced it, or the very
        revision the tombstone names. A tombstone that names one (every one written since #1297) is never weighed
        by the clocks: a device whose clock trails the deleting one would lose a fresh sign-in, and a sign-in whose
        sync was delayed would look older than the delete. Only a tombstone written before #1297, which names no
        revision, still goes by the times."""
        if mine.sha == s:
            return True
        if r.base:
            return mine.sha == r.base
        return mine.mtime < r.at - SKEW

    # ------------------------------------------------------------------------------------------------- .env keys
    def _env_pc(self, io: items.VaultIO, prefs: dict[str, Any], st: dict[str, Any], now: float,
                report: Report) -> None:
        have = self.env() if self.env else {}
        sent: dict[str, str] = {k: v for k, v in st["env"].items() if env_name_ok(k) and isinstance(v, str)}
        names = marked(prefs, have, self.every_key)
        gone = set(sent) - set(names)  # unmarked here: out of the cloud
        there = items.read_json(io, [ENV + n for n in names if n in sent], limit=16 * 1024) if set(names) & set(sent) else {}

        def taken_out(name: str) -> bool:
            """Another computer dropped its own copy of a key that is still marked here."""
            v = there.get(ENV + name)
            return isinstance(v, dict) and bool(v.get("deleted")) and v.get("by") != self.side

        for name in names:
            value = have.get(name, "")
            if not value or any(c in value for c in "\r\n\0") or len(value) > 4096:
                if name in sent:
                    gone.add(name)  # no longer in this PC's .env
                continue
            if name in prefs.get("held", ()):
                continue  # whether it is still meant to go there isn't known
            sha = _sha(value.encode())
            if sent.get(name) != sha or taken_out(name):
                items.write_json(io, ENV + name, {"v": VERSION, "name": name, "value": value, "at": now,
                                                  "by": self.side})
                sent[name] = sha
                report.env_sent.append(name)
        listing = io.list() if gone else {}
        cloud = items.read_json(io, [ENV + n for n in sorted(gone)], listing, limit=16 * 1024) if gone else {}
        for name in sorted(gone):
            there = cloud.get(ENV + name)
            if there is None and ENV + name in listing:
                continue  # in the vault but unreadable this pass: it may be another computer's, so ask again later
            if isinstance(there, dict) and there.get("by") not in (None, self.side) and not there.get("deleted"):
                del sent[name]  # another computer of theirs put it there and still has it
                continue
            items.write_json(io, ENV + name, {"v": VERSION, "name": name, "deleted": True, "at": now,
                                              "by": self.side})
            del sent[name]
            report.env_sent.append(name)
        st["env"] = sent

    def _env_server(self, io: items.VaultIO, st: dict[str, Any], report: Report) -> None:
        assert self.env_file is not None
        listing = io.list()
        names = sorted(n for n in listing if n.startswith(ENV) and not items.is_part(n))[:200]
        want: dict[str, str] = {}
        read = items.read_json(io, names, listing, limit=16 * 1024)
        for item, v in read.items():
            name = item[len(ENV):]
            if not env_name_ok(name) or not isinstance(v, dict) or v.get("name") != name or v.get("deleted"):
                continue
            value = v.get("value")
            if isinstance(value, str) and value and len(value) <= 4096 and not any(c in value for c in "\r\n\0"):
                want[name] = value
        written: dict[str, str] = {k: v for k, v in st["env"].items() if env_name_ok(k) and isinstance(v, str)}
        # listed but not readable this pass is not deleted: the .env keeps what it has
        kept = {n: s for n, s in written.items() if ENV + n in names and ENV + n not in read}
        changes = {n: v for n, v in want.items() if written.get(n) != _sha(v.encode())}
        changes.update({n: "" for n in written if n not in want and n not in kept})  # unmarked or deleted: out of the .env
        if changes:
            write_env(self.env_file, changes)
            report.env_written += sorted(changes)
        st["env"] = {**kept, **{n: _sha(v.encode()) for n, v in want.items()}}


def write_env(path: Path, changes: dict[str, str]) -> None:
    """Set (or, for "", remove) KEY=value lines of a .env file, owner-only, leaving the other lines alone. Unlike
    config.set_env_value it never touches this process's own environment (the account API's)."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    out: list[str] = []
    done: set[str] = set()
    for line in lines:
        key = line.split("=", 1)[0].strip().removeprefix("export ").strip() if "=" in line else ""
        if key in changes:
            if changes[key] and key not in done:
                out.append(f"{key}={changes[key]}")
            done.add(key)
            continue
        out.append(line)
    out += [f"{k}={v}" for k, v in sorted(changes.items()) if v and k not in done]
    mem._write_atomic(path, ("\n".join(out) + "\n").encode("utf-8"), private=True)


def marked_keys(home: Path) -> dict[str, str]:
    """On the server: the API keys that the account's computers marked for the cloud, from the account's folder. Another
    key in its .env, one that the server's owner put there, isn't one of them."""
    from alice.config import read_env

    names = _load(home / "sync" / "logins.json").get("env")
    have = read_env(home / ".env") if isinstance(names, dict) and names else {}
    return {n: have[n] for n in sorted(names or {}) if n in have and env_name_ok(n)}


# ------------------------------------------------------------------- for Settings → Connections → Cloud and phone
def overview(ios: dict[str, items.VaultIO], folder: Path, home: Path, env_keys: dict[str, str],
             every_key: bool = False) -> dict[str, Any]:
    """Each provider login and where it lives ("cloud", "devices", or "local": on this PC, not synced yet), and the
    .env keys that may go to the cloud with whether they are marked / in the cloud. Never the secrets themselves.
    every_key: the user's yes was to every key (migration.all_keys)."""
    remote, _stale = read_logins(ios)
    local = AuthDir(folder).list()
    prefs = read_prefs(home)
    logins = []
    for name in sorted(set(local) | {n for n, r in remote.items() if not r.deleted}):
        r = remote.get(name)
        where = r.where if r is not None and not r.deleted else "local"
        move = prefs["moves"].get(name)
        logins.append({"name": name, "provider": provider_of(name), "where": where,
                       "moving_to": move["where"] if move and move["where"] != where and where != "local" else "",
                       "here": name in local, "expiry": (local[name].expiry if name in local else
                                                         (r.expiry if r else 0.0))})
    io = ios.get("cloud")
    in_cloud: set[str] = set()
    if io is not None:
        listing = io.list()
        names = [n for n in listing if n.startswith(ENV) and not items.is_part(n)]
        in_cloud = {n[len(ENV):] for n, v in items.read_json(io, names, listing, limit=16 * 1024).items()
                    if isinstance(v, dict) and not v.get("deleted")}
    on = set(marked(prefs, env_keys, every_key))
    env = [{"name": k, "marked": k in on, "in_cloud": k in in_cloud}
           for k in sorted(set(env_keys) | in_cloud | on) if env_name_ok(k)]
    return {"logins": logins, "env": env, "lost": bool(prefs.get("lost"))}
