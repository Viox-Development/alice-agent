"""What the account API serves besides JSON (#1054): the passkey page for a phone or desktop browser, and
/.well-known/assetlinks.json for the Android app.

The page is a few static files of the app, answered only for the server's own public name, with a strict
Content-Security-Policy (scripts, styles and requests from the same origin only; no framing, no forms, no base tag).
"""

from __future__ import annotations

import json
from functools import lru_cache
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING

from alice.i18n import catalog

if TYPE_CHECKING:
    from alice.account.passkeys import Passkeys

_STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
_ASSETS = {"/passkeys/" + name: name for name in (
    "account.js", "passkeys.js", "passkey-page.js", "i18n.js", "atelier.css", "passkeys.css",
)}
_ASSETS["/passkeys"] = "passkeys.html"
_TYPES = {".js": "text/javascript", ".html": "text/html", ".css": "text/css"}
_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
ASSETLINKS = "/.well-known/assetlinks.json"


@lru_cache(maxsize=1)
def _client_text() -> str:
    return "".join((_STATIC / name).read_text(encoding="utf-8") for name in ("passkeys.html", "passkey-page.js"))


def _translated(page: bytes) -> bytes:
    """The Turkish catalog, only the strings this page uses, in the page's i18n block."""
    text = _client_text()
    strings = {k: v for k, v in catalog("tr").items() if json.dumps(k, ensure_ascii=False) in text or f">{k}<" in text}
    data = json.dumps({"lang": "tr", "catalog": strings}, ensure_ascii=False).replace("<", "\\u003c")
    return page.replace(b'lang="en"', b'lang="tr"').replace(b"{}", data.encode(), 1)


def serve(handler: BaseHTTPRequestHandler, passkeys: Passkeys) -> bool:
    """Answer a GET for the page, its files or assetlinks.json; False when it is something else."""
    path = handler.path.split("?", 1)[0]
    if handler.headers.get("Host", "").lower() not in (passkeys.host, passkeys.host + ":443"):
        return False
    if path == ASSETLINKS:
        links = passkeys.assetlinks()
        if links is None:
            return False
        payload, kind = json.dumps(links).encode(), "application/json"
    elif path in _ASSETS:
        file = _STATIC / _ASSETS[path]
        payload, kind = file.read_bytes(), _TYPES[file.suffix] + "; charset=utf-8"
        if file.suffix == ".html" and handler.headers.get("Accept-Language", "").lower().startswith("tr"):
            payload = _translated(payload)
    else:
        return False
    handler.send_response(200)
    handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Strict-Transport-Security", "max-age=31536000")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    if path != ASSETLINKS:
        handler.send_header("Content-Security-Policy", _CSP)
    handler.end_headers()
    handler.wfile.write(payload)
    return True
