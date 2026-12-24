"""What the account API serves besides JSON: ALICE's own sign-in page, the passkey page, Google's way back, the text on
what the server keeps, and /.well-known/assetlinks.json for the Android app.

The pages are a few static files of the app, answered only for the server's own public name, with a strict
Content-Security-Policy (scripts, styles and requests from the same origin only; no framing, no forms, no base tag).
A server without a public name (a test on this machine) serves the sign-in page on its loopback address.
"""

from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING

from alice.account import link
from alice.i18n import catalog

if TYPE_CHECKING:
    from alice.account.api import AccountAPI

_STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
_PASSKEYS = {"/passkeys": "passkeys.html"} | {"/passkeys/" + name: name for name in (
    "account.js", "passkeys.js", "passkey-page.js", "i18n.js", "atelier.css", "passkeys.css",
)}
_ACCOUNT = {link.PAGE: "account.html"} | {link.FILES + "/" + name: name for name in (
    "account-page.js", "account-page.css", "old-browser.js", "i18n.js", "atelier.css", "icon.png", "Geist.woff2",
    "SourceSerif4-latin.woff2", "SourceSerif4-latin-ext.woff2",
)}
_CODE = Path(__file__).resolve().parent
# The files whose strings each page needs from the catalog: its own, and those of the server whose refusals it shows.
_TEXT = {"passkeys.html": (_STATIC / "passkeys.html", _STATIC / "passkey-page.js"),
         "account.html": (_STATIC / "account.html", _STATIC / "account-page.js",
                          *(_CODE / f"{name}.py" for name in ("api", "link", "passkeys", "passwords", "store")))}
_TYPES = {".js": "text/javascript; charset=utf-8", ".html": "text/html; charset=utf-8",
          ".css": "text/css; charset=utf-8", ".png": "image/png", ".woff2": "font/woff2"}
_KEPT = {".png", ".woff2"}  # may stay in the browser's cache
# {here}: only its own files and requests, not whatever else lies at this address (the site, ALICE and what she made)
_CSP = ("default-src 'none'; script-src {here}/account/page/; style-src {here}/account/page/; connect-src {here}/account/v1/; "
        "img-src {here}/account/; font-src {here}/account/page/; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
_CSP_PASSKEYS = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; font-src 'self'; "
                 "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Where the pages were, and what an older app makes of an address with a path: the part after # stays with the browser.
_MOVED = {"/account": link.PAGE, "/account/": link.PAGE, "/account/account": link.PAGE, "/account/account/signin": link.PAGE,
          "/privacy": "/account/privacy"}
ASSETLINKS = "/.well-known/assetlinks.json"
PRIVACY = "/account/privacy"


@lru_cache(maxsize=4)
def _strings(page: str) -> str:
    """The Turkish catalog, only the strings this page uses, as its i18n block."""
    text = "".join(file.read_text(encoding="utf-8") for file in _TEXT[page])
    text = re.sub(r'"\s*\n\s*"', "", text)  # a string written over two lines
    strings = {k: v for k, v in catalog("tr").items() if json.dumps(k, ensure_ascii=False) in text or f">{k}<" in text}
    return json.dumps({"lang": "tr", "catalog": strings}, ensure_ascii=False).replace("<", "\\u003c")


def _translated(page: str, body: bytes) -> bytes:
    return body.replace(b'lang="en"', b'lang="tr"').replace(b"{}", _strings(page).encode(), 1)


def _notice(text: str) -> bytes:
    """The server owner's own text (settings.notice), as a page that needs no script."""
    parts = "".join(f"<p>{html.escape(p.strip())}</p>" for p in text.split("\n\n") if p.strip())
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>ALICE Lumière</title>'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<link rel="stylesheet" href="{link.FILES}/atelier.css">'
            f'<link rel="stylesheet" href="{link.FILES}/account-page.css"></head>'
            f'<body><main class="ap-notice"><h1>ALICE Lumière</h1>{parts}</main></body></html>').encode()


def _send(handler: BaseHTTPRequestHandler, status: int, payload: bytes, kind: str, extra: dict[str, str]) -> None:
    handler.send_response(status)
    if kind:
        handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(len(payload)))
    # The opener policy differs on purpose from the "same-origin" of ALICE's and the site's pages at this address
    # (web.py): two that differ never hold on to each other, whichever opened which.
    for name, value in {"Cache-Control": "no-store", "Strict-Transport-Security": "max-age=31536000",
                        "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                        "Cross-Origin-Opener-Policy": "same-origin-allow-popups", "Cross-Origin-Resource-Policy": "same-origin", **extra}.items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(payload)


def serve(handler: BaseHTTPRequestHandler, api: AccountAPI, address: str) -> bool:
    """Answer a GET for a page or one of its files; False when it is something else."""
    path, _, query = handler.path.partition("?")
    host = api.links.host or (api.passkeys.host if api.passkeys else "")
    asked = handler.headers.get("Host", "").lower().removesuffix(":443")
    if host and asked != host:
        # A former name of this server: its pages moved with it. The part after # (a sign-in's link) stays with the browser.
        if asked in api.settings.former_hosts and (path in ("/", PRIVACY) or path in _MOVED or path in _ACCOUNT or path in _PASSKEYS
                                                   or path.split("/")[1] == "lumiere"):
            _send(handler, 302, b"", "", {"Location": f"https://{host}{_MOVED.get(path, path)}"})
            return True
        return False
    csp = _CSP.replace("{here}", f"https://{host}" if host else f"http://{asked}")
    if path == link.BACK:
        headers = {k.lower(): v for k, v in handler.headers.items()}
        _send(handler, 302, b"", "", {"Location": api.links.google_back(query, headers, address[:64])})
        return True
    if path == "/":
        _send(handler, 302, b"", "", {"Location": "/lumiere" if api.web is not None else link.PAGE})
        return True
    if path in _MOVED:
        _send(handler, 302, b"", "", {"Location": _MOVED[path]})
        return True
    if path == PRIVACY and api.settings.notice:
        _send(handler, 200, _notice(api.settings.notice), "text/html; charset=utf-8", {"Content-Security-Policy": csp})
        return True
    if path == link.LOGO and api.settings.google and api.settings.google.logo:
        logo = api.settings.google.logo
        kind = "image/png" if logo.startswith(b"\x89PNG") else "image/svg+xml"
        _send(handler, 200, logo, kind, {"Content-Security-Policy": csp, "Cache-Control": "max-age=86400"})
        return True
    if path == ASSETLINKS and api.passkeys:
        links = api.passkeys.assetlinks()
        if links is None:
            return False
        _send(handler, 200, json.dumps(links).encode(), "application/json", {})
        return True
    # /passkeys keeps a device's keys in the browser, so it has an address to itself or isn't there
    name = _ACCOUNT.get(path) or (_PASSKEYS.get(path) if api.passkeys and api.web is None else None)
    if name is None:
        return False
    file = _STATIC / name
    payload = file.read_bytes()
    if file.suffix == ".html" and handler.headers.get("Accept-Language", "").lower().startswith("tr"):
        payload = _translated(name, payload)
    extra = {"Cache-Control": "public, max-age=86400"} if file.suffix in _KEPT else {}
    _send(handler, 200, payload, _TYPES[file.suffix], {"Content-Security-Policy": csp if path in _ACCOUNT else _CSP_PASSKEYS, **extra})
    return True
