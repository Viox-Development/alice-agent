"""ALICE's own Google client, for everyone who doesn't bring one: press Connect, choose the account, done.

Its public half and the services it is allowed for come from the account server (alice/account/google_tools.py). Its
secret stays there; the server adds it to the one request that needs it. The sign-in itself is the usual one (oauth.py):
the browser comes back to this computer and the tokens are kept here. No ALICE account is needed. A client in .env goes
first, and what was signed in with one client is renewed with that one."""

from __future__ import annotations

import threading
import time
from typing import Any

from alice import hosts

SECRET = "alice:on-the-server"  # stands where a client's secret would: ask the account server instead of Google
GOOD_FOR, TRY_AGAIN = 3600.0, 60.0  # seconds an answer is used, and a failed question isn't repeated
SERVICES = ("google_calendar", "google_workspace", "gmail")

_known: tuple[float, dict[str, Any]] = (0.0, {})  # (good until, {client_id, services})
_lock = threading.Lock()


def _server() -> str:
    from alice.account.client import check_url, default_server

    return check_url(default_server())


def _ask() -> dict[str, Any]:
    import httpx

    r = httpx.get(_server() + "/v1/server", timeout=3)
    found = r.json().get("google_tools") if r.status_code == 200 else None
    if not isinstance(found, dict) or not str(found.get("client_id") or "").endswith(".apps.googleusercontent.com"):
        return {}
    return {"client_id": str(found["client_id"]), "services": [s for s in SERVICES if s in (found.get("services") or [])]}


def offered() -> dict[str, Any]:
    """{client_id, services}, or {} when the server has none, can't be reached, or this ALICE runs in a browser (Google
    would have to come back to the server there)."""
    global _known
    if hosts.place() == hosts.WEB:
        return {}
    with _lock:
        until, found = _known
        if time.monotonic() < until:
            return found
        try:
            found, good = _ask(), GOOD_FOR
        except Exception:  # noqa: BLE001 - no network, another server's answer: a client of one's own still works
            good = TRY_AGAIN
        _known = (time.monotonic() + good, found)
        return found


def client(name: str) -> tuple[str, str]:
    """(client id, SECRET) for a connection, or ("", "")."""
    found = offered()
    return (found["client_id"], SECRET) if name.partition(":")[0] in found.get("services", ()) else ("", "")


def post(data: dict[str, str], timeout: float) -> Any:
    """The token request by way of the account server. It answers what Google answered, status and all."""
    import httpx

    return httpx.post(_server() + "/v1/google/token", json={k: v for k, v in data.items() if k not in ("client_id", "client_secret")},
                      headers={"Accept": "application/json"}, timeout=timeout)
