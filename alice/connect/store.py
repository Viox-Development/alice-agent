"""Connection credentials: ~/.alice/connect.json.

API keys reside in `.env` (which is already the place for keys). What resides here are tokens
returned from OAuth flows: access token, refresh token, and expiration time. File is readable only by the user
(chmod 600); on Windows it is already under the user profile.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from alice.config import alice_home
from alice.keyfile import KeyFile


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


def forget(name: str) -> bool:
    with _file.changing():
        data = _file.read()
        if name not in data:
            return False
        del data[name]
        _file.write(data)
    return True


def names() -> list[str]:
    return sorted(_file.read())


def expired(row: dict[str, Any], skew: float = 60.0) -> bool:
    """Has the access token expired (consider expired one minute before expiration so request does not expire in transit)."""
    exp = float(row.get("expires_at") or 0)
    return bool(exp and time.time() + skew >= exp)
