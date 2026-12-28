"""Connection credentials: ~/.alice/connect.json.

API keys reside in `.env` (which is already the place for keys). What resides here are tokens
returned from OAuth flows: access token, refresh token, and expiration time. File is readable only by the user
(chmod 600); on Windows it is already under the user profile.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alice.config import alice_home
from alice.filelock import file_lock
from alice.keyfile import KeyFile

RENEW_WAIT = 45.0  # seconds: longer than one renewal with its retries usually takes


def path() -> Path:
    return alice_home() / "connect.json"


_file = KeyFile(path)


def get(name: str) -> dict[str, Any]:
    row = _file.read().get(name)
    return dict(row) if isinstance(row, dict) else {}


def save(name: str, **fields: Any) -> None:
    with _file.changing():
        data = _file.read()
        row = data.get(name)
        data[name] = {**(row if isinstance(row, dict) else {}), **fields}
        _file.write(data)


def put(name: str, **fields: Any) -> None:
    """Keep these fields and none of the earlier ones."""
    with _file.changing():
        _file.write({**_file.read(), name: fields})


def forget(name: str) -> bool:
    with _file.changing():
        data = _file.read()
        if name not in data:
            return False
        del data[name]
        _file.write(data)
    return True


_renewing: dict[str, threading.RLock] = {}


@contextmanager
def renewing(name: str) -> Iterator[None]:
    """One renewal of a connection at a time, in this process and between the app and the core: a service may take its
    refresh token only once, and refuses the second of two that arrive together."""
    lock = _renewing.setdefault(name, threading.RLock())
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with lock, file_lock(p.with_name(f"connect-{re.sub(r'[^A-Za-z0-9_-]+', '-', name)}.lock"), RENEW_WAIT):
        yield


def names() -> list[str]:
    return sorted(_file.read())


def expired(row: dict[str, Any], skew: float = 60.0) -> bool:
    """Has the access token expired (consider expired one minute before expiration so request does not expire in transit)."""
    exp = float(row.get("expires_at") or 0)
    return bool(exp and time.time() + skew >= exp)
