"""Signing in with OpenRouter, for a model key without copying one (https://openrouter.ai/docs/guides/overview/auth/oauth).

The person allows it on OpenRouter's page, which sends them back with a code; with the PKCE secret that never left this
ALICE the code becomes a key of theirs, which their own OpenRouter credit pays for. The key is then one like any other:
kept where a pasted one is (AppState.add_key), and shown and taken back on OpenRouter's own keys page. OpenRouter knows
no app by an id, so nobody has to register anything."""

from __future__ import annotations

import urllib.parse
from typing import Any

from alice.connect.oauth import OAuthError
from alice.i18n import _

NAME, LABEL, KEY = "openrouter", "OpenRouter", "OPENROUTER_API_KEY"
PAGE = "https://openrouter.ai/auth"
EXCHANGE = "https://openrouter.ai/api/v1/auth/keys"


def permission_url(redirect: str, state: str, challenge: str) -> str:
    """OpenRouter's page. It sends the person back to `redirect` with the code and the state; with neither when they say no."""
    return PAGE + "?" + urllib.parse.urlencode({
        "callback_url": redirect, "code_challenge": challenge, "code_challenge_method": "S256", "state": state, "key_label": "ALICE Lumière"})


def key_for(code: str, verifier: str) -> str:
    """The key for a code. Raises OAuthError, which never repeats an answer that may hold the key."""
    import httpx

    try:
        r = httpx.post(EXCHANGE, json={"code": code, "code_verifier": verifier, "code_challenge_method": "S256"},
                       headers={"Accept": "application/json"}, timeout=30)
        body: Any = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OAuthError(_("could not get the key from OpenRouter: {error}", error=type(e).__name__)) from None
    if r.status_code != 200:
        said = body.get("error") if isinstance(body, dict) else None
        said = said.get("message") if isinstance(said, dict) else said
        raise OAuthError(_("could not get the key from OpenRouter: {error}", error=str(said or f"HTTP {r.status_code}")[:200]))
    key = body.get("key") if isinstance(body, dict) else None
    if not isinstance(key, str) or not key.startswith("sk-or-") or not key.isascii() or not key.isprintable() or len(key) > 500:
        raise OAuthError(_("could not get the key from OpenRouter: {error}", error=_("the answer has no key")))
    return key
