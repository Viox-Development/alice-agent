"""What ALICE on the web (web.py) lets through between a browser and its person's ALICE, in tables.

A person's ALICE runs what they and their models tell her to, so nothing she sends is trusted: only these headers of hers
reach the browser, and everything of hers is a document without a home. If a browser shows it as a page, it has no
origin, so it can't read the app, its cookie or its API.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from alice.app.statics import CSP

BASE = "/lumiere"  # where ALICE in a browser lies at this server's address; the public site lies around her
# Her pages, each at an address of its own (static/web-address.js knows what each one opens). Whatever else lies under
# /lumiere is the site's or one of web.py's own.
_PART = r"(?!(?i:\.|%2e){1,2}(?:/|$))[A-Za-z0-9._~%!$'()*+,;=:@-]{1,300}"
PAGES = re.compile(rf"/lumiere(?:/(?:chat|cloud|scenes|focus|prism|memory|settings|computer)(?:/{_PART}){{0,12}})?|/account(?:/devices)?")


def _(text: str) -> str:
    """Marks a text for the translations. Each reader gets it in their own language (web.py), not in this process's."""
    return text


# ------------------------------------------------------------------------------------------------ what a page may call
@dataclass(frozen=True)
class Refused:
    """The page shows `error`; `code` is for the page's own use. more: fields the page already understands."""

    code: str
    error: str
    more: tuple[tuple[str, object], ...] = ()


OWN_COMPUTER = Refused("needs_pc", _("This needs ALICE on your own computer. Install her there and sign in to the same account."))
SERVER = Refused("server", _("Whoever runs this server takes care of that."))
SIGN_IN = Refused("not_on_web", _("Signing in to that service isn't possible in the browser yet. An API key works here."))
BY_SERVER = Refused("foreign", _("Not found."))  # what only this server asks her
NO_PROGRAM = Refused("needs_pc", _("ALICE runs on a server here, so no program can open this. Download it instead."), (("no_app", True),))

# Everything under /api/ goes to the person's own ALICE, except what is in these tables: what the account server knows
# better ("account", "cloud", "push", "connect": answered in web.py), a fixed answer, or a refusal. A path that ends with "/" stands for
# everything under it. The longest entry that fits counts.
Rule = str | dict | Refused
GET: dict[str, Rule] = {
    "/api/account": "account",
    "/api/cloud/": "cloud",
    "/api/push": "push",  # notifications of this browser (push.py)
    "/api/update": {"available": False},
    "/api/remote/": OWN_COMPUTER,  # the screen, the windows and the programs of a computer
    "/api/remote/status": "",  # what she is doing: hers to say
    "/api/web/": SERVER,  # what the account server asks her (webapps.py)
}
POST: dict[str, Rule] = {
    "/api/account/action": "account",
    "/api/cloud/": "cloud",
    "/api/push": "push",
    "/api/report": "report",  # an answer the person reported is for whoever runs this server
    "/api/update/": SERVER,
    "/api/update/check": {"available": False},
    "/api/remote/": OWN_COMPUTER,
    "/api/open": OWN_COMPUTER,  # opens a browser where ALICE runs; the page opens a link itself
    "/api/reveal": NO_PROGRAM,
    "/api/voice/enroll": OWN_COMPUTER,  # listens to the microphone of the machine ALICE runs on
    "/api/live/open": OWN_COMPUTER,
    "/api/once": OWN_COMPUTER,
    "/api/live/attach": OWN_COMPUTER,
    "/api/live/voice/": OWN_COMPUTER,
    "/api/connect/auth": "connect",  # the service comes back to this server (connect_return.py)
    "/api/connect/web": BY_SERVER,
    "/api/web/": BY_SERVER,
    "/api/cliproxy/": SIGN_IN,
}


def rule(method: str, path: str) -> Rule:
    """"" when the person's ALICE answers."""
    table = GET if method == "GET" else POST
    fits = [k for k in table if k == path or (k.endswith("/") and path.startswith(k))]
    return table[max(fits, key=len)] if fits else ""


# ----------------------------------------------------------------------------------------------------------- headers
_PLAIN = re.compile(r"[\x20-\x7e]{0,2000}")
_NUMBER = re.compile(r"[0-9]{1,18}")
ASKED = ("Content-Type", "Accept", "Range", "X-Alice-Client")  # of the browser's request, to her
ANSWERED = {  # of her answer, to the browser
    "Content-Type": re.compile(r"[a-z]+/[A-Za-z0-9.+-]+(; ?charset=[A-Za-z0-9-]+)?"), "Content-Length": _NUMBER,
    "Content-Disposition": re.compile(r"(inline|attachment)(; [\x20-\x7e]{0,1500})?"),
    "Content-Range": re.compile(r"bytes [0-9*/-]{1,60}"), "Accept-Ranges": re.compile(r"bytes|none"),
    "X-Alice-Api-Version": _NUMBER,
}


def picked(headers, table) -> dict[str, str]:
    """The headers of `table` with a value of the shape they must have; a value with a line break in it never has."""
    out = {}
    for name in table:
        value = headers.get(name)
        shape = table[name] if isinstance(table, dict) else _PLAIN
        if isinstance(value, str) and shape.fullmatch(value):
            out[name] = value
    return out


# ------------------------------------------------------------------------------------------------------- the browser's
def page_policy(origin: str, phone: bool) -> str:
    """The app's own policy (statics.py), narrower where the web needs it: a script or a style only from /lumiere/static/,
    which is the server's own copy, because /lumiere/api/ carries whatever ALICE made; frames only of what comes sandboxed;
    requests only to /lumiere/api/, so that this page has no way to the account's sign-in, which lies at the same address."""
    out, static, asks = CSP, f"{origin}{BASE}/static/", f"{origin}{BASE}/api/"
    for old, new in (("script-src 'self'", f"script-src {static}"), ("style-src 'self'", f"style-src {static}"),
                     ("font-src 'self'", f"font-src {static}"), ("worker-src 'self'", f"worker-src {static}"),
                     ("connect-src 'self'", f"connect-src {static} {asks}"), ("media-src 'self'", f"media-src {asks}"),
                     ("frame-src 'self'", f"frame-src {origin}{BASE}/preview/ {asks}file_get")):
        if old not in out:
            raise RuntimeError(f"the app's policy changed: {old}")  # never weaker unseen: a test loads this
        out = out.replace(old, new)
    # the phone page has a manifest (a place on the home screen) and shows files from blob: addresses it made
    img = f"img-src {static} {asks} data:"
    return out.replace("img-src 'self' data:", f"manifest-src {origin}{BASE}/; {img} blob:" if phone else img)


def site_policy(origin: str) -> str:
    """For the public site's page that web.py sends to someone signed out: what the site has everywhere (Caddy sends the
    same, scripts/deploy_oracle.sh)."""
    static = f"{origin}/static/"
    return (f"default-src 'none'; script-src {static}; style-src {static}; style-src-attr 'unsafe-inline'; img-src {static}; "
            f"font-src {static}; media-src {static}; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


# On everything of hers. "sandbox" without allow-same-origin is what takes the origin away; no part of an answer of hers
# can take it back, because her own policy header isn't passed on.
BARE = "default-src 'none'; frame-ancestors 'none'; sandbox"
_ACTIVE = "sandbox allow-scripts allow-forms allow-popups allow-modals; base-uri 'none'; frame-ancestors {origin}"


def shown(origin: str) -> str:
    """For a page she made that the person opens (a file with inline=1, a project's site): its scripts run, away from the
    app's origin, and only the app may frame it."""
    return _ACTIVE.format(origin=origin)


# Where a browser may put what it gets from /api/. Never into a script, a style or a worker, which would run in the app's
# origin; into a page of its own or a frame only a file the person opens.
OPENS = ("/api/file_get", "/api/own/get")
DATA = {"", "empty", "image", "audio", "video"}
OPENED = DATA | {"document", "iframe"}
PERMISSIONS = ("camera=(self), microphone=(self), display-capture=(self), geolocation=(), payment=(), usb=(), serial=(), hid=(), "
               "publickey-credentials-get=(), publickey-credentials-create=()")
