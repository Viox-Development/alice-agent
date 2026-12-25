"""OAuth2 authorization (Authorization Code + PKCE), with browser and local callback redirect URL.

Flow: ALICE starts a one-off server on a random port on 127.0.0.1, opens the service's authorization page
in the browser, the service redirects the user to `http://127.0.0.1:<port>/callback?code=...`, the code
is exchanged for a token, and the token is saved to ~/.alice/connect.json.

PKCE eliminates the need for a client secret (the right approach for a desktop app: a secret stored on the
user's disk is no secret anyway). For services requiring a secret, `client_secret_env` can be provided.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import os
import secrets
import threading
import time
import urllib.parse
import webbrowser
from typing import Any, Callable

from alice.i18n import _
from alice.connect import shared_google, store
from alice.connect.manifest import Auth
from alice.localhttp import LocalThreadingHTTPServer
from alice.places import way

SIGN_IN_WAIT = 600.0  # seconds: choosing an account, a second factor and Google's warning page take their time
RETRY_AFTER = (1.0, 3.0)  # seconds between tries when the service doesn't answer a renewal
_sleep = time.sleep  # so tests don't wait

PAGE = ("<!doctype html><meta charset=utf-8><title>ALICE</title>"
        "<body style='font:16px system-ui;background:#16161a;color:#eee;display:grid;place-items:center;height:100vh'>"
        "<div style='text-align:center'><h2>{title}</h2><p>{text}</p></div>")


class OAuthError(RuntimeError):
    pass


def _pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


class _Catcher(http.server.BaseHTTPRequestHandler):
    """Takes the service's answer. ask_browser makes a subclass for each sign-in: two at once must not share a result."""
    result: dict[str, str] = {}
    want_state = ""
    done = threading.Event()
    issuer = ""  # who must have answered (RFC 9207); empty: not checked
    issuer_sent = False  # the service says it always names itself
    timeout = 15  # sec: avoid waiting indefinitely for idle connections (browser pre-connects) that send no request

    def log_message(self, *a: Any) -> None:  # silent
        pass

    def do_GET(self) -> None:  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        if u.path != "/callback":  # favicon etc.: does not affect the result
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        q = urllib.parse.parse_qs(u.query)
        code = (q.get("code") or [""])[0]
        state = (q.get("state") or [""])[0]
        err = (q.get("error") or [""])[0]
        ok = bool(code) and secrets.compare_digest(state, type(self).want_state)
        if state and not secrets.compare_digest(state, type(self).want_state) and not type(self).result:
            # Not the answer to this sign-in: an old tab, or another page trying the address. The real one can still come.
            self._page(_("Failed"), _("the state did not match"))
            return
        iss = (q.get("iss") or [""])[0]
        if type(self).issuer and iss != type(self).issuer and (iss or type(self).issuer_sent) and not type(self).result:
            # Another service's answer: neither its code nor its error text is used
            ok, code, err = False, "", _("the answer came from another service")
        if "code" in type(self).result:  # same URL opened a second time (refresh): keep initial result
            title, text = _("Connected"), _("You can close this tab and go back to ALICE.")
        elif ok:
            type(self).result = {"code": code}
            title, text = _("Connected"), _("You can close this tab and go back to ALICE.")
        else:
            type(self).result = {"error": err or (_("the state did not match") if code else _("the code did not come back"))}
            title, text = _("Failed"), type(self).result["error"]
        type(self).done.set()
        self._page(title, text)

    def _page(self, title: str, text: str) -> None:
        body = PAGE.format(title=title, text=text).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def permission_url(auth: Auth, client_id: str, redirect: str, state: str, challenge: str) -> str:
    """The service's page where the user allows it; it sends them back to `redirect` with a code."""
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "state": state,
              **auth.extra_authorize}
    if auth.scopes:
        params["scope"] = " ".join(auth.scopes)
    if auth.resource:
        params["resource"] = auth.resource
    if auth.pkce:
        params.update(code_challenge=challenge, code_challenge_method="S256")
    return auth.authorize_url + ("&" if "?" in auth.authorize_url else "?") + urllib.parse.urlencode(params)


def exchange(auth: Auth, name: str, client_id: str, client_secret: str, code: str, redirect: str, verifier: str) -> dict[str, Any]:
    """Trade the code for a token and keep it. Raises OAuthError."""
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "client_id": client_id}
    if auth.pkce:
        data["code_verifier"] = verifier
    if auth.resource:
        data["resource"] = auth.resource
    if client_secret:
        data["client_secret"] = client_secret
    try:
        r = _token_request(auth.token_url, data, timeout=30)
    except Exception as e:  # noqa: BLE001
        raise OAuthError(_("could not get the token: {error}", error=e)) from e
    if r.status_code >= 400:
        raise OAuthError(_("could not get the token (HTTP {code}): {text}", code=r.status_code, text=r.text[:200]))
    row = _save(name, _json(r))
    if name.startswith(GOOGLE_CONNECTIONS):  # whose client it was: only that one can renew it
        store.save(name, shared=client_id if client_secret == shared_google.SECRET else "")
    return row


def _token_request(url: str, data: dict[str, str], timeout: float) -> Any:
    import httpx

    if data.get("client_secret") == shared_google.SECRET:
        return shared_google.post(data, timeout)
    return httpx.post(url, data=data, headers={"Accept": "application/json"}, timeout=timeout)


def ask_browser(page: Callable[[str, str, str], str], port: int, timeout: float, open_browser: Callable[[str], Any],
                say: Callable[[str], None], host: str = "127.0.0.1", issuer: str = "",
                issuer_sent: bool = False) -> tuple[str, str, str]:
    """Open page(redirect, state, challenge) in the browser and wait on a port of this computer until it comes back:
    (code, redirect, verifier). port: 0 for any free one. host: how the service wants this computer written."""
    catcher = type("_Catcher", (_Catcher,), {"result": {}, "want_state": secrets.token_urlsafe(16), "done": threading.Event(),
                                              "issuer": issuer, "issuer_sent": issuer_sent})
    _make_room(port)
    try:
        # Each connection in a separate thread: if the browser opens an idle pre-connection first, a single-thread
        # server hangs on it, leaving Google's redirect unanswered and freezing the consent page after "Devam Et".
        srv = LocalThreadingHTTPServer(("127.0.0.1", port), catcher)
        srv.daemon_threads = True
    except OSError as e:
        raise OAuthError(_("could not open the redirect address (port {port}): {error}. Close the program using that port and try again.", port=port, error=e)) from e
    redirect = f"http://{host}:{srv.server_address[1]}/callback"
    verifier, challenge = _pkce()
    try:
        url = page(redirect, catcher.want_state, challenge)
    except BaseException:
        srv.server_close()  # the page couldn't be made (a refused registration): don't keep the port
        raise

    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    say(_("redirect address: {url}  (must be registered in the service's app settings)", url=redirect))
    say(_("opening the permission page in the browser: {url}", url=url.partition("?")[0]))
    closed = threading.Event()
    if port:
        _waiting[port] = (catcher, closed)
    try:
        open_browser(url)
        catcher.done.wait(timeout)
    finally:
        srv.shutdown()
        srv.server_close()
        if port and _waiting.get(port, (None,))[0] is catcher:
            del _waiting[port]
        closed.set()
    if not catcher.result:
        raise OAuthError(_("time ran out waiting for permission ({s} s). You can open the address by hand: {url}", s=int(timeout), url=url))
    if "error" in catcher.result:
        raise OAuthError(_("authorization failed: {error}", error=catcher.result["error"]))
    return catcher.result["code"], redirect, verifier


# A service that wants a fixed port (Spotify): the sign-in that waits on it, and when that one has let go of it.
_waiting: dict[int, tuple[type[_Catcher], threading.Event]] = {}


def _make_room(port: int) -> None:
    """Pressing Connect again after closing the first page must work: end the sign-in that still waits on this port."""
    old = _waiting.get(port) if port else None
    if old:
        old[0].result = old[0].result or {"error": _("a newer sign-in was started")}
        old[0].done.set()
        old[1].wait(5)


def authorize(auth: Auth, name: str, client_id: str, client_secret: str = "", timeout: float = SIGN_IN_WAIT,
              open_browser: Callable[[str], Any] = webbrowser.open,
              emit: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Obtain authorization in browser, store and return token. Raises OAuthError on failure."""
    say = emit or (lambda _s: None)
    code, redirect, verifier = ask_browser(
        lambda redirect, state, challenge: permission_url(auth, client_id, redirect, state, challenge),
        auth.redirect_port, timeout, open_browser, say)
    tok = exchange(auth, name, client_id, client_secret, code, redirect, verifier)
    say(_("connection done"))
    return tok


def client(name: str, id_env: str, secret_env: str) -> tuple[str, str]:
    """(client id, client secret) a connection signs in with: on the server the ones that came with it from the user's
    computer (alice/sync/connections.py), elsewhere the ones in .env."""
    row = store.get(name)
    if row.get("synced") and row.get("client_id"):
        return str(row["client_id"]), str(row.get("client_secret") or "")
    if row.get("shared"):
        return str(row["shared"]), shared_google.SECRET
    return os.environ.get(id_env, "").strip(), (os.environ.get(secret_env, "").strip() if secret_env else "")


def client_to_connect(name: str, id_env: str, secret_env: str) -> tuple[str, str]:
    """(client id, client secret) for a new sign-in: the one in .env, or for Google ALICE's own."""
    if cid := os.environ.get(id_env, "").strip():
        return cid, (os.environ.get(secret_env, "").strip() if secret_env else "")
    return shared_google.client(name) if id_env == "GOOGLE_CLIENT_ID" else ("", "")


def refresh(auth: Auth, name: str, client_id: str, client_secret: str = "") -> dict[str, Any]:
    """Refresh access token using refresh token. Raises OAuthError if missing or unsuccessful. When someone else (the
    app, the core, another chat) renewed it while this one waited its turn, theirs is the answer."""
    had = store.get(name).get("access_token")
    with store.renewing(name):
        row = store.get(name)
        if row.get("access_token") and row["access_token"] != had and not store.expired(row):
            return row
        return _refresh(auth, name, row, client_id, client_secret)


def _refresh(auth: Auth, name: str, row: dict[str, Any], client_id: str, client_secret: str) -> dict[str, Any]:
    rt = str(row.get("refresh_token") or "")
    if not rt:
        raise OAuthError(_("{name}: no refresh token; connect again: {how}", name=name, how=way(f"alice connect {name}")))
    if row.get("refresh_dead") == _fingerprint(rt):
        # Provider already rejected this token: no point in retrying with the same dead token on every background
        # task and health check to produce the same error. When user reconnects, token changes and lock clears.
        raise OAuthError(dead_message(name, str(row.get("refresh_error") or "")))
    data = {"grant_type": "refresh_token", "refresh_token": rt, "client_id": client_id}
    if auth.resource:
        data["resource"] = auth.resource
    if client_secret:
        data["client_secret"] = client_secret
    r = _post_patiently(auth.token_url, data)
    if r.status_code in PASSING:
        raise OAuthError(_("{name}: the service isn't answering right now (HTTP {code}). The sign-in is still good; try "
                           "again in a few minutes.", name=name, code=r.status_code))
    if r.status_code >= 400:
        # Only invalid_grant indicates token death. Errors like unauthorized_client are client ID/config issues:
        # no permanent lock is placed, the real error is shown each time (resolves once config is fixed).
        if r.status_code in (400, 401) and "invalid_grant" in r.text:
            why = _("expired or revoked") if "expired or revoked" in r.text else _("invalid")
            store.save(name, refresh_dead=_fingerprint(rt), refresh_error=why, refresh_dead_at=time.time())
            raise OAuthError(dead_message(name, why))
        raise OAuthError(_("could not refresh the token (HTTP {code}): {text}. Connect again: {how}", code=r.status_code, text=r.text[:200], how=way(f"alice connect {name}")))
    return _save(name, _json(r), keep_refresh=rt)


PASSING = (429, 500, 502, 503, 504)  # the service's trouble, not the sign-in's


def _post_patiently(url: str, data: dict[str, str]) -> Any:
    """Ask for a new token, again after a pause while the network or the service is in trouble."""
    for wait in (*RETRY_AFTER, None):
        try:
            r = _token_request(url, data, timeout=15)
        except Exception as e:  # noqa: BLE001
            if wait is None:
                raise OAuthError(_("could not refresh the token: {error}", error=e)) from e
        else:
            if wait is None or r.status_code not in PASSING:
                return r
        _sleep(wait)
    raise AssertionError("the last try returns or raises")


def renewed(auth: Auth, name: str, client_id: str, client_secret: str, refused: str) -> str:
    """A fresh access token after a service answered 401 to `refused`, or "" when there is none to be had: a service can
    end an access token before its time, and that alone is no reason to sign in again. Raises OAuthError."""
    row = store.get(name)
    if row.get("access_token") and row["access_token"] != refused and not store.expired(row):
        return str(row["access_token"])  # renewed since the request went out
    if not row.get("refresh_token") or not client_id:
        return ""
    return str(refresh(auth, name, client_id, client_secret)["access_token"])


def _fingerprint(token: str) -> str:
    """Short digest rather than the token itself: identifies which token the dead marker belongs to."""
    import hashlib

    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def needs_sign_in(name: str) -> bool:
    """Whether refresh token was rejected by provider (until re-authenticated)."""
    row = store.get(name)
    rt = str(row.get("refresh_token") or "")
    return bool(rt) and row.get("refresh_dead") == _fingerprint(rt)


def newly_ended() -> list[str]:
    """Connections whose sign-in ended and that the user hasn't been told about: what works in the background (mail
    notices, feeds) stops without a word otherwise. Each is named once."""
    out = []
    for name in store.names():
        dead = store.get(name).get("refresh_dead")
        if dead and needs_sign_in(name) and store.get(name).get("ended_told") != dead:
            store.save(name, ended_told=dead)
            out.append(name)
    return out


GOOGLE_CONNECTIONS = ("google_", "gmail:")  # Connections using Google's OAuth client


def dead_message(name: str, why: str = "") -> str:
    if name.startswith("mcp:"):
        return _("{name}: the sign-in is invalid. Sign in again in Settings → ALICE → Tools → MCP servers.", name=name[4:])
    cmd = (f"alice connect gmail --account {name[len('gmail:'):]}" if name.startswith("gmail:")
           else f"alice connect {name}")
    text = _("{name}: the sign-in is invalid; sign in again (the provider doesn't accept the refresh token{why}). ALICE "
             "can't renew it itself. Connect again: {cmd}.", name=name, why=f": {why}" if why else "", cmd=way(cmd))
    if name.startswith(GOOGLE_CONNECTIONS) and not store.get(name).get("shared"):
        from alice.setup_google import PUBLISH_STEP, STEPS

        text += _(" If this happens every week, the OAuth app in Google Cloud is still in 'Testing', where Google ends "
                  "every sign-in after 7 days: open {url}, press 'Publish app' so that it says 'In production', then "
                  "connect once more.", url=STEPS[PUBLISH_STEP][1])
    return text


def _json(r: Any) -> dict[str, Any]:
    # Callers only catch OAuthError: a token endpoint answering with HTML or an empty body (a proxy's error page,
    # a misconfigured token_url) raised JSONDecodeError past them. The body is not echoed: it may hold a token.
    try:
        body = r.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise OAuthError(_("the token response is not JSON (HTTP {code})", code=r.status_code))
    return body


def _save(name: str, body: dict[str, Any], keep_refresh: str = "") -> dict[str, Any]:
    access = str(body.get("access_token") or "")
    if not access:
        # Only the provider's error text or the field names: the whole body may carry a refresh or id token.
        detail = str(body.get("error_description") or body.get("error") or ", ".join(sorted(map(str, body))))
        raise OAuthError(_("the response has no access_token: {detail}", detail=detail[:200]))
    expires_in = float(body.get("expires_in") or 0)
    row = {"access_token": access, "token_type": str(body.get("token_type") or "Bearer"),
           "scope": str(body.get("scope") or ""), "obtained_at": time.time(),
           "expires_at": time.time() + expires_in if expires_in else 0.0,
           "refresh_token": str(body.get("refresh_token") or keep_refresh)}
    store.save(name, **row)
    return row
