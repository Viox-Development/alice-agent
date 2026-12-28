"""Signing in to a remote MCP server in the browser (the MCP authorization spec, OAuth 2.1 with PKCE).

The server's 401 says where its sign-in lives; ALICE reads that service's own description, registers itself there when it
takes registrations, and the rest is the sign-in every other connection uses (alice/connect/oauth.py). The tokens stay in
connect.json under mcp:<server>, tied to the address they were given for: another address never gets them.
"""

from __future__ import annotations

import re
import urllib.parse
import webbrowser
from typing import Any, Callable

from alice.connect import oauth, store
from alice.connect.manifest import Auth
from alice.i18n import _
from alice.mcp_http import check_url


def row_name(name: str) -> str:
    return f"mcp:{name}"


def _get(url: str) -> dict[str, Any] | None:
    import httpx

    try:
        r = httpx.get(check_url(url), headers={"Accept": "application/json"}, timeout=15)
        data = r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _well_known(url: str, what: str) -> str:
    u = urllib.parse.urlsplit(url)
    return f"{u.scheme}://{u.netloc}/.well-known/{what}{u.path.rstrip('/')}"


def _covers(resource: str, url: str) -> bool:
    """Is `resource` this server? The same origin, and a path the address lies under."""
    r, u = urllib.parse.urlsplit(resource), urllib.parse.urlsplit(url)
    path = r.path.rstrip("/")
    return (r.scheme, r.netloc.lower()) == (u.scheme, u.netloc.lower()) and \
        (u.path.rstrip("/") == path or u.path.startswith(path + "/"))


def discover(url: str, challenge: str = "") -> tuple[Auth, dict[str, Any]]:
    """(how to sign in, the sign-in service's description). Raises oauth.OAuthError."""
    said = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    root = "{0.scheme}://{0.netloc}/.well-known/oauth-protected-resource".format(urllib.parse.urlsplit(url))
    places = [said["resource_metadata"]] if said.get("resource_metadata") else [_well_known(url, "oauth-protected-resource"), root]
    about = next((d for p in places if (d := _get(p))), None)
    if about is None:
        raise oauth.OAuthError(_("the server wants a sign-in but doesn't say where; give it a key instead"))
    resource = str(about.get("resource") or url)
    if not _covers(resource, url):
        raise oauth.OAuthError(_("the server's sign-in is for another address ({url})", url=resource[:200]))
    issuers = about.get("authorization_servers")
    issuer = str(issuers[0]) if isinstance(issuers, list) and issuers else ""
    path = urllib.parse.urlsplit(issuer).path.rstrip("/")
    tries = [_well_known(issuer, "oauth-authorization-server"), _well_known(issuer, "openid-configuration")]
    if path:
        tries.append(issuer.rstrip("/") + "/.well-known/openid-configuration")
    # The issuer in the document must be the one asked: otherwise one service could pass itself off as another
    meta = next((d for t in tries if issuer and (d := _get(t)) and d.get("issuer") == issuer), None)
    if meta is None:
        raise oauth.OAuthError(_("the server's sign-in service ({url}) doesn't describe itself", url=issuer[:200] or "?"))
    if "S256" not in (meta.get("code_challenge_methods_supported") or []):
        raise oauth.OAuthError(_("the server's sign-in service doesn't support PKCE, so signing in isn't safe"))
    try:
        authorize, token = check_url(str(meta["authorization_endpoint"])), check_url(str(meta["token_endpoint"]))
    except (KeyError, ValueError) as e:
        raise oauth.OAuthError(_("the server's sign-in service ({url}) doesn't describe itself", url=issuer[:200])) from e
    scopes = said["scope"].split() if said.get("scope") else [str(s) for s in about.get("scopes_supported") or []]
    if "offline_access" in (meta.get("scopes_supported") or []) and "offline_access" not in scopes:
        scopes.append("offline_access")  # a sign-in that lasts
    return Auth(kind="oauth2", authorize_url=authorize, token_url=token, scopes=scopes, resource=resource), meta


def _register(meta: dict[str, Any], redirect: str) -> tuple[str, str]:
    """(client id, secret or "") for ALICE at this sign-in service."""
    import httpx

    where = str(meta.get("registration_endpoint") or "")
    if not where:
        raise oauth.OAuthError(_("the server doesn't let programs register themselves; give it a key instead"))
    try:
        r = httpx.post(check_url(where), timeout=20, json={
            "client_name": "ALICE", "redirect_uris": [redirect], "application_type": "native",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none"})
        got = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise oauth.OAuthError(_("the server didn't register ALICE: {error}", error=e)) from e
    if r.status_code >= 400 or not isinstance(got, dict) or not got.get("client_id"):
        why = (got.get("error_description") or got.get("error")) if isinstance(got, dict) else ""
        raise oauth.OAuthError(_("the server didn't register ALICE: {error}", error=str(why or f"HTTP {r.status_code}")[:200]))
    return str(got["client_id"]), str(got.get("client_secret") or "")


def sign_in(name: str, url: str, challenge: str = "", timeout: float = oauth.SIGN_IN_WAIT,
            open_browser: Callable[[str], Any] = webbrowser.open, emit: Callable[[str], None] | None = None) -> None:
    """Open the server's sign-in page, wait for the user and keep the tokens. Raises oauth.OAuthError."""
    url = check_url(url)
    auth, meta = discover(url, challenge)
    client: list[str] = []

    def page(redirect: str, state: str, code_challenge: str) -> str:
        client[:] = _register(meta, redirect)  # here, because only now the port is known
        return oauth.permission_url(auth, client[0], redirect, state, code_challenge)

    code, redirect, verifier = oauth.ask_browser(
        page, 0, timeout, open_browser, emit or (lambda _s: None), issuer=str(meta["issuer"]),
        issuer_sent=meta.get("authorization_response_iss_parameter_supported") is True)
    # Beside the sign-in there may be already: that one works on until the new one is whole.
    fresh = row_name(name) + ":new"
    try:
        oauth.exchange(auth, fresh, client[0], client[1], code, redirect, verifier)
        row = store.get(fresh)
    finally:
        store.forget(fresh)
    with store.renewing(row_name(name)):  # a renewal of the old one would write its tokens over these
        store.put(row_name(name), **{**row, "url": url, "client_id": client[0], "client_secret": client[1],
                                     "token_url": auth.token_url, "resource": auth.resource})


def _kept(name: str, url: str) -> dict[str, Any]:
    row = store.get(row_name(name))
    return row if row.get("url") == url else {}


def _auth(row: dict[str, Any]) -> Auth:
    return Auth(kind="oauth2", token_url=str(row["token_url"]), resource=str(row.get("resource") or ""))


def token(name: str, url: str) -> str:
    """The access token for this server at this address, renewed when it has run out; "" when nobody signed in."""
    row = _kept(name, url)
    if row.get("access_token") and store.expired(row) and row.get("refresh_token"):
        row = oauth.refresh(_auth(row), row_name(name), str(row["client_id"]), str(row.get("client_secret") or ""))
    return str(row.get("access_token") or "")


def renew(name: str, url: str, refused: str) -> str:
    row = _kept(name, url)
    if not row:
        return ""
    return oauth.renewed(_auth(row), row_name(name), str(row["client_id"]), str(row.get("client_secret") or ""), refused)


def forget(name: str) -> None:
    store.forget(row_name(name))
