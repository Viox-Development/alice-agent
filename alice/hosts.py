"""Which host and which account this ALICE runs as (#1050).

A chat runs where it was started: on one of the user's PCs or on the server ("cloud"). Chats, standing tasks, rules
and scheduled jobs record the host that runs them and the account they belong to, so a server that keeps several
accounts, and a chat list that shows PC and cloud chats together, can tell them apart.

Local mode (no server) is one PC and the account "local", exactly as before. A PC's id is made on first use and kept
in ALICE_HOME/host.json; the server says it is the cloud with ALICE_HOST=cloud. ALICE_ACCOUNT names the account a
single-account process runs as; a server that serves several accounts passes the account explicitly instead.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any

from alice.config import alice_home

CLOUD = "cloud"
LOCAL_ACCOUNT = "local"

_PC = re.compile(r"pc:[0-9a-f]{12}")
_ACCOUNT = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_lock = threading.Lock()
_cache: dict[str, str] = {}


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
