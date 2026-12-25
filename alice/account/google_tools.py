"""One Google client for everybody who uses ALICE (alice/connect/shared_google.py), so nobody has to make a project of
their own in Google Cloud.

Google sends the browser back to the person's own computer, and the PKCE secret of that sign-in is made there. Only the
last step needs the client's secret, which may not travel with an open program: the computer sends the code (later the
refresh token) here, this server adds the secret, asks Google, and hands the answer back. Nothing of it is kept, logged
or put into an error."""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from alice.account.google import MAX_ANSWER, TIMEOUT, TOKEN

if TYPE_CHECKING:
    from alice.account.api import AccountAPI

PATH = "/v1/google/token"
PER_HOUR = 240  # from one address: a sign-in renews once an hour, and many people can share an address
HOME = re.compile(r"http://127\.0\.0\.1:[0-9]{1,5}/callback")  # nowhere but the computer the sign-in began on
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
PASSED_ON = ("access_token", "refresh_token", "expires_in", "scope", "token_type", "error", "error_description")

Post = Callable[[dict[str, str]], tuple[int, dict[str, Any]]]


def _post(fields: dict[str, str]) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(TOKEN, urllib.parse.urlencode(fields).encode(), method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as r:  # noqa: S310 - https, fixed above
            status, raw = r.status, r.read(MAX_ANSWER)
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read(MAX_ANSWER)
    except (urllib.error.URLError, OSError):
        return 503, {}
    try:
        answer = json.loads(raw)
    except ValueError:
        return 502, {}
    return status, answer if isinstance(answer, dict) else {}


def fields(data: dict[str, Any]) -> dict[str, str] | None:
    """What goes to Google of what a computer asked for, or None when it isn't one of the two questions this is for."""
    def text(key: str) -> str:
        value = data.get(key)
        return value if isinstance(value, str) and 0 < len(value) <= 2048 else ""

    if data.get("grant_type") == "refresh_token" and text("refresh_token"):
        return {"grant_type": "refresh_token", "refresh_token": text("refresh_token")}
    if data.get("grant_type") == "authorization_code" and text("code") and HOME.fullmatch(text("redirect_uri")) \
            and VERIFIER.fullmatch(text("code_verifier")):
        return {"grant_type": "authorization_code", **{k: text(k) for k in ("code", "redirect_uri", "code_verifier")}}
    return None


class GoogleTools:
    def __init__(self, api: AccountAPI, post: Post = _post):
        self.api, self.post = api, post

    def routes(self) -> dict[tuple[str, str], Callable[..., Any]]:
        return {("POST", PATH): self._token} if self.api.settings.google_tools else {}

    def offered(self) -> dict[str, Any]:
        """For /v1/server: the client's public half and what it is allowed for."""
        s = self.api.settings.google_tools
        return {"google_tools": {"client_id": s.client_id, "services": list(s.services)}} if s else {}

    def _token(self, method, path, headers, body, data, address) -> Any:
        from alice.account import store
        from alice.account.api import Response, _Fail

        s = self.api.settings.google_tools
        assert s is not None
        asked = fields(data)
        if asked is None:
            raise _Fail(400, "Bad request.")
        if not self.api.store.attempt("google-tools", address[:64], PER_HOUR, 3600):
            raise store.LimitError()
        status, answer = self.post({**asked, "client_id": s.client_id, "client_secret": s.client_secret})
        if answer.get("error") == "invalid_client":  # the owner's mistake: said here, and no news about the person's sign-in
            print("[server.google_tools]: Google doesn't accept this client", flush=True)
            return Response(503, {"error": "ALICE's own Google client isn't working right now."})
        return Response(status, {k: answer[k] for k in PASSED_ON if k in answer})
