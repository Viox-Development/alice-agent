"""Google connections (Gmail accounts, Calendar, Drive and Docs) for cloud chats (#1054): a computer sends the ones the
user switched on to the account's CLOUD vault, and the server gives them to the account's core.

    conn.<name>   CLOUD vault. {"v": 1, "name", "refresh_token", "client_id", "client_secret", "scope", "email", "at",
                  "by"}, or {"v": 1, "name", "deleted": true, "at", "by"} once it was switched off or disconnected.

One way only, computer to cloud:

* Off by default, one switch per connection (Settings → Connections → Cloud and phone). A yes to every API key says
  nothing about them, and a switch counts for the account it was set in.
* A computer never reads a connection from the vault, so whoever can write the vault (the server too) can't put another
  mailbox into it. Another computer signs in to Google by itself.
* Only Google's: its refresh token stays the same, so the computer and the server each renew their own access token. The
  token of Spotify changes with every use (one side would sign the other out), and a connection from a user's own TOML
  file says itself where the token goes; neither leaves the computer.
* The access token isn't sent. The server asks Google for its own.

On the server the account API process writes accounts/<id>/sync/connections-in.json (0600). The account's core takes them
over into its own connect.json before a turn (take_over): only the core writes that file, so a token it is renewing is
never lost to a write from the other process.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alice.sync import items
from alice.sync import memory as mem

log = logging.getLogger(__name__)

VERSION = 1
ITEM = "conn."
GMAIL = "gmail:"
SERVICES = {"google_calendar": "Google Calendar", "google_workspace": "Google Drive"}
TOOLS = frozenset({"gmail", *SERVICES})  # the tools they turn on in a cloud chat
MAX = 40
MAX_ITEM = 16 * 1024
_ACCOUNT = re.compile(r"[^\x00-\x1f\x7f/\\]{1,60}")
_TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
FIELDS = ("refresh_token", "client_id", "client_secret", "scope", "email")


def name_ok(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    return name in SERVICES or (name.startswith(GMAIL) and bool(_ACCOUNT.fullmatch(name[len(GMAIL):])))


def _item(name: str) -> str:
    """The vault item of a connection. A mailbox's name is the user's own words, so the item carries its digest."""
    if name in SERVICES:
        return ITEM + name
    return ITEM + "gmail-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:32]


def _clean(name: Any, d: Any) -> dict[str, str] | None:
    """The fields of a connection that may travel, or None when it isn't a usable one."""
    if not name_ok(name) or not isinstance(d, dict):
        return None
    out = {k: d.get(k) or "" for k in FIELDS}
    if not all(isinstance(v, str) for v in out.values()):
        return None
    if not _TOKEN.fullmatch(out["refresh_token"]) or not _TOKEN.fullmatch(out["client_id"]) \
            or (out["client_secret"] and not _TOKEN.fullmatch(out["client_secret"])):
        return None
    if any(len(out[k]) > 2000 or re.search(r"[\x00-\x1f\x7f]", out[k]) for k in ("scope", "email")):
        return None
    return out


def _sha(fields: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode("utf-8")).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) and d.get("v") == VERSION else {}


def _save(path: Path, d: dict[str, Any]) -> None:
    mem._write_atomic(path, json.dumps({"v": VERSION, **d}, ensure_ascii=False, sort_keys=True).encode("utf-8"),
                      private=True)


# -------------------------------------------------------------------------------------------------- on a computer
def here() -> dict[str, dict[str, str]]:
    """This computer's connections that a cloud chat could use: {name: fields}."""
    from alice.config import load_config
    from alice.connect import oauth, store
    from alice.connect.manifest import BUILTIN_DIR, discover

    names = [n for n in store.names() if name_ok(n)]
    # a definition of the user's own under one of these names is another service: its token isn't Google's
    known = discover(load_config())[0] if any(n in SERVICES for n in names) else {}
    out: dict[str, dict[str, str]] = {}
    for name in names:
        if name in SERVICES and (name not in known or Path(known[name].source).parent != BUILTIN_DIR):
            continue
        if oauth.needs_sign_in(name) or len(out) >= MAX:
            continue
        if store.get(name).get("shared"):  # ALICE's own Google client is for the computer the person signed in on
            continue
        cid, secret = oauth.client(name, "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET")
        fields = _clean(name, {**store.get(name), "client_id": cid, "client_secret": secret})
        if fields is not None:
            out[name] = fields
    return out


def chosen(home: Path, account: str) -> set[str]:
    """The connections switched on for the cloud in this account."""
    d = _load(home / "connections-on.json")
    names = d.get("names") if account and d.get("account") == account else None
    return {n for n in names if name_ok(n)} if isinstance(names, list) else set()


def choose(home: Path, account: str, name: str, on: bool) -> None:
    if not account or not name_ok(name):
        raise ValueError("this connection can't go to the cloud")
    names = chosen(home, account) - {name} | ({name} if on else set())
    _save(home / "connections-on.json", {"account": account, "names": sorted(names)})


def push(io: items.VaultIO, home: Path, account: str, side: str, have: dict[str, dict[str, str]],
         clock: Callable[[], float] = time.time) -> dict[str, list[str]]:
    """A computer's pass: what is switched on goes up when it changed, and what this computer sent and is switched off or
    disconnected here is taken out. Another computer's are left alone when this one was only disconnected. Switched off, it
    is taken out whoever sent it: that computer may be long gone, and one that still has it on sends it again."""
    path = home / "connections.json"
    st = _load(path)
    old = st.get("sent") if st.get("account") == account else None
    sent = {n: s for n, s in old.items() if name_ok(n) and isinstance(s, str)} if isinstance(old, dict) else {}
    on = chosen(home, account)
    report: dict[str, list[str]] = {"sent": [], "removed": []}
    there = items.read_json(io, [_item(n) for n in sorted(sent)], limit=MAX_ITEM) if sent else {}

    def theirs(name: str, deleted: bool) -> bool:
        """Did another computer write (or take out) what the vault has now?"""
        v = there.get(_item(name))
        return isinstance(v, dict) and v.get("by") not in (None, side) and bool(v.get("deleted")) == deleted

    try:
        for name in sorted(on & set(have)):
            sha = _sha(have[name])
            if sent.get(name) != sha or theirs(name, deleted=True):
                items.write_json(io, _item(name), {"v": VERSION, "name": name, **have[name], "at": clock(), "by": side})
                sent[name] = sha
                report["sent"].append(name)
        for name in sorted(set(sent) - (on & set(have))):
            if name in on and theirs(name, deleted=False):  # that computer still has it on
                del sent[name]
                report["removed"].append(name)
                continue
            items.write_json(io, _item(name), {"v": VERSION, "name": name, "deleted": True, "at": clock(), "by": side})
            del sent[name]
            report["removed"].append(name)
    finally:  # what went up is remembered also when a later one failed: it has to be taken out again some day
        if report["sent"] or report["removed"]:
            _save(path, {"account": account, "sent": sent})
    return report


def _in_vault(io: items.VaultIO) -> tuple[dict[str, dict[str, str]], set[str]]:
    """The connections in the vault, and the items that are listed but couldn't be read right now."""
    listing = io.list()
    names = sorted(n for n in listing if n.startswith(ITEM) and not items.is_part(n))[:MAX * 2]
    out: dict[str, dict[str, str]] = {}
    read = items.read_json(io, names, listing, limit=MAX_ITEM)
    for item, v in read.items():
        if not isinstance(v, dict) or v.get("v") != VERSION or v.get("deleted"):
            continue
        name = v.get("name")
        fields = _clean(name, v)
        if fields is not None and _item(str(name)) == item and len(out) < MAX:
            out[str(name)] = fields
    return out, set(names) - set(read)


def overview(io: items.VaultIO, home: Path, account: str, have: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    """For the settings page: each connection, whether it is switched on here and whether the cloud has it. Never a
    token."""
    (cloud, _unread), on = _in_vault(io), chosen(home, account)
    return [{"name": n, "label": SERVICES.get(n, "Gmail"), "email": (have.get(n) or cloud.get(n) or {}).get("email", "")
             or (n[len(GMAIL):] if n.startswith(GMAIL) else ""), "marked": n in on, "in_cloud": n in cloud}
            for n in sorted(have)]


# -------------------------------------------------------------------------------------------------- on the server
def _inbox(home: Path) -> Path:
    return home / "sync" / "connections-in.json"


def pull(io: items.VaultIO, home: Path) -> dict[str, int]:
    """The account API process: what is in the vault, for the account's core. home: accounts/<id>. Written only when it
    changed. An item that couldn't be read this pass keeps what the core has."""
    want, unread = _in_vault(io)
    path = _inbox(home)
    had = _load(path).get("connections")
    had = had if isinstance(had, dict) else {}
    want.update({n: f for n, f in had.items() if name_ok(n) and _item(n) in unread})
    if had != want:
        _save(path, {"connections": want})
    return {"connections": len(want)}


def stamp(home: Path) -> tuple[int, int]:
    """Changes when pull wrote something new."""
    try:
        st = _inbox(home).stat()
    except OSError:
        return (0, 0)
    return (st.st_mtime_ns, st.st_size)


def take_over(home: Path) -> set[str]:
    """The account's core: bring its connect.json in line with what pull wrote. A connection keeps the access token the
    core got for it until the computer sends another sign-in. Returns the connections it has now."""
    from alice.connect import store

    raw = _load(_inbox(home)).get("connections")
    want = {n: f for n, d in raw.items() if (f := _clean(n, d)) is not None} if isinstance(raw, dict) else {}
    for name in store.names():
        if name not in want and store.get(name).get("synced"):
            store.forget(name)
    for name, fields in want.items():
        sha = _sha(fields)
        if store.get(name).get("synced") != sha:
            store.forget(name)  # nothing of another sign-in stays, a refused token's mark included
            # expires_at in the past: the first use gets an access token from Google
            store.save(name, **fields, access_token="-", expires_at=1.0, synced=sha)
    return set(want)


def cloud_tools(names: set[str]) -> list[Any]:
    """The tools of these connections for a cloud chat. They run in the account's core, which holds the tokens (the model
    and the workspace never see them), and talk only to Google's addresses in the built-in definitions."""
    from copy import copy

    from alice.connect.manifest import BUILTIN_DIR, load_file
    from alice.connect.tool import ConnectTool
    from alice.tools.gmail import Gmail

    tools: list[Any] = [Gmail()] if any(n.startswith(GMAIL) for n in names) else []
    tools += [ConnectTool(load_file(BUILTIN_DIR / f"{n}.toml")) for n in sorted(names & set(SERVICES))]
    out = []
    for t in tools:
        t = copy(t)
        t.cloud_only = True
        out.append(t)
    return out
