"""Continue with Google: OpenID Connect, authorization code with PKCE (RFC 7636, RFC 9700), for the sign-in page.

The server is a confidential client: the browser goes to Google with a state, a nonce and a code challenge, comes back
with a code, and the server exchanges it over TLS with its own secret. The ID token is checked with PyJWT against
Google's published keys: signature, audience, issuer, time and nonce. Google's user is `sub`, never the address. Only
the scopes openid and email are asked for, and no Google token is kept.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jwt

from alice.account.settings import Google

# https://accounts.google.com/.well-known/openid-configuration
AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
KEYS = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ["https://accounts.google.com", "accounts.google.com"]
TIMEOUT = 10
MAX_ANSWER = 64 * 1024


class GoogleError(Exception):
    pass


@dataclass(frozen=True)
class Flow:
    """What one trip to Google needs to be checked when it comes back. It stays on the server."""

    state: str
    nonce: str
    verifier: str


@dataclass(frozen=True)
class Person:
    sub: str
    email: str  # verified by Google, or ""
    owns_email: bool  # Google runs this mailbox, so its word on who has it is as good as a mailed code


def _post(url: str, fields: dict[str, str]) -> dict[str, Any]:
    request = urllib.request.Request(url, urllib.parse.urlencode(fields).encode(), method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded",
                                              "Accept": "application/json"})
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as r:  # noqa: S310 - https, fixed above
            data = json.loads(r.read(MAX_ANSWER))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise GoogleError(f"Google didn't take the code ({type(e).__name__})") from None
    if not isinstance(data, dict):
        raise GoogleError("Google answered something unexpected")
    return data


class GoogleSignIn:
    def __init__(self, settings: Google, redirect: str, post: Callable[[str, dict[str, str]], dict[str, Any]] = _post,
                 key: Callable[[str], Any] | None = None):
        self.settings, self.redirect = settings, redirect
        self._post = post
        self._keys = jwt.PyJWKClient(KEYS, cache_keys=True, timeout=TIMEOUT) if key is None else None
        self._key = key or (lambda token: self._keys.get_signing_key_from_jwt(token).key)  # type: ignore[union-attr]

    def begin(self, lang: str = "") -> tuple[Flow, str]:
        flow = Flow(secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(64))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).decode().rstrip("=")
        fields = {"client_id": self.settings.client_id, "redirect_uri": self.redirect, "response_type": "code",
                  "scope": "openid email", "state": flow.state, "nonce": flow.nonce, "code_challenge": challenge,
                  "code_challenge_method": "S256", "prompt": "select_account"}
        if lang in ("tr", "en"):
            fields["hl"] = lang
        return flow, AUTHORIZE + "?" + urllib.parse.urlencode(fields)

    def finish(self, flow: Flow, state: str, code: str) -> Person:
        """The person Google says this is. GoogleError for anything that doesn't check out."""
        if not hmac.compare_digest(flow.state.encode(), state.encode()) or not 1 <= len(code) <= 2048:
            raise GoogleError("the answer isn't for this sign-in")
        answer = self._post(TOKEN, {"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect,
                                    "client_id": self.settings.client_id, "client_secret": self.settings.client_secret,
                                    "code_verifier": flow.verifier})
        token = answer.get("id_token")
        if not isinstance(token, str):
            raise GoogleError("Google sent no ID token")
        try:
            claims = jwt.decode(token, self._key(token), algorithms=["RS256"], audience=self.settings.client_id,
                                issuer=ISSUERS, leeway=60,
                                options={"require": ["exp", "iat", "iss", "aud", "sub"], "strict_aud": True})
        except jwt.PyJWTError as e:
            raise GoogleError(f"the ID token doesn't check out ({type(e).__name__})") from None
        nonce, sub = claims.get("nonce"), claims.get("sub")
        if not isinstance(nonce, str) or not hmac.compare_digest(nonce.encode(), flow.nonce.encode()):
            raise GoogleError("the ID token is for another sign-in")
        if not isinstance(sub, str) or not 1 <= len(sub) <= 255:
            raise GoogleError("the ID token names nobody")
        email = claims.get("email") if claims.get("email_verified") is True else ""
        email = email if isinstance(email, str) else ""
        owns = email.lower().endswith("@gmail.com") or (bool(email) and isinstance(claims.get("hd"), str))
        return Person(sub, email, owns)
