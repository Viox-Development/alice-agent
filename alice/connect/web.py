"""Signing in to a service from ALICE's page in a browser (place "web"), where nobody could come back to a port of this
machine (oauth.py). The account server makes the state and the fixed address the service sends the person back to, and
hands on what came with them (alice/account/connect_return.py). The rest happens here, in the person's own ALICE: the PKCE
secret never leaves her, and the token is kept where it always is (store.py)."""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from alice.connect import oauth
from alice.connect.manifest import Auth, discover
from alice.i18n import _

WAIT = 600.0  # seconds to come back


@dataclass
class _Trip:
    auth: Auth
    name: str  # in store.py
    label: str
    client_id: str
    secret: str = field(repr=False)
    verifier: str = field(repr=False)
    redirect: str
    born: float


_trips: dict[str, _Trip] = {}
_lock = threading.Lock()


def _no(text: str) -> dict[str, Any]:
    return {"ok": False, "error": text}


def begin(cfg: Any, d: dict[str, Any]) -> dict[str, Any]:
    """{name, account (Gmail's), state, redirect} -> the service's page to open."""
    from alice.tools import gmail

    name, state, redirect = (str(d.get(k) or "") for k in ("name", "state", "redirect"))
    if len(state) < 20 or not re.fullmatch(r"https?://[A-Za-z0-9.:-]+/[a-z/]+", redirect):
        return _no(_("didn't work"))
    if name == "gmail":
        account = str(d.get("account") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,30}", account):
            return _no(_("the name may only use letters, digits, - and _ (e.g. school)"))
        auth, kept, label = gmail.auth(), gmail.PREFIX + account, "Gmail"
    else:
        m = discover(cfg)[0].get(name)
        if m is None or m.auth.kind != "oauth2":
            return _no(_("no such connection: {name}", name=name))
        auth, kept, label = m.auth, m.name, m.label
    client = os.environ.get(auth.client_id_env, "").strip()
    if not client:
        if auth.client_id_env == "GOOGLE_CLIENT_ID":
            return _no(_("set up Google first: Connections → Services → Google"))
        return _no(_("{env} is missing; enter it on its line under Connections → Services", env=auth.client_id_env))
    secret = os.environ.get(auth.client_secret_env, "").strip() if auth.client_secret_env else ""
    verifier, challenge = oauth._pkce()
    now = time.monotonic()
    with _lock:
        for old in [s for s, t in _trips.items() if now - t.born > WAIT or t.name == kept]:
            del _trips[old]
        _trips[state] = _Trip(auth, kept, label, client, secret, verifier, redirect, now)
    return {"ok": True, "url": oauth.permission_url(auth, client, redirect, state, challenge)}


def finish(d: dict[str, Any], publish: Any) -> dict[str, Any]:
    """{state, code or error} -> connected, or why not. A state works once."""
    from alice.connect import store
    from alice.tools import gmail

    with _lock:
        trip = _trips.pop(str(d.get("state") or ""), None)
    if trip is None or time.monotonic() - trip.born > WAIT:
        return _no(_("This took too long. Press Connect again."))
    if not (code := str(d.get("code") or "")):
        why = str(d.get("error") or "")
        return _no(_("You didn't allow it.") if why == "access_denied" else _("authorization failed: {error}", error=why[:200]))
    try:
        oauth.exchange(trip.auth, trip.name, trip.client_id, trip.secret, code, trip.redirect, trip.verifier)
    except oauth.OAuthError as e:
        return _no(str(e))
    if trip.name.startswith(gmail.PREFIX):
        try:
            email = str(gmail._get(trip.name[len(gmail.PREFIX):], "/profile").get("emailAddress") or "")
        except Exception:  # noqa: BLE001 - only the name on its line
            email = ""
        if email:
            store.save(trip.name, email=email)
    publish({"type": "connect", "name": trip.name, "ready": True})
    return {"ok": True, "label": _(trip.label)}
