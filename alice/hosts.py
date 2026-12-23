"""Which host and which account this ALICE runs as (#1050).

A chat runs where it was started: on one of the user's PCs or on the server ("cloud"). Chats, standing tasks, rules
and scheduled jobs record the host that runs them and the account they belong to, so a server that keeps several
accounts, and a chat list that shows PC and cloud chats together, can tell them apart.

Local mode (no server) is one PC and the account "local", exactly as before. A PC's id is made on first use and kept
in ALICE_HOME/host.json; the server says it is the cloud with ALICE_HOST=cloud. ALICE_ACCOUNT names the account a
single-account process runs as; a server that serves several accounts passes the account explicitly instead.

Layout on the server: the server's own ALICE_HOME holds one folder per account, accounts/<id>/, and each of them is
a complete ALICE_HOME (sessions, memory, tasks, config). Every account runs in its own process started with
account_env(), so module-level state and caches can never mix two accounts' data. The local account is ALICE_HOME
itself, so nothing moves on a PC.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
import weakref
from pathlib import Path
from typing import Any

from alice.config import alice_home

CLOUD = "cloud"
WEB = "web"
LOCAL_ACCOUNT = "local"

_PC = re.compile(r"pc:[0-9a-f]{12}")
_ACCOUNT = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_lock = threading.Lock()
_cache: dict[str, str] = {}
_account_locks: weakref.WeakValueDictionary[str, Any] = weakref.WeakValueDictionary()


def host_file() -> Path:
    return alice_home() / "host.json"


def is_cloud(host: str) -> bool:
    return host == CLOUD


def is_pc(host: str) -> bool:
    return bool(_PC.fullmatch(host or ""))


def check_host(value: Any) -> str:
    """A recorded host: "cloud", "pc:<id>", or "" (the host that holds the record). Anything else is a ValueError."""
    if value == "" or (isinstance(value, str) and (is_cloud(value) or is_pc(value))):
        return value
    raise ValueError(f"invalid host: {value!r} (expected 'cloud' or 'pc:<id>')")


def check_account(value: Any) -> str:
    """A recorded account id, or "" (the account that holds the record)."""
    if value == "" or (isinstance(value, str) and _ACCOUNT.fullmatch(value)):
        return value
    raise ValueError(f"invalid account: {value!r} (lowercase letters, digits, '-' and '_')")


def this_host() -> str:
    """The host this process runs on: "cloud" on the server, otherwise this PC's stable id."""
    env = os.environ.get("ALICE_HOST", "").strip()
    if env:
        if env != CLOUD:
            raise ValueError(f"ALICE_HOST must be '{CLOUD}' or unset, not {env!r}")
        return CLOUD
    path = host_file()
    key = str(path)
    with _lock:
        if key in _cache and path.exists():
            return _cache[key]
        host = _read(path) or _create(path)
        _cache[key] = host
        return host


def place() -> str:
    """Where the person sits: "web" when they use this ALICE in a browser, through the account server
    (alice/account/web.py says so with ALICE_PLACE), "pc" when they have her on their own computer. The pages show what
    needs a computer of theirs by it; it grants nothing."""
    return WEB if os.environ.get("ALICE_PLACE", "").strip() == WEB else "pc"


def account_id() -> str:
    """The account a single-account process runs as; "local" when nothing says otherwise."""
    env = os.environ.get("ALICE_ACCOUNT", "").strip()
    if not env:
        return LOCAL_ACCOUNT
    if not _ACCOUNT.fullmatch(env):
        raise ValueError(f"ALICE_ACCOUNT must be lowercase letters, digits, '-' and '_', not {env!r}")
    return env


def _read(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    host = data.get("id") if isinstance(data, dict) else None
    return host if isinstance(host, str) and is_pc(host) else ""


def _create(path: Path) -> str:
    """Make a new id. The app and the core may start at the same moment: the file is written whole under a temporary
    name and then linked in place only if no id is there yet, so the second process reads the first one's id and both
    record the same host. A broken file is replaced."""
    host = f"pc:{uuid.uuid4().hex[:12]}"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps({"id": host}) + "\n", encoding="utf-8")
    try:
        os.link(tmp, path)
    except FileExistsError:
        found = _read(path)
        if found:
            tmp.unlink(missing_ok=True)
            return found
        os.replace(tmp, path)
        return host
    tmp.unlink(missing_ok=True)
    return host


def account_home(account: str, root: Path | None = None) -> Path:
    """The ALICE_HOME of an account under root (the server's own ALICE_HOME by default). The local account is root
    itself."""
    root = root if root is not None else alice_home()
    if account == LOCAL_ACCOUNT:
        return root
    if not account or not _ACCOUNT.fullmatch(account):
        raise ValueError(f"invalid account: {account!r}")
    return root / "accounts" / account


def removed_marker(account: str, root: Path | None = None) -> Path:
    """The file that marks an account as removed (#1271): `alice server remove` writes it before it stops the core
    and deletes the folder, so nothing starts the core again or writes into the folder meanwhile. It stays."""
    home = account_home(account, root)
    if home == (root if root is not None else alice_home()):
        raise ValueError(f"invalid account: {account!r}")
    return home.parent.parent / "accounts-removed" / account


def is_removed(account: str, root: Path | None = None) -> bool:
    try:
        return removed_marker(account, root).exists()
    except ValueError:
        return False


def emptying_marker(account: str, root: Path | None = None) -> Path:
    """The file that says an account is starting over (alice/cloud.py mark_emptying): what it keeps on the server is
    being deleted, and nothing may start its core, sync it or answer for it until that is done."""
    return removed_marker(account, root).parent.parent / "accounts-emptying" / account


def is_closed(account: str, root: Path | None = None) -> bool:
    """Removed, or being emptied: nothing may write into the account's folder now."""
    try:
        return is_removed(account, root) or emptying_marker(account, root).exists()
    except ValueError:
        return False


def account_lock(account: str) -> Any:
    """One lock per account for this process: held by whatever writes into the account's folder, and by whoever closes
    the account (is_closed), so nothing that began before is still writing after."""
    with _lock:
        lock = _account_locks.get(account)
        if lock is None:
            lock = _account_locks[account] = threading.Lock()
        return lock


def limited_marker(account: str, root: Path | None = None) -> Path:
    """The file that keeps an account's cloud chats from running commands and code on the server: every account that
    signed up by itself has one until the server's owner takes it away (`alice server tools <account> on`). It lives
    beside the account folders, not in them."""
    return removed_marker(account, root).parent.parent / "accounts-limited" / account


def is_limited(account: str, root: Path | None = None) -> bool:
    return limited_marker(account, root).exists()


REFUSED = "owner"  # what that file says when the server's owner made it (`alice server tools <account> off`)


def is_refused(account: str, root: Path | None = None) -> bool:
    """The server's owner took commands away from this very account: then it has none in the browser either."""
    try:
        return limited_marker(account, root).read_text(encoding="utf-8").strip() == REFUSED
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError):  # there, and it can't be read: the safe side
        return True


def accounts(root: Path | None = None) -> list[str]:
    """The accounts that have a folder under root, sorted; folders with names that aren't account ids, links to
    folders elsewhere, removed accounts and those being emptied (is_closed) are left out."""
    root = root if root is not None else alice_home()
    base = root / "accounts"
    try:
        names = [p.name for p in base.iterdir() if p.is_dir() and not p.is_symlink()]
    except OSError:
        return []
    return sorted(n for n in names if _ACCOUNT.fullmatch(n) and n != LOCAL_ACCOUNT and not is_closed(n, root))


def account_env(account: str, root: Path | None = None, base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for a process that runs one account on the server: its own ALICE_HOME, its account id, and the
    cloud as host. base: the environment to start from (os.environ by default)."""
    env = dict(os.environ if base is None else base)
    env.update({"ALICE_HOME": str(account_home(account, root)), "ALICE_ACCOUNT": account, "ALICE_HOST": CLOUD})
    return env
