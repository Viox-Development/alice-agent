"""ALICE Lumière in a browser, at https://<public_host>/lumiere ([server.web] in the server's settings; off without it).

The page is the app's own (alice/app/static), sent from this server's copy. What it asks under /lumiere/api/ goes on to
the person's own ALICE (webapps.py), over a socket nobody else reaches. This file stands between the two:

* A session (browsers.py) in an HttpOnly cookie, SameSite=Strict, says whose ALICE that is. No request can name another.
* Whatever changes something also needs the page's own token (X-Alice-Token) and the page's own Origin. A GET with
  Sec-Fetch-Site needs to say same-origin. The key of the person's ALICE never leaves this server.
* Nothing ALICE sends is trusted (web_rules.py): a few headers pass, and what she sends can't run as this address.

Signing in happens on the account page (link.py), which sends the browser back here with a code that works once and only
together with the secret this browser got when it began (PKCE).

One address holds the public site, this and the account page, as their owner wants it. A browser keeps things apart by
address and not by path, so the paths are kept apart here: each page may load and ask only what lies under its own part
(the Content-Security-Policy of each), the sign-in page can't be framed or reached from a page that opened it
(Cross-Origin-Opener-Policy), only it may ask for a passkey (Permissions-Policy), and what ALICE made never runs as this
address at all.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import re
import secrets
import selectors
import socket
import sys
import threading
import time
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alice import hosts
from alice.account import connect_return, crypto, store, webapps
from alice.account import web_rules as rules
from alice.account.browsers import OWN, Browser, Browsers, csrf, is_phone, name_of
from alice.account.link import FRESH, PAGE, TTL
from alice.account.plans import Plans
from alice.account.push import Push, PushError
from alice.account.second import new_codes
from alice.account.web_rules import BASE, PAGES
from alice.app.statics import _page, static_answer
from alice.i18n import catalog, languages
from alice.sync.logins import marked_keys

if TYPE_CHECKING:
    from alice.account.api import AccountAPI
    from alice.account.settings import Web as Settings

MAX_BODY = 32_000_000  # what the app takes (alice/app/server.py)
ANSWER = 600.0  # seconds ALICE has for an answer: some wait for a model
LIVE = 5.0  # an open stream looks this often whether its session is over (a revocation here ends it at once)
PIECE = 64 * 1024
# Sent by an open tab on its own: not a sign that its person is there.
BY_ITSELF = {"/api/focus", "/api/feed/tick", "/api/client_error", "/api/live/theme"}
BACK = "/signin/return"  # link.WEB_BACK without /lumiere
ADD = "add"  # in the sign-in's cookie: this trip to the account page brings another way to sign in, not a session
_API = re.compile(r"/api/[A-Za-z0-9_/-]{1,200}")  # nothing that the app's own parser could read as another path
_PREVIEW = re.compile(r"/preview/([A-Za-z0-9_-]{8,100})/([\x21-\x7e]{0,2000})")
_QUERY = re.compile(r"[\x21\x22\x24-\x7e]{0,8000}")
# The phone page on a phone's home screen. The same for everyone: no key, no account.
MANIFEST = {
    "id": BASE, "name": "ALICE Lumière", "short_name": "ALICE", "start_url": BASE, "scope": BASE, "display": "standalone",
    "background_color": "#191919", "theme_color": "#191919",
    "icons": [{"src": BASE + "/static/alice.png", "sizes": "256x256", "type": "image/png", "purpose": p} for p in ("any", "maskable")]}
_JSON = "application/json; charset=utf-8"
_HTML = "text/html; charset=utf-8"


def _(text: str) -> str:
    """Marks a text for the translations; _say() translates it for the reader."""
    return text


def _say(lang: str, text: str) -> str:
    return catalog(lang).get(text, text)


class _Refuse(Exception):
    def __init__(self, status: int, code: str, text: str, **more: Any):
        super().__init__(text)
        self.status, self.code, self.more = status, code, more


SIGNED_OUT = _("You were signed out. Load the page to sign in again.")
FOREIGN = _("This has to come from ALICE's own page. Load it again.")
FULL = _("Every place on this server is taken right now. Try again in a few minutes.")
GAVE_WAY = _("Your place went to somebody else who was waiting, because every place on this server is taken. Your chats are kept. "
             "Try again in a few minutes.")
DOWN = _("Your ALICE didn't start. Try again in a minute.")
WRONG = _("Something went wrong on the server.")
BUSY = _("Too much at once. Try again in a moment.")
WORKING = {"busy": _("ALICE is working on something right now. A restart breaks it off where it is."),
           "commands": _("A program that ALICE started is still running. A restart ends it."),
           "silent": _("ALICE doesn't answer, so nobody can say whether she is working. A restart breaks off whatever it is.")}
RESTARTS = 10  # in ten minutes, a refused one included


def _ready(socks: list[Any], seconds: float) -> list[Any]:
    """Those with something to read, or at their end. Not select.select(): it takes no socket past the 1024th."""
    with getattr(selectors, "PollSelector", selectors.SelectSelector)() as found:
        for sock in socks:
            found.register(sock, selectors.EVENT_READ)
        return [key.fileobj for key, _events in found.select(seconds)]


class _Pace:
    """How much one account may ask in a while: buckets that fill up again evenly. A live call posts its sound about eight
    times a second, a page that opens asks some forty things at once, and an upload comes in pieces of 2 MB as fast as the
    line gives them; a program that asks without end is what this stops."""

    EACH = ((60.0, 900.0), (25e6, 200e6))  # requests and bytes: each second, and at most at once

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._left: dict[str, tuple[float, list[float]]] = {}

    def take(self, account: str, size: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            then, left = self._left.get(account, (now, [most for _rate, most in self.EACH]))
            left = [min(most, x + (now - then) * rate) for x, (rate, most) in zip(left, self.EACH, strict=True)]
            free = left[0] >= 1 and left[1] >= size
            self._left[account] = (now, [left[0] - 1, left[1] - size] if free else left)
            if len(self._left) > 10_000:
                self._left = {a: v for a, v in self._left.items() if now - v[0] < 60}
            return free


class _Streams:
    """The answers on their way to each browser, so that signing one out ends them at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, set[socket.socket]] = {}

    @contextmanager
    def hold(self, browser: str, sock: socket.socket) -> Iterator[None]:
        with self._lock:
            self._open.setdefault(browser, set()).add(sock)
        try:
            yield
        finally:
            with self._lock:
                mine = self._open.get(browser, set())
                mine.discard(sock)
                if not mine:
                    self._open.pop(browser, None)

    def end(self, browser: str) -> None:
        with self._lock:
            for sock in self._open.get(browser, ()):
                try:
                    sock.shutdown(socket.SHUT_RDWR)  # whoever waits on it wakes up and finds it over
                except OSError:
                    pass  # it is over already


_RUNS = re.compile(r"html|xml", re.I)  # of what she sends, the kinds in which something can run (also SVG)


def _whole(h: Any) -> bool:
    """Is it to fill a tab? A browser says so; an older one or a program doesn't, and asks for a page as text/html."""
    return h.headers.get("Sec-Fetch-Dest", "text/html" in (h.headers.get("Accept") or "") and "document") == "document"


def _full(e: webapps.Full) -> _Refuse:
    return _Refuse(503, "full", GAVE_WAY if isinstance(e, webapps.GaveWay) else FULL)


class Web:
    def __init__(self, api: AccountAPI, conf: Settings, root: Path, apps: webapps.WebApps | None = None):
        self.api, self.conf, self.root = api, conf, root
        self.apps = apps or webapps.WebApps(root, conf.running, conf.idle)
        self.apps.planned, self.apps.given, self.apps.known = Plans(api.store), self.given, api.store.exists
        self.apps.marked = self.marked
        self.apps.allowed = lambda account: not hosts.is_limited(account, root)
        self.browsers = Browsers(api.store)
        self._streams, self._pace = _Streams(), _Pace()
        self.push = Push(self.browsers, self.apps, conf.origin)
        self.returns = connect_return.Returns()
        self._previews: dict[str, tuple[Browser, str]] = {}  # address part: (whose, her own key for her projects' sites)
        self._lock = threading.Lock()
        prefix = "__Host-" if conf.secure else ""  # http is development on this machine alone (settings.Web)
        self.cookie, self.begun = prefix + "alice-web", prefix + "alice-signin"
        self._page_policy = {phone: rules.page_policy(conf.origin, phone) for phone in (False, True)}

    def mine(self, host: str | None, target: str) -> bool:
        """Is this request for ALICE in a browser, and not for the account server around her?"""
        path = target.partition("?")[0]
        return (host or "").lower().removesuffix(":443") == self.conf.host and (path.startswith(BASE + "/") or bool(PAGES.fullmatch(path)))

    # Ending sessions ---------------------------------------------------------------------------------------------
    def end(self, account: str, browser: str = "") -> None:
        """Sign one of the account's browsers out, or all of them, and end what it is being sent."""
        gone = [b.id for b in self.browsers.of(account) if browser in ("", b.id)]
        self.browsers.end(account, browser)
        with self._lock:
            self._previews = {k: v for k, v in self._previews.items() if v[0].id not in gone}
        for b in gone:
            self._streams.end(b)

    def forget(self, account: str) -> bool:
        """The account goes away: its sessions, and its ALICE with all she keeps. False: she isn't gone yet."""
        self.end(account)
        return not webapps.home(account, self.root).exists() or self.apps.end(account)

    def given(self, account: str) -> dict[str, Any]:
        """What the account's ALICE is told when she starts (alice/app/web_host.py Given)."""
        name = self.api.store.account_name(account) or ""
        return {"name": "" if re.fullmatch("u-[0-9a-f]{16}", name) else name,  # one that nobody chose
                "limited": hosts.is_refused(account, self.root) if self.conf.new_account_tools else hosts.is_limited(account, self.root)}

    def marked(self, account: str) -> dict[str, Any]:
        """The API keys that the account's computers marked for ALICE in the cloud, for its ALICE in the browser
        (alice/app/pc_keys.py). Never for a browser: web_rules.py keeps every page from asking her for that."""
        keys = marked_keys(hosts.account_home(account, self.root))
        pc = any(d.kind == "pc" and d.state == "approved" for d in self.api.store.devices(account))
        return {"keys": keys if pc else {}, "state": "no_pc" if not pc else "on" if keys else "none"}

    # A request ---------------------------------------------------------------------------------------------------
    def serve(self, h: Any, address: str) -> None:
        """Answer one request (h: api.py's handler) that is mine(). path: without /lumiere, but for her pages."""
        there, _sep, query = h.path.partition("?")
        page = bool(PAGES.fullmatch(there))
        path = there if page else there.removeprefix(BASE)
        browser = None
        h.took = h.begun = False  # the request's body, the answer
        try:
            if not _QUERY.fullmatch(query):
                raise _Refuse(400, "bad_request", _("Bad request."))
            if h.command == "GET" and path.startswith("/static/"):
                fields = urllib.parse.parse_qs(query)
                status, body, headers = static_answer(path[8:], fields.get("v", [""])[0], h.headers)
                if path == "/static/push-worker.js":
                    headers["Content-Security-Policy"] = "default-src 'none'"  # it shows notifications and loads nothing
                self._send(h, status, body, headers.pop("Content-Type", ""), headers)
            elif h.command == "GET" and page:
                self._send_page(h, path, query)
            elif h.command == "GET" and path.endswith("/") and PAGES.fullmatch(there.rstrip("/")):
                self._go(h, there.rstrip("/") + ("?" + query if query else ""))
            elif path in ("/signin", "/signin/start", BACK):
                self._sign_in(h, path, query, address)
            elif h.command == "GET" and path == connect_return.PATH:
                self._connected(h, query)
            elif h.command == "GET" and path == "/app.webmanifest":
                self._send(h, 200, json.dumps(MANIFEST, ensure_ascii=False).encode(), "application/manifest+json",
                           {"Content-Security-Policy": rules.BARE})
            elif h.command == "GET" and path.startswith("/preview/"):
                self._preview(h, path)
            elif _API.fullmatch(path):
                browser = self._who(h, h.command != "GET" and path not in BY_ITSELF)
                self._api(h, browser, path, query, address)
            else:
                raise _Refuse(404, "not_found", _("Not found."))
        except _Refuse as e:
            h.close_connection = True
            size = h.headers.get("Content-Length") or ""
            if h.command == "POST" and not h.took and re.fullmatch("[0-9]{1,4}", size):
                h.rfile.read(int(size))  # a connection closed on bytes nobody read can lose the answer
            lang = browser.lang if browser else self._reads(h)
            asked = h.command == "GET" and not _API.fullmatch(path) and (page or "text/html" in (h.headers.get("Accept") or ""))  # by a person
            if asked or path.startswith("/signin"):
                self._notice(h, e.status, lang, str(e), BASE + "/signin" if path.startswith("/signin") else path if page else BASE)
            else:
                self._json(h, e.status, {"ok": False, "code": e.code, "error": _say(lang, str(e)), **e.more})
        except OSError:
            h.close_connection = True  # it went away, or took too long
        except Exception as e:  # noqa: BLE001 - a bug answers 500, never a dropped connection
            print(f"{h.command} {'/'.join(path.split('/')[:3])[:60]!r} on the web failed: {type(e).__name__}", file=sys.stderr, flush=True)
            h.close_connection = True
            if not h.begun:
                self._json(h, 500, {"ok": False, "code": "internal", "error": _say(self._reads(h), WRONG)})

    # Who is it ---------------------------------------------------------------------------------------------------
    @staticmethod
    def _cookie(h: Any, name: str) -> str:
        for part in (h.headers.get("Cookie") or "").split(";"):
            key, _sep, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def _session(self, h: Any, used: bool = False) -> Browser | None:
        secret = self._cookie(h, self.cookie)
        found = self.browsers.check(secret, used) if secret else None
        if found is not None and hosts.is_closed(found.account, self.root):  # deleted, or being emptied
            self.end(found.account)
            return None
        return found

    def _live(self, browser: Browser) -> bool:
        return self.browsers.live(browser) and not hosts.is_closed(browser.account, self.root)

    def _who(self, h: Any, used: bool) -> Browser:
        found = self._session(h, used)
        if found is None:
            raise _Refuse(401, "signed_out", SIGNED_OUT)
        return found

    def _own_page(self, h: Any) -> bool:
        """Did this server's own page send this? Every browser sends Origin with a POST, and nearly all send the other."""
        return h.headers.get("Origin") == self.conf.origin and h.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"

    @staticmethod
    def _reads(h: Any) -> str:
        """The language of someone we don't know."""
        for part in (h.headers.get("Accept-Language") or "").split(","):
            code = part.split(";")[0].strip().lower().split("-")[0]
            if code in languages():
                return code
        return "en"

    # The pages ---------------------------------------------------------------------------------------------------
    def _send_page(self, h: Any, path: str, query: str) -> None:
        browser = self._session(h, used=True)
        if browser is None:
            # A link on another site leads here: a Strict cookie stays away, so the page asks once more by itself.
            if h.headers.get("Sec-Fetch-Site") == "cross-site":
                return self._again(h, path + ("?" + query if query else ""))
            # What the pages kept in this browser goes with the session, also when it ended while no page was open.
            stale = self._cookie(h, self.cookie) != ""
            clear, cookies = {"Clear-Site-Data": '"storage"' if stale else ""}, (self._set(self.cookie, "", 0, "Strict"),) if stale else ()
            if path == BASE and (intro := self._intro()) is not None:
                return self._send(h, 200, intro, _HTML, {**clear, "Content-Security-Policy": rules.site_policy(self.conf.origin),
                                                         "Referrer-Policy": "strict-origin-when-cross-origin"}, cookies)
            to = "" if path == BASE else "?" + urllib.parse.urlencode({"to": path})
            return self._send(h, 303, b"", "", {**clear, "Location": f"{BASE}/signin{to}"}, cookies)
        # One address for both screens. ?desktop and ?phone are the ways to the other page, as in the app (mode.js).
        asked = urllib.parse.parse_qs(query, True)
        phone = "phone" in asked or (is_phone(h.headers.get("User-Agent") or "") and "desktop" not in asked)
        try:
            self.apps.wake(browser.account, browser.lang)
        except webapps.Full as e:
            raise _full(e) from None
        except webapps.Down:
            raise _Refuse(503, "down", DOWN) from None
        lang = self.apps.language(browser.account)  # after wake(): one that slept can say it now
        if lang in languages() and lang != browser.lang:  # set in her Settings
            self.browsers.speaks(browser.id, lang)
        elif lang not in languages():
            lang = browser.lang
        body = _page("m.html" if phone else "index.html", csrf(self._cookie(h, self.cookie)), lang, hosts.WEB, BASE)
        # Whose page it is, so that what it keeps in the browser is never mixed up between accounts (static/mode.js)
        body = body.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n<meta name="alice-account" '
                            f'content="{html.escape(browser.account)}" data-own="{int(browser.own)}">', 1)
        self._send(h, 200, body.encode(), _HTML, {"Content-Security-Policy": self._page_policy[phone]})

    def _intro(self) -> bytes | None:
        """The public site's page about ALICE Lumière, when this server has the site."""
        try:
            return (self.conf.site / "lumiere" / "index.html").read_bytes() if self.conf.site else None
        except OSError:
            return None  # not built yet, or taken down

    def _again(self, h: Any, there: str) -> None:
        self._send(h, 200, f'<!doctype html><meta http-equiv="refresh" content="0;url={html.escape(there)}">'.encode(), _HTML,
                   {"Content-Security-Policy": "default-src 'none'"})

    def _go(self, h: Any, there: str, cookies: tuple[str, ...] = ()) -> None:
        self._send(h, 303, b"", "", {"Location": there}, cookies)

    def _notice(self, h: Any, status: int, lang: str, text: str, there: str) -> None:
        """One line in place of the page, with a button that tries again."""
        self._lines(h, status, lang, "ALICE Lumière", _say(lang, text),
                    f'<p><a class="at-btn is-p" href="{there}">{html.escape(_say(lang, _("Try again")))}</a></p>')

    def _lines(self, h: Any, status: int, lang: str, title: str, text: str, rest: str, cookies: tuple[str, ...] = (),
               headers: dict[str, str] | None = None) -> None:
        body = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>ALICE Lumière</title>'
                '<meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="/lumiere/static/alice.png">'
                '<link rel="stylesheet" href="/lumiere/static/atelier.css"><link rel="stylesheet" href="/lumiere/static/linked.css">'
                '<script src="/lumiere/static/mode.js"></script></head><body><main>'
                '<img src="/lumiere/static/alice.png" alt="" width="64" height="64">'
                f'<h1 class="at-display">{html.escape(title)}</h1><p class="at-muted">{html.escape(text)}</p>{rest}</main></body></html>')
        policy = self._page_policy[False].replace("form-action 'none'", f"form-action {self.conf.origin}{BASE}/signin/ {self.conf.origin}{PAGE}")
        self._send(h, status, body.encode(), _HTML, {"Content-Security-Policy": policy, **(headers or {})}, cookies)

    # Signing in --------------------------------------------------------------------------------------------------
    def _sign_in(self, h: Any, path: str, query: str, address: str) -> None:
        if h.command == "GET" and path == "/signin":
            to = self._wanted(query)
            if self._session(h) is not None:
                return self._go(h, to or BASE)
            lang = self._reads(h)
            own = html.escape(_say(lang, _("This is my own computer or phone: keep me signed in")))
            go = html.escape(_say(lang, _("Continue with your account")))
            return self._lines(h, 200, lang, "ALICE Lumière", _say(lang, _("Your ALICE, in the browser.")),
                               f'<form method="post" action="{BASE}/signin/start{"?" + urllib.parse.urlencode({"to": to}) if to else ""}"><button class="at-btn is-p">{go}</button>'
                               f'<label class="at-note"><input type="checkbox" name="own" value="1"><span>{own}</span></label></form>',
                               # with "no-referrer" a browser says "Origin: null" for a form, and _begin() takes only this page's
                               headers={"Referrer-Policy": "same-origin"})
        if h.command == "POST" and path == "/signin/start":
            return self._begin(h, query, address)
        if h.command == "GET" and path == BACK:
            return self._back(h, query, address)
        raise _Refuse(404, "not_found", _("Not found."))

    @staticmethod
    def _wanted(query: str) -> str:
        """The page of hers that somebody opened before they were signed in; only ever one of hers."""
        to = urllib.parse.parse_qs(query).get("to", [""])[0]
        return to if PAGES.fullmatch(to) else ""

    def _begin(self, h: Any, query: str, address: str) -> None:
        if not self._own_page(h):
            raise _Refuse(403, "foreign", FOREIGN)
        there, cookie = self._leave(h, "1" if self._body(h, 1000) == b"own=1" else "0", address, to=self._wanted(query))
        self._go(h, there, (cookie,))

    def _leave(self, h: Any, own: str, address: str, browser: Browser | None = None, to: str = "") -> tuple[str, str]:
        """The account page's address and the cookie with what only this browser knows. browser: this session wants
        another way to sign in to its account (own: ADD) instead of a session. to: the page to open in the end."""
        verifier, state = secrets.token_urlsafe(32), secrets.token_urlsafe(16)
        try:
            link = self.api.links.begin_web(hashlib.sha256(verifier.encode()).digest(), state, name_of(h.headers.get("User-Agent") or ""),
                                            address, browser.account if browser else "", browser.id if browser else "")
        except store.LimitError as e:
            raise _Refuse(429, "limit", str(e)) from None
        return f"{PAGE}#{link}", self._set(self.begun, f"{state}.{verifier}.{own}.{crypto.b64(to.encode())}", TTL, "Lax")

    def _back(self, h: Any, query: str, address: str) -> None:
        """From the account page, with a code (link.py _way_back)."""
        fields = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        state, _sep, rest = self._cookie(h, self.begun).partition(".")
        verifier, _sep, rest = rest.partition(".")
        own, _sep, to = rest.partition(".")
        if not verifier or not hmac.compare_digest(state.encode(), fields.get("state", "").encode()):
            raise _Refuse(400, "gone", _("This sign-in ran out or began in another browser. Start again."))
        if own == ADD:
            return self._added(h, query, fields.get("code", ""), verifier, address)
        links, lang = self.api.links, self._reads(h)
        try:
            link, proof = links.redeem(fields.get("code", ""), verifier)
            if link.mode != "signin":
                raise store.AccountError("Bad request.")
            lang = link.lang if link.lang in languages() else lang
            account = proof.account or links.make_account(link, proof, None, address)[0]
            before = self._session(h)
            _made, secret = self.browsers.sign_in(
                account, proof.method, link.device_name, own == "1", lang, address,
                proof.via if proof.account else None, proof.new if proof.account else (), first=not proof.account,
                passkey=proof.passkey if proof.account else None, codes=proof.codes)
        except store.AccountError as e:
            raise _Refuse(400, "refused", str(e)) from None
        except Exception as e:
            if not (status := getattr(e, "status", 0)):
                raise
            raise _Refuse(status, getattr(e, "code", ""), str(e)) from None  # what the account page would have been told
        links.tell(link, proof)
        if proof.method == "backup-code":
            links.tell_backup(link)
        if before is not None:
            self.end(before.account, before.id)
        keep = OWN[1] if own == "1" else None  # on a shared computer the cookie goes when the browser is closed
        to = crypto.unb64(to).decode("ascii", "replace")  # this server's own cookie, and still only a page of hers
        self._go(h, to if PAGES.fullmatch(to) else BASE, (self._set(self.cookie, secret, keep, "Strict"), self._set(self.begun, "", 0, "Lax")))

    def _added(self, h: Any, query: str, code: str, verifier: str, address: str) -> None:
        """From the account page, with another way to sign in for the session that asked for one, and for no other."""
        browser, links = self._session(h, used=True), self.api.links
        if browser is None:
            if h.headers.get("Sec-Fetch-Site") == "cross-site":  # the Strict cookie stayed away: ask once more
                return self._again(h, f"{BASE}{BACK}?{query}")
            raise _Refuse(401, "signed_out", SIGNED_OUT)
        try:
            link, proof = links.redeem(code, verifier)
            if link.mode != "add" or link.account != browser.account or link.browser != browser.id:
                raise store.AccountError("Bad request.")
            links.add(link, proof, browser.id, address)
        except store.AccountError as e:
            raise _Refuse(400, "refused", str(e)) from None
        except Exception as e:
            if not (status := getattr(e, "status", 0)):
                raise
            raise _Refuse(status, getattr(e, "code", ""), str(e)) from None
        links.tell(link, proof)
        self._lines(h, 200, browser.lang, _say(browser.lang, _("Added")), _say(browser.lang, _("You can sign in with it from now on. You can close this tab.")),
                    f'<p><a class="at-btn is-p" href="{BASE}">{html.escape(_say(browser.lang, _("Back to ALICE")))}</a></p>',
                    (self._set(self.begun, "", 0, "Lax"),))

    def _set(self, name: str, value: str, keep: float | None, site: str) -> str:
        return (f"{name}={value}; Path=/; HttpOnly; SameSite={site}" + ("; Secure" if self.conf.secure else "")
                + (f"; Max-Age={int(keep)}" if keep is not None else ""))

    # What the page asks -------------------------------------------------------------------------------------------
    def _api(self, h: Any, browser: Browser, path: str, query: str, address: str) -> None:
        if not self._pace.take(browser.account, self._size(h, MAX_BODY) if h.command == "POST" else 0):
            raise _Refuse(429, "busy", BUSY)
        if h.command == "GET":
            opens = path in rules.OPENS
            sites = ("same-origin", "none") if opens else ("same-origin",)
            if h.headers.get("Sec-Fetch-Site", "same-origin") not in sites \
                    or h.headers.get("Sec-Fetch-Dest", "") not in (rules.OPENED if opens else rules.DATA):
                raise _Refuse(403, "foreign", FOREIGN)
        # A page that stayed open while someone else signed in here must not go on with the other person's ALICE. What the
        # browser asks for by itself (a picture, the events) says no token, so only a write has to.
        given = h.headers.get("X-Alice-Token")
        right = hmac.compare_digest((given or "").encode(), csrf(self._cookie(h, self.cookie)).encode())
        writes = h.command != "GET"
        if (not right and (writes or given is not None)) or (writes and not self._own_page(h)):
            raise _Refuse(403, "foreign", FOREIGN)
        # /api/v1/x is /api/x to the app. A key in the address is the desktop's way; here it is dropped, never needed.
        asked = "/api/" + path.removeprefix("/api/").removeprefix("v1/")
        query = "&".join(p for p in query.split("&") if p.partition("=")[0] != "t")
        rule = rules.rule(h.command, asked)
        if isinstance(rule, rules.Refused):
            raise _Refuse(403, rule.code, rule.error, **dict(rule.more))
        if isinstance(rule, dict):
            return self._json(h, 200, {"ok": True, **rule})
        if rule == "account":
            return self._account(h, browser, address)
        if rule == "cloud":
            return self._cloud(h, browser, asked.removeprefix("/api/cloud/"), query)
        if rule == "push":
            return self._push(h, browser)
        if rule == "report":
            return self._report(h, browser)
        if rule == "connect":
            return self._connect(h, browser)
        inline = asked in rules.OPENS and urllib.parse.parse_qs(query).get("inline") == ["1"]
        target = path + ("?" + query if query else "")
        self._pass_on(h, browser, target, {"Content-Security-Policy": rules.shown(self.conf.origin) if inline else rules.BARE},
                      BASE + target if inline and _whole(h) else "")

    def _account(self, h: Any, browser: Browser, address: str) -> None:
        """/api/account: this browser's session and the account's devices, from the account server itself. What needs
        a device's keys (letting one in, the vaults, the recovery code) stays in ALICE on a computer or a phone."""
        accounts = self.api.store
        if h.command == "GET":
            return self._json(h, 200, {
                "ok": True, "place": hosts.WEB, "signed_in": True, "url": self.conf.origin, "account": browser.account,
                "state": "approved", "device": browser.id, "name": browser.name, "ends": browser.ends})
        data = self._json_body(h)
        action, which = data.get("action"), data.get("device")
        if action == "devices":
            rows = [{"id": b.id, "name": b.name, "kind": hosts.WEB, "state": "approved", "last_seen": b.used, "added": b.born,
                     "this": b.id == browser.id} for b in self.browsers.of(browser.account)]
            rows += [{"id": d.id, "name": d.name, "kind": d.kind, "state": d.state, "last_seen": d.last_seen, "added": d.added,
                      "this": False} for d in accounts.devices(browser.account) if d.state != "revoked"]
            return self._json(h, 200, {"ok": True, "devices": rows})
        if action == "about":
            asked, space = accounts.reset_asked(browser.account), self.apps.space(browser.account)
            return self._json(h, 200, {"ok": True, "info": {
                "state": "approved", "ways": accounts.ways(browser.account), "usage": accounts.usage(browser.account),
                "space": {"bytes": space[0], "most_bytes": space[1]} if space else None, "fresh": accounts.fresh(browser.id, FRESH),
                "limited": self.api.is_limited(browser.account), "codes": self.browsers.access.left(browser.account), "notice": self.api.settings.notice,
                "reset": {"at": asked[1]} if asked else None}})
        if action == "reset_stop":
            try:
                accounts.stop_resets(browser.account, browser.id)
            except store.AccountError as e:
                raise _Refuse(400, "refused", str(e)) from None
            return self._json(h, 200, {"ok": True})
        if action == "restart":
            return self._restart(h, browser, data.get("sure") is True)
        if action in ("delete_account", "new_codes", "add_way", "remove_way") and not accounts.fresh(browser.id, FRESH):
            raise _Refuse(403, "again", _("Sign out and sign in again first, so that nobody else at this computer can do this."))
        if action == "delete_account":
            if data.get("sure") is not True:
                raise _Refuse(400, "bad_request", _("Bad request."))
            self.api.drop_account(browser.account)
            return self._json(h, 200, {"ok": True}, {"Clear-Site-Data": '"storage"'}, (self._set(self.cookie, "", 0, "Strict"),))
        if action == "new_codes":
            codes = new_codes()
            with accounts._tx() as db:
                self.browsers.access.replace(db, browser.account, codes)
            return self._json(h, 200, {"ok": True, "codes": codes})
        if action == "add_way":
            there, cookie = self._leave(h, ADD, address, browser)
            return self._json(h, 200, {"ok": True, "url": there}, None, (cookie,))
        if action == "remove_way":
            return self._remove_way(h, browser, data, address)
        if action == "revoke" and isinstance(which, str) and which.startswith("web:"):
            self.end(browser.account, which)
            return self._json(h, 200, {"ok": True})
        if action in ("sign_out", "sign_out_everywhere"):
            self.end(browser.account, browser.id if action == "sign_out" else "")
            return self._json(h, 200, {"ok": True}, {"Clear-Site-Data": '"storage"'}, (self._set(self.cookie, "", 0, "Strict"),))
        raise _Refuse(403, "needs_app", _("This is done in ALICE on your computer or phone."))

    def _remove_way(self, h: Any, browser: Browser, data: dict[str, Any], address: str) -> None:
        kind, which = data.get("kind"), data.get("id")
        try:
            if kind == "password":
                self.api.store.remove_password(browser.account, browser.id, address)
            elif kind == "passkey" and isinstance(which, str):
                self.api.store.remove_passkey(browser.account, browser.id, which, address)
            elif kind in store.IDENTITIES and isinstance(which, str):
                self.api.store.remove_identity(browser.account, browser.id, kind, crypto.unb64(which), address)
            else:
                raise _Refuse(400, "bad_request", _("Bad request."))
        except (store.AccountError, ValueError) as e:
            raise _Refuse(400, "refused", str(e) if isinstance(e, store.AccountError) else "Bad request.") from None
        self._json(h, 200, {"ok": True, "ways": self.api.store.ways(browser.account)})

    def _restart(self, h: Any, browser: Browser, sure: bool) -> None:
        """This person's ALICE, stopped and started again. "working": that would break something off, so it needs a yes."""
        if not self.api.store.attempt("web-restart", browser.account, RESTARTS, 600.0):
            raise _Refuse(429, "busy", BUSY)
        try:
            self.apps.restart(browser.account, browser.lang, sure)
        except webapps.Working as e:
            raise _Refuse(409, "working", WORKING[e.why]) from None
        except webapps.Full as e:
            raise _full(e) from None
        except webapps.Down:
            raise _Refuse(503, "down", DOWN) from None
        self._json(h, 200, {"ok": True})

    def cloud(self, browser: Browser, live: Any) -> Any:
        """What answers the account's cloud chats: the server's own core of this account (cloud_app.py)."""
        from alice.account.cloud_app import PREFIX, dispatch

        class Own:
            state = "approved"

            def app(_self, method: str, rest: str, data: dict[str, Any] | None = None) -> tuple[int, Any]:
                body = b"" if data is None else json.dumps(data).encode()
                answer = dispatch(self.root, browser.account, method, PREFIX + rest, body, live)
                return answer.status, answer.body

            def events(_self, rest: str) -> Any:
                return dispatch(self.root, browser.account, "GET", PREFIX + rest, b"", live)

        return Own()

    def _cloud(self, h: Any, browser: Browser, op: str, query: str) -> None:
        """/api/cloud/<op>, as the desktop's own server answers it (alice/app/cloud_chats.py)."""
        from alice.account.cloud_app import write_response
        from alice.app import cloud_chats

        secret = self._cookie(h, self.cookie)
        own = self.cloud(browser, lambda: self.browsers.check(secret) is not None)
        fields = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        if op == "events" and h.command == "GET" and own is not None:
            try:
                rest = cloud_chats.request_path(op, fields)
            except cloud_chats.CloudError as e:
                return self._json(h, e.status, e.body)
            return write_response(h, own.events(rest))
        data = None if h.command == "GET" else self._json_body(h)
        status, answer = cloud_chats.call(own, h.command, op, fields, data)
        self._json(h, status, answer)

    # Notifications, and the way back from a service ----------------------------------------------------------------
    def _push(self, h: Any, browser: Browser) -> None:
        """/api/push: does this browser get notifications while no page is open? {"action": "on" (with what its
        PushManager gave) or "off"}."""
        if h.command == "POST":
            data = self._json_body(h)
            if data.get("action") == "off":
                self.push.unsubscribe(browser.id)
            elif not browser.own:
                raise _Refuse(403, "shared", _("Notifications are for your own computer or phone. If this is one, sign out and say so when you sign in."))
            else:
                try:
                    self.push.subscribe(browser, data.get("subscription"))
                except PushError:
                    raise _Refuse(400, "bad_push", _("This browser's notification service isn't one that ALICE can use.")) from None
        self._json(h, 200, {"ok": True, **self.push.about(browser)})

    def _report(self, h: Any, browser: Browser) -> None:
        """/api/report: an answer the person reported. It stays with the account server, not with their ALICE."""
        from alice.account.api import _Fail

        try:
            answer = self.api.take_report(browser.account, self._json_body(h))
        except _Fail as e:
            raise _Refuse(e.status, "bad_request", str(e)) from None
        except store.LimitError as e:
            raise _Refuse(429, "limit", str(e)) from None
        self._json(h, 200, answer)

    def _connect(self, h: Any, browser: Browser) -> None:
        """/api/connect/auth: the service's page to open, for a trip that only this browser can end."""
        data = self._json_body(h)
        answer = self._hers(browser, {"do": "begin", "name": str(data.get("name") or "")[:80], "account": str(data.get("account") or "")[:80],
                                      "state": self.returns.begin(browser.id), "redirect": self.conf.origin + BASE + connect_return.PATH})
        url = answer.get("url")
        if answer.get("ok") is True and isinstance(url, str) and re.fullmatch(r"https://[\x21-\x7e]{1,6000}", url):
            return self._json(h, 200, {"ok": True, "url": url})
        self._json(h, 200, {"ok": False, "error": str(answer.get("error") or _say(browser.lang, WRONG))[:1000]})

    def _hers(self, browser: Browser, data: dict[str, Any]) -> dict[str, Any]:
        try:
            with self.apps.use(browser.account, browser.lang, True) as app:
                return connect_return.ask(app, data)
        except webapps.Full as e:
            raise _full(e) from None
        except webapps.Busy:
            raise _Refuse(429, "busy", BUSY) from None
        except (webapps.Down, ValueError, OSError):
            raise _Refuse(503, "down", DOWN) from None

    def _connected(self, h: Any, query: str) -> None:
        """/connect/return: from the service, with a code for the ALICE of whoever pressed Connect in this browser."""
        browser = self._session(h, used=True)
        if browser is None:
            if h.headers.get("Sec-Fetch-Site") == "cross-site":  # the Strict cookie stayed away: ask once more
                return self._again(h, f"{BASE}{connect_return.PATH}?{query}")
            raise _Refuse(401, "signed_out", _("You were signed out. Sign in, then press Connect again."))
        fields = {k: v[0][:4000] for k, v in urllib.parse.parse_qs(query).items()}
        state, lang = fields.get("state", ""), browser.lang
        back = f'<p><a class="at-btn is-p" href="{BASE}">{html.escape(_say(lang, _("Back to ALICE")))}</a></p>'
        if not state and not fields.get("code"):  # OpenRouter says no more than this when the person said no
            return self._lines(h, 200, lang, _say(lang, _("Not connected")), _say(lang, _("You didn't allow it.")), back)
        if not self.returns.take(state, browser.id):
            raise _Refuse(400, "gone", _("This took too long or began in another browser. Press Connect again."))
        answer = self._hers(browser, {"do": "finish", "state": state, "code": fields.get("code", ""), "error": fields.get("error", "")})
        ok = answer.get("ok") is True
        label = str(answer.get("label") or "ALICE")[:80]
        if ok:
            return self._lines(h, 200, lang, _say(lang, _("{service} is connected")).replace("{service}", label),
                               _say(lang, _("You can close this tab.")), back)
        self._lines(h, 200, lang, _say(lang, _("Not connected")), str(answer.get("error") or _say(lang, WRONG))[:1000], back)

    # A site ALICE made --------------------------------------------------------------------------------------------
    def _preview(self, h: Any, path: str) -> None:
        """/lumiere/preview/<key>/<project>/<file>. The site runs without an origin (rules.shown), so its own requests carry no
        cookie. The page's request does: it is sent on to an address that only this browser was told, which stands for the
        session while that lasts and opens nothing but her sites."""
        found = _PREVIEW.fullmatch(path)
        if not found or "?" in found[2] or "#" in found[2]:
            raise _Refuse(404, "not_found", _("Not found."))
        key, rest = found[1], found[2]
        with self._lock:
            known = self._previews.get(key)
        # An older browser or a program doesn't say what it is for; a page is asked for as text/html. Only the session's own
        # browser gets one: nobody can show others a page of theirs at this address.
        whole = _whole(h)
        if known is None or whole:
            browser = self._session(h)
            if browser is None and h.headers.get("Sec-Fetch-Site") == "cross-site" and whole:
                return self._again(h, BASE + path)  # a link inside the site, in a tab of its own
            if browser is None or h.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none") \
                    or h.headers.get("Sec-Fetch-Dest", "") not in ("", "document", "iframe") \
                    or (known is not None and known[0].id != browser.id):
                raise _Refuse(403, "foreign", FOREIGN)
            if known is None:
                return self._go(h, f"{BASE}/preview/{self._preview_key(browser, key)}/{rest}")
            known = (browser, known[1])
        browser, hers = known
        if not self._live(browser):
            raise _Refuse(401, "signed_out", SIGNED_OUT)
        self._pass_on(h, browser, f"/preview/{hers}/{rest}", {
            "Content-Security-Policy": rules.shown(self.conf.origin), "Access-Control-Allow-Origin": "*",
            "Cross-Origin-Resource-Policy": "cross-origin"},  # its own files are "cross-origin" to a page without one
            BASE + path if whole else "")

    def _preview_key(self, browser: Browser, hers: str) -> str:
        with self._lock:
            for key, (b, k) in self._previews.items():
                if b.id == browser.id and k == hers:
                    return key
            for key in [k for k, (b, _hers) in self._previews.items() if b.id == browser.id]:
                del self._previews[key]  # her ALICE was started again since
            made = secrets.token_urlsafe(24)
            self._previews[made] = (browser, hers)
            return made

    # To her and back ----------------------------------------------------------------------------------------------
    def _pass_on(self, h: Any, browser: Browser, target: str, headers: dict[str, str], alone: str = "") -> None:
        """alone: the address this was asked at, when it is to fill a tab. A page she made then stands under a line of this
        server's that says so (_framed): the address over it is the one people sign in at."""
        size = self._size(h, MAX_BODY) if h.command == "POST" else 0
        given = rules.picked(h.headers, rules.ASKED)
        did = h.command != "GET" and target.partition("?")[0] not in BY_ITSELF
        if h.command == "POST":
            given["Content-Length"] = str(size)
        try:
            with self.apps.talk(browser.account, browser.lang, did) as (app, her), self._streams.hold(browser.id, her):
                her.settimeout(60)
                if not self._live(browser):
                    raise _Refuse(401, "signed_out", SIGNED_OUT)  # it ended while she started
                webapps.send_head(her, app.token, h.command, target, given)
                h.took = True
                h._timed.more(size)
                while size:
                    part = h.rfile.read1(min(size, PIECE))
                    if not part:
                        h.close_connection = True
                        return  # the browser went away
                    her.sendall(part)
                    size -= len(part)
                if not self._wait(h, her, browser, ANSWER):
                    h.close_connection = True
                    return
                status, answered, first = webapps.read_head(her)
                if status < 200 or 300 <= status < 400 or status == 401:  # she signs nobody out and sends nobody anywhere
                    raise ValueError("not an answer for a browser")
                answered = rules.picked(answered, rules.ANSWERED)
                if alone and status < 300 and _RUNS.search(answered.get("Content-Type", "")):
                    h.close_connection = True
                    return self._framed(h, browser, alone)
                self._answer(h, her, browser, status, answered, headers, first)
        except webapps.Full as e:
            raise _full(e) from None
        except webapps.Busy:
            raise _Refuse(429, "busy", BUSY) from None
        except (webapps.Down, ValueError, OSError) as e:
            h.close_connection = True
            if h.begun or (isinstance(e, OSError) and self._gone(h)):
                return
            raise _Refuse(503, "down", DOWN) from None

    def _framed(self, h: Any, browser: Browser, there: str) -> None:
        lang = browser.lang
        line = html.escape(_say(lang, _("ALICE made this page. Never type your password or a code from your mail here.")))
        body = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>ALICE Lumière</title>'
                '<meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="/lumiere/static/alice.png">'
                '<link rel="stylesheet" href="/lumiere/static/atelier.css"><link rel="stylesheet" href="/lumiere/static/linked.css">'
                f'<script src="/lumiere/static/mode.js"></script></head><body class="made"><p class="made-line">{line}</p>'
                f'<iframe class="made-page" src="{html.escape(there)}" title="{line}"></iframe></body></html>')
        self._send(h, 200, body.encode(), _HTML, {"Content-Security-Policy": self._page_policy[False]})

    def _answer(self, h: Any, her: socket.socket, browser: Browser, status: int, answered: dict[str, str],
                headers: dict[str, str], first: bytes) -> None:
        kind = answered.pop("Content-Type", "application/octet-stream")
        left = int(answered["Content-Length"]) if "Content-Length" in answered else None
        stream = kind.startswith("text/event-stream")
        if left is None:
            h.close_connection = True
        self._head(h, status, kind, {**answered, **headers, **({"X-Accel-Buffering": "no"} if stream else {})})
        data = first
        while True:
            if data:
                data = data if left is None else data[:left]
                h.wfile.write(data)
                if left is not None:
                    left -= len(data)
            if left == 0 or not self._wait(h, her, browser, None if stream else ANSWER):
                break
            data = her.recv(PIECE)
            if not data:
                break
        if left:
            h.close_connection = True

    def _wait(self, h: Any, her: socket.socket, browser: Browser, longest: float | None) -> bool:
        """Until she sends something. False when the browser is gone, its session is over or it takes too long."""
        ends = None if longest is None else time.monotonic() + longest
        watch: list[Any] = [her, h.connection]
        while ends is None or time.monotonic() < ends:
            ready = _ready(watch, LIVE)
            if her in ready:
                return True
            if h.connection in ready:
                if self._gone(h):
                    return False
                watch = [her]  # it sent more than its request: that isn't read, and mustn't wake this again
            if not ready and not self._live(browser):
                return False
        return False

    @staticmethod
    def _gone(h: Any) -> bool:
        try:
            return bool(_ready([h.connection], 0)) and h.connection.recv(1, socket.MSG_PEEK) == b""
        except ValueError:  # a TLS connection, which can't be looked into
            return False
        except OSError:
            return True

    # Reading and writing -------------------------------------------------------------------------------------------
    @staticmethod
    def _size(h: Any, most: int) -> int:
        given = h.headers.get("Content-Length") or ""
        if h.headers.get("Transfer-Encoding") or not (given.isascii() and given.isdigit() and len(given) < 12):
            raise _Refuse(411, "bad_request", _("Bad request."))
        if int(given) > most:
            raise _Refuse(413, "too_large", _("The request is too large."))
        return int(given)

    def _body(self, h: Any, most: int) -> bytes:
        size = self._size(h, most)
        h.took = True
        h._timed.more(size)
        return h.rfile.read(size)

    def _json_body(self, h: Any) -> dict[str, Any]:
        from alice.account.api import load_json

        most = 4_000_000
        size = self._size(h, most)
        with h.room(size) as free:  # large ones together take no more memory than everywhere else here
            if not free:
                # let it finish sending, keeping nothing: a browser that is cut off while it sends never sees the answer
                h.took = True
                h._timed.more(size)
                while size > 0 and (part := h.rfile.read1(min(size, PIECE))):
                    size -= len(part)
                raise _Refuse(503, "busy", BUSY)
            try:
                data = load_json(self._body(h, most))
            except ValueError:
                data = None
        if not isinstance(data, dict):
            raise _Refuse(400, "bad_request", _("Bad request."))
        return data

    def _head(self, h: Any, status: int, kind: str, headers: dict[str, str], cookies: tuple[str, ...] = ()) -> None:
        h.begun = True
        h.send_response(status)
        fixed = {"Content-Type": kind, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                 "Referrer-Policy": "no-referrer", "Cross-Origin-Opener-Policy": "same-origin",
                 "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": rules.PERMISSIONS,
                 "Strict-Transport-Security": "max-age=31536000" if self.conf.secure else ""}
        for name, value in {**fixed, **headers}.items():
            if value:
                h.send_header(name, value)
        for cookie in cookies:
            h.send_header("Set-Cookie", cookie)
        h.end_headers()

    def _send(self, h: Any, status: int, body: bytes, kind: str, headers: dict[str, str] | None = None,
              cookies: tuple[str, ...] = ()) -> None:
        self._head(h, status, kind, {**(headers or {}), "Content-Length": "" if status == 304 else str(len(body))}, cookies)
        h.wfile.write(body)

    def _json(self, h: Any, status: int, body: Any, headers: dict[str, str] | None = None, cookies: tuple[str, ...] = ()) -> None:
        self._send(h, status, json.dumps(body, ensure_ascii=False).encode("utf-8", "replace"), _JSON,
                   {"Content-Security-Policy": rules.BARE, **(headers or {})}, cookies)
