"""Signing in through the browser, the way a command-line program does it (RFC 8252 in spirit): the app asks for a
link, the browser opens this server's own page, the user proves there who they are, and the app is signed in.

    app      POST /v1/link/begin   signed with the device's keys      -> link (128 random bits)
    browser  /account#<link>       Google or a mailed code; for an account that has them, a passkey or a password
    page     goes back to the app: http://127.0.0.1:<port>/account/linked or alice://linked, with a finish code
    app      POST /v1/link/finish  signed with the same keys, with the finish code -> the account, tokens

What each part is for:

* The page only proves who someone is. It never sees a device key, a vault key or a recovery code: the server sends
  the page, so anything the page could open, the server could. The vaults and the recovery code are made by the app.
* The app's request is signed, so the tokens only go to the device whose keys began the link.
* The first browser that opens a link keeps it (an HttpOnly cookie). A trip to Google that comes back in another
  browser, because someone passed the address on, counts for nothing.
* The finish code goes to the browser that signed in, and from there to this machine or this phone only. Someone who
  sends their own link to a victim gets no code, so they never get the victim's account (or, for an account that
  exists, a device waiting for approval). Where the way back doesn't work, the user types the code into the app.
* An account belongs to a mail address its owner has proven: with a mailed code, or with Google where Google runs the
  mailbox. One address is one account, whichever of the two is used. Passkeys and passwords are added to an account
  later and open none. The one exception is a server that has neither mail nor Google: its owner makes an invitation
  (alice server invite), which opens one account with a passkey or a password.
* Google never opens an account that a mailed code made on its own word: it is linked after a code to that mailbox,
  and the mailbox is told.
* A new account is only made when the app finishes, in one transaction with its first device, so a closed browser or a
  crashed app leaves no half-made account behind.
* A mailed code or a Google account opens no vault. A device the account doesn't know waits for an approved device or
  the recovery code, as after a password.

A link that is proven for an account the device is already in ("confirm") counts as a fresh proof, which adding a
phone, another way to sign in or deleting the account ask for. "add" gives the account another way to sign in.

Links live in memory only: ten minutes, single use, a limited number in all and per address.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from alice.account import crypto, google, mailer, passwords, store

if TYPE_CHECKING:
    from alice.account.api import AccountAPI
    from alice.account.settings import Settings

PAGE = "/account"
BACK = PAGE + "/google"  # where Google sends the browser back
TTL = 600.0
LOGO = PAGE + "/google-logo"  # Google's own picture for its button, when the server has it
MAX_LINKS = 2000
MODES = ("signin", "confirm", "add")
FRESH = 600.0  # seconds a proof counts for what needs one
# An app from before there were such questions shows the message as it is, so it says what to do there.
CONFIRM = "Confirm that it's you first. If ALICE doesn't ask you to, update it."
CODE_TTL = 600.0
CODE_TRIES = 5  # for the whole page: a new code brings no new tries
FINISH_TRIES = 5
# Codes: for one mailbox (mailer.mailbox) from one address, so a stranger who asks for codes can't use up its owner's;
# for one mailbox from everywhere, so nobody's mailbox is flooded; and per address of the asker.
MAIL_SOON, MAIL_SOON_WINDOW = 3, 900.0
MAIL_DAY = 8
MAIL_DAY_ALL = 20
MAIL_KEPT = 0.3  # of a day's mails, the last part goes only to mailboxes that have an account
MAIL_FEW = "Few codes can be sent today. If none comes, sign in another way, or try again tomorrow."
MAIL_FROM_ADDRESS = 12  # an hour
LINKS_FROM_ADDRESS = 60  # an hour
DAY = 24 * 3600.0


def _hash(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


def _finish_code() -> str:
    return "".join(secrets.choice(store.APPROVAL_ALPHABET) for _ in range(store.APPROVAL_LENGTH))


@dataclass
class Proof:
    """Who the user turned out to be. account "" with an identity, a passkey or a password: nobody yet."""

    method: str
    account: str = ""
    identities: list[store.Identity] = field(default_factory=list)
    passkey: store.Passkey | None = None
    password: store.Password | None = None
    name: str = ""


@dataclass
class Link:
    id: str
    keys: crypto.PublicKeys
    device_name: str
    kind: str
    mode: str
    back: str  # "app", a loopback port, or ""
    account: str  # confirm and add: the account the device is in
    ends: float
    new_account: str = ""  # the id a new account would get: a passkey is made for it before it exists
    page: bytes = b""  # the hash of the browser's cookie
    totp: bytes = b""
    mail: store.Identity | None = None
    mail_to: str = ""  # in memory only, for another code and for the news that Google was added
    mail_code: bytes = b""
    mail_ends: float = 0.0
    mail_tries: int = 0
    google: google.Flow | None = None
    waiting: store.Identity | None = None  # a Google account whose mailbox must be proven with a code first
    proven: Proof | None = None  # known who, but the user hasn't said "make the account" yet
    done: Proof | None = None
    picked: bool = False  # the app has finished: nothing is left to do on the page
    invite: bytes = b""  # the server owner's invitation that opens an account without an address
    finish: bytes = b""
    finish_tries: int = 0
    told: bool = False  # the page has the way back: when it is loaded again, the way back didn't work
    error: str = ""
    lang: str = ""  # the page's language, for a mail that goes out on the way back from Google


class Links:
    def __init__(self, owner: AccountAPI, settings: Settings, host: str = "",
                 mail: mailer.Mailer | None = None, google_in: google.GoogleSignIn | None = None):
        self.api, self.store, self.settings, self.host = owner, owner.store, settings, host
        self.mail = mail or (mailer.Mailer(settings.mail) if settings.mail else None)
        self.google = google_in or (google.GoogleSignIn(settings.google, f"https://{host}{BACK}")
                                    if settings.google and host else None)
        self._links: dict[str, Link] = {}
        self._lock = threading.RLock()

    # --------------------------------------------------------------------------------------------------- plumbing
    def routes(self) -> dict[tuple[str, str], Callable[..., Any]]:
        page = {"open": self._open, "email": self._email, "email/again": self._email_again,
                "email/code": self._email_code, "google": self._google, "picked": self._picked,
                "invite": self._invite, "passkey": self._passkey, "passkey/finish": self._passkey_finish, "passkey/new": self._passkey_new,
                "passkey/new/finish": self._passkey_new_finish, "password": self._password, "totp": self._totp,
                "password/new": self._password_new, "create": self._create}
        return {("POST", "/v1/link/begin"): self._begin, ("POST", "/v1/link/finish"): self._finish,
                ("POST", "/v1/link/state"): self._state,
                **{("POST", "/v1/link/" + name): self._for_page(act) for name, act in page.items()}}

    def fail(self, status: int, message: str, code: str = "") -> Exception:
        from alice.account.api import _Fail

        return _Fail(status, message, code)

    def _find(self, link_id: Any) -> Link:
        now = self.api._clock()
        with self._lock:
            for key in [k for k, x in self._links.items() if x.ends <= now]:
                del self._links[key]
            found = self._links.get(link_id) if isinstance(link_id, str) else None
        if found is None:
            raise self.fail(410, "This page ran out. Go back to ALICE and start again.", "gone")
        return found

    @property
    def cookie(self) -> str:
        return "__Host-alice-link" if self.host else "alice-link"

    def _cookie_of(self, headers: dict[str, str]) -> str:
        for part in headers.get("cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == self.cookie:
                return value
        return ""

    def _for_page(self, act: Callable[..., Any]) -> Callable[..., Any]:
        """A route only the sign-in page may use: from this server's own origin, with the cookie of the browser that
        opened the link first."""
        def run(method, path, headers, body, data, address) -> Any:
            origin = headers.get("origin", "")
            here = {f"https://{self.host}"} if self.host else {
                f"http://{headers.get('host', '')}"}  # no public name: a test on this machine
            if origin not in here or headers.get("sec-fetch-site", "same-origin") != "same-origin":
                raise self.fail(403, "Use the sign-in page.")
            link = self._find(data.get("link"))
            if link.picked and act not in (self._open, self._picked):
                raise self.fail(410, "This page ran out. Go back to ALICE and start again.", "gone")
            with self._lock:
                if act != self._open and not self._same_browser(link, headers):
                    raise self.fail(403, "This page was opened in another browser first. Go back to ALICE and start again.",
                                    "elsewhere")
            return act(link, data, headers, address[:64])
        return run

    def _same_browser(self, link: Link, headers: dict[str, str]) -> bool:
        return bool(link.page) and hmac.compare_digest(link.page, _hash(self._cookie_of(headers)))

    def _signed(self, method, path, headers, body, data) -> crypto.PublicKeys:
        from alice.account.api import _keys

        keys = _keys(data)
        self.api._check_proof(keys, method, path, headers, body)
        return keys

    def offered(self) -> dict[str, Any]:
        """What the app and the page may offer: which ways are set up, and whether new accounts are taken. "soon": the
        server can't check a mail address yet, so nobody can open one. invites: the owner has made invitations."""
        most = self.api.max_accounts
        full = (bool(most) and self.store.account_count() >= most) or self.store.disk_full()
        return {"google": self.google is not None, "email": self.mail is not None,
                "passkey": self.api.passkeys is not None,
                "password": True, "invites": self.store.has_invites(),
                "signup": "closed" if not self.settings.signup else "full" if full
                else "open" if self.mail or self.google else "soon"}

    # ------------------------------------------------------------------------------------------------ the app's side
    def _begin(self, method, path, headers, body, data, address) -> dict[str, Any]:
        keys = self._signed(method, path, headers, body, data)
        mode, back = data.get("mode", "signin"), data.get("back", "")
        name, kind = data.get("device_name"), data.get("kind")
        if mode not in MODES or not isinstance(name, str) or len(name) > 128 or kind not in ("phone", "desktop", "pc") \
                or not (back in ("", "app") or (type(back) is int and 1024 <= back <= 65535)):
            raise self.fail(400, "Bad request.")
        if not self.store.attempt("link", address[:64], LINKS_FROM_ADDRESS, 3600):
            raise store.LimitError()
        account = ""
        if mode != "signin":
            account, device = self.api._auth(method, path, headers, body, proven=True)
            if device.id != keys.device_id:
                raise self.fail(403, "Use this device's own sign-in.")
            if mode == "add":
                self.need_fresh(account, device)
        now = self.api._clock()
        link = Link(secrets.token_urlsafe(16), keys, " ".join(name.split())[:64] or kind, kind, mode,
                    back if isinstance(back, str) else str(back), account, now + TTL, self.store.new_account_id())
        with self._lock:
            for key in [k for k, x in self._links.items() if x.ends <= now or x.keys == keys]:
                del self._links[key]  # one link per device: a new one ends the old page
            if len(self._links) >= MAX_LINKS:
                raise self.fail(429, "The server is busy. Try again in a few minutes.")
            self._links[link.id] = link
        return {"link": link.id, "path": PAGE, "ends": link.ends, **self.offered()}

    def need_fresh(self, account: str, device: store.Device, within: float = FRESH) -> None:
        """For what a left-open computer must not be enough for: an approved device whose user proved who they are in
        the last FRESH seconds. The app answers "confirm" by opening the page once more."""
        if device.state != "approved":
            raise self.fail(403, "Approve this device first.")
        if not self.store.fresh(device.id, within):
            raise self.fail(403, CONFIRM, "confirm")

    def _state(self, method, path, headers, body, data, address) -> dict[str, Any]:
        keys = self._signed(method, path, headers, body, data)
        link = self._find(data.get("link"))
        if link.keys != keys or link.picked:
            raise self.fail(410, "This page ran out. Go back to ALICE and start again.", "gone")
        return {"state": "done" if link.done else "opened" if link.page else "waiting", "ends": link.ends}

    def _finish(self, method, path, headers, body, data, address) -> dict[str, Any]:
        keys = self._signed(method, path, headers, body, data)
        code = data.get("code")
        with self._lock:
            link = self._find(data.get("link"))
            if link.picked:
                raise self.fail(410, "This page ran out. Go back to ALICE and start again.", "gone")
            if link.keys != keys or link.done is None or not isinstance(code, str):
                raise self.fail(400, "Finish signing in on the page first.", "not_yet")
            if not hmac.compare_digest(link.finish, _hash(store.normalize_code(code))):
                link.finish_tries += 1
                if link.finish_tries >= FINISH_TRIES:
                    del self._links[link.id]
                raise self.fail(400, "That code isn't right.", "code")
            proof, link.done, link.picked = link.done, None, True  # the page may still ask whether the app came
        address = address[:64]
        google_new = any(x.kind == "google" and self.store.identity_account(x) is None for x in proof.identities)
        try:
            out = self._finished(link, proof, keys, address)
        except Exception:
            with self._lock:
                self._links.pop(link.id, None)
            raise
        if google_new and not out.get("new") and link.mail_to and self.mail is not None \
                and self.store.attempt("mail-all", "", self.mail.settings.per_day, DAY):
            self.mail.send(link.mail_to, "", link.lang)
        link.mail_to = ""
        return out

    def _finished(self, link: Link, proof: Proof, keys: crypto.PublicKeys, address: str) -> dict[str, Any]:
        from alice.account.api import _device, _tokens

        if link.mode == "add":
            with self.store._lock:
                for identity in proof.identities:
                    self.store.add_way(link.account, keys.device_id, address, identity=identity)
                if proof.passkey is not None:
                    self.store.add_way(link.account, keys.device_id, address, passkey=proof.passkey)
                if proof.password is not None:
                    self.store.set_password(link.account, keys.device_id, address, proof.name, proof.password)
            return {"added": proof.method}
        if proof.account:
            first = proof.identities[0] if proof.identities else None
            account, device, tokens = self.store.admit(proof.account, proof.method, keys, link.device_name, link.kind,
                                                       address, first, same_device=link.mode == "confirm")
            for identity in proof.identities[1:]:
                self.store.admit(proof.account, proof.method, keys, link.device_name, link.kind, address, identity)
            return {"account": account, "device": _device(device), "tokens": _tokens(tokens), "new": False}
        account, tokens = self.api.make_account(keys, link.device_name, link.kind, address, account=link.new_account,
                                                name=proof.name, password=proof.password, passkey=proof.passkey,
                                                identity=proof.identities[0] if proof.identities else None,
                                                invite=link.invite)
        for identity in proof.identities[1:]:
            self.store.add_way(account, keys.device_id, address, identity=identity)
        return {"account": account, "device": _device(self.store._device(keys.device_id)), "tokens": _tokens(tokens),
                "new": True}

    # ----------------------------------------------------------------------------------------------- the page's side
    def _open(self, link: Link, data, headers, address) -> Any:
        from alice.account.api import Response

        extra: tuple[tuple[str, str], ...] = ()
        with self._lock:
            if not link.page:
                token = secrets.token_urlsafe(32)
                link.page = _hash(token)
                secure = "; Secure" if self.host else ""
                extra = (("Set-Cookie", f"{self.cookie}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={int(TTL)}{secure}"),)
            elif not self._same_browser(link, headers):
                raise self.fail(403, "This page was opened in another browser first. Go back to ALICE and start again.",
                                "elsewhere")
        google_logo = self.settings.google is not None and bool(self.settings.google.logo)
        out = {"mode": link.mode, **self.offered(), "notice": bool(self.settings.notice), "error": link.error,
               "logo": LOGO if google_logo else ""}
        link.error = ""
        if link.picked:
            out["next"] = "picked"
        elif link.done is not None:  # the page was loaded again
            again = link.told
            out.update(self._way_back(link), again=again)
        elif link.mail is not None:
            out.update(next="code", address=link.mail_to)
        elif link.proven is not None:
            out.update(next="create", address=link.mail_to)
        elif link.invite:
            out["next"] = "new"
        return Response(200, out, headers=extra)

    def _way_back(self, link: Link) -> dict[str, Any]:
        code = _finish_code()
        link.finish, link.finish_tries, link.told = _hash(code), 0, True
        fields = urllib.parse.urlencode({"link": link.id, "code": code})
        back = ""
        if link.back == "app":
            back = "alice://linked?" + fields
        elif link.back:
            back = f"http://127.0.0.1:{link.back}/account/linked?{fields}"
        return {"next": "done", "code": f"{code[:4]}-{code[4:]}", "back": back}

    def _picked(self, link: Link, data, headers, address) -> dict[str, Any]:
        """Has the app come for the sign-in? Until it has, the page shows the code to type there."""
        return {"picked": link.picked}

    def _settle(self, link: Link, proof: Proof) -> dict[str, Any]:
        """The user proved who they are: back to the app, or first ask whether to make an account."""
        if link.mode == "add":
            if proof.account and proof.account != link.account:
                raise self.fail(400, "That already belongs to another ALICE account.")
            if proof.account:
                raise self.fail(400, "This account can already be signed in to that way.")
        elif link.mode == "confirm":
            if proof.account != link.account:
                raise self.fail(400, "That is another account than the one this device is signed in to.")
        elif not proof.account:
            self._new_here(link)
            self._room(invited=bool(link.invite))
            if not link.invite:  # an invited person has pressed a button that says so already
                if not any(x.kind == "email" for x in proof.identities):
                    raise self.fail(400, "An account needs a mail address you have proven.")
                link.proven = proof
                return {"next": "create", "address": link.mail_to}
        link.done, link.proven = proof, None
        return self._way_back(link)

    def _invite(self, link: Link, data, headers, address) -> dict[str, Any]:
        """The server owner's invitation: this page may make one account with a passkey or a password."""
        if link.mode != "signin":
            raise self.fail(400, "Bad request.")
        self._new_here(link)
        self._room(address, invited=True)
        link.invite = self.api.invitation(data.get("code"), address)
        return {"next": "new"}

    def _new_here(self, link: Link) -> None:
        """Before a new account is offered or made: a device belongs to one account for good, so the app couldn't finish
        and the user wouldn't know why. (One that was removed from its account goes on: the app then gets new keys.)"""
        row = self.store._row("SELECT state FROM devices WHERE id = ?", (link.keys.device_id,))
        if row is not None and row[0] != "revoked":
            raise self.fail(400, store.KNOWN_DEVICE, "known")

    def _room(self, address: str = "", invited: bool = False) -> None:
        signup = self.offered()["signup"]
        if signup in ("closed", "soon") and not invited:
            raise self.fail(403, "This server isn't taking new accounts.", "closed")
        if signup == "full":
            raise store.FullError()
        if address:
            self.api.signup_allowed(address, count=False, invited=invited)

    def _create(self, link: Link, data, headers, address) -> dict[str, Any]:
        with self._lock:
            if link.proven is None or link.mode != "signin":
                raise self.fail(400, "Prove who you are first.")
            self._new_here(link)
            self._room(address)
            link.done, link.proven = link.proven, None
            return self._way_back(link)

    # E-mail
    def _send(self, link: Link, address: str, asker: str, lang: str) -> dict[str, Any]:
        """Mail a code to address, and what the page is told. That never says whether the address has an account: when
        the day's mails are nearly used up, a mailbox without one gets none, and every answer says that this may be."""
        assert self.mail is not None
        box = mailer.mailbox(address)
        if not self.store.attempt("mail-from", asker, MAIL_FROM_ADDRESS, 3600) \
                or not self.store.attempt("mail-soon", f"{box}\0{asker}", MAIL_SOON, MAIL_SOON_WINDOW) \
                or not self.store.attempt("mail-day", f"{box}\0{asker}", MAIL_DAY, DAY) \
                or not self.store.attempt("mail-day-all", box, MAIL_DAY_ALL, DAY):
            raise self.fail(429, "Too many codes were asked for. Wait a while, or sign in another way.", "limit")
        who = self._mailbox(address)
        known = self.store.identity_account(who) is not None
        most = self.mail.settings.per_day
        few = not self.store.attempt("mail-all", "", max(1, int(most * (1 - MAIL_KEPT))), DAY, count=False)
        goes = known or not few
        if not self.store.attempt("mail-all", "", most, DAY, count=goes):
            raise self.fail(503, "No more codes can be sent today. Sign in another way, or try again tomorrow.", "limit")
        code = f"{secrets.randbelow(10 ** 6):06d}"
        with self._lock:
            link.mail, link.mail_to, link.mail_code = who, address, _hash(link.id + code)
            link.mail_ends = self.api._clock() + CODE_TTL
        if goes and not self.mail.send(address, code, lang):
            raise self.fail(503, "Mail can't be sent right now. Sign in another way, or try again in a few minutes.")
        return {"next": "code", "address": address, **({"note": MAIL_FEW} if few else {})}

    def _mailbox(self, address: str) -> store.Identity:
        return store.Identity("email", self.store.subject("email", mailer.same(address)), mailer.hint(address))

    def _email(self, link: Link, data, headers, address) -> dict[str, Any]:
        if self.mail is None:
            raise self.fail(404, "This server doesn't send codes.")
        to = mailer.clean_address(data.get("email"))
        if not to:
            raise self.fail(400, "That doesn't look like an e-mail address.")
        with self._lock:
            link.waiting = link.proven = None  # also "sign in with another address" after "make the account?"
        link.lang = str(data.get("lang") or "")[:2]
        return self._send(link, to, address, link.lang)

    def _email_again(self, link: Link, data, headers, address) -> dict[str, Any]:
        """Another code to the same address, also when the address came from Google."""
        if self.mail is None or link.mail is None:
            raise self.fail(400, "Type your address first.", "code_gone")
        return self._send(link, link.mail_to, address, link.lang)

    def _email_code(self, link: Link, data, headers, address) -> dict[str, Any]:
        code = "".join(str(data.get("code") or "").split())
        with self._lock:
            if link.mail is None or not link.mail_code or link.mail_ends <= self.api._clock():
                raise self.fail(400, "The code ran out. Ask for a new one.", "code_gone")
            if not hmac.compare_digest(link.mail_code, _hash(link.id + code)):
                link.mail_tries += 1
                if link.mail_tries >= CODE_TRIES:
                    del self._links[link.id]
                self.store._failed(self.store.identity_account(link.mail), link.keys.device_id, address,
                                   self.api._clock(), "email")
                if link.mail_tries >= CODE_TRIES:
                    raise self.fail(410, "Too many wrong codes. Go back to ALICE and start again.", "tries")
                raise self.fail(400, "That code isn't right.", "code")
            who, link.mail, link.mail_code = link.mail, None, b""
            account = self.store.identity_account(who) or ""
            identities = [who]
            method = "email"
            if link.waiting is not None:  # Google first, then the code for the same address: now both are proven
                identities.append(link.waiting)
                link.waiting = None
            return self._settle(link, Proof(method, account, identities))

    # Google
    def _google(self, link: Link, data, headers, address) -> dict[str, Any]:
        if self.google is None:
            raise self.fail(404, "This server has no Google sign-in.")
        link.lang = str(data.get("lang") or "")[:2]
        flow, url = self.google.begin(link.lang)
        with self._lock:
            link.google = flow
        return {"url": url}

    def google_back(self, query: str, headers: dict[str, str], address: str) -> str:
        """The browser is back from Google (GET /account/google): the page to send it to. The cookie says which link
        it is, so the address says nothing useful to anyone else."""
        fields = {k: v[0] for k, v in urllib.parse.parse_qs(query, max_num_fields=12).items()}
        cookie = _hash(self._cookie_of(headers))
        now = self.api._clock()
        with self._lock:
            link = next((x for x in self._links.values()
                         if x.page and x.ends > now and hmac.compare_digest(x.page, cookie)), None)
            flow = link.google if link else None
            if link is not None:
                link.google = None  # one try per trip
        if link is None or flow is None or self.google is None:
            return PAGE
        there = f"{PAGE}#{link.id}"
        try:
            if fields.get("error"):
                raise google.GoogleError("cancelled")
            person = self.google.finish(flow, fields.get("state", ""), fields.get("code", ""))
        except google.GoogleError:
            link.error = "Google didn't confirm who you are. Try again, or sign in another way."
            return there
        try:
            self._google_person(link, person, address)
            link.told = False  # the page itself is still to come
        except Exception as e:  # noqa: BLE001 - shown on the page like any refused step
            if not hasattr(e, "status") and not isinstance(e, store.AccountError):
                raise
            link.error = str(e)
        return there

    def _google_person(self, link: Link, person: google.Person, address: str) -> None:
        who = store.Identity("google", self.store.subject("google", person.sub),
                             mailer.hint(person.email) if person.email else "Google")
        account = self.store.identity_account(who) or ""
        identities = [who]
        mailbox = mailer.clean_address(person.email)
        with self._lock:
            link.mail, link.mail_to, link.mail_code, link.waiting, link.proven = None, "", b"", None, None
        if not account and link.mode != "confirm":
            if not mailbox:
                raise self.fail(400, "Google gave no address for that account. Type your mail address instead.")
            box = self._mailbox(mailbox)
            owner = self.store.identity_account(box)
            if link.mode == "add" and owner is not None and owner != link.account:
                raise self.fail(400, "That already belongs to another ALICE account.")
            if owner == link.account or (owner is None and person.owns_email):
                link.mail_to = mailbox  # for the question on the page, or for the news that Google was added
            if owner is None and person.owns_email:
                identities.insert(0, box)
            elif owner is None or link.mode != "add":
                # Someone's account already has this address, or Google doesn't run the mailbox: its word alone must open
                # nothing. A mailed code proves the mailbox, then both belong to the one account.
                if self.mail is None:
                    raise self.fail(400, "An ALICE account with that address exists. Sign in the way you did before."
                                    if owner else "This server can't check that address. Use a Gmail address.")
                self._send(link, mailbox, address, link.lang)
                with self._lock:
                    link.waiting = who
                return
        with self._lock:
            self._settle(link, Proof("google", account, identities))

    # Passkeys
    def _need_passkeys(self) -> Any:
        if self.api.passkeys is None:
            raise self.fail(404, "This server has no passkeys.")
        return self.api.passkeys

    def _passkey(self, link: Link, data, headers, address) -> dict[str, Any]:
        keys = self._need_passkeys()
        keys._limit(address, self.api._clock())
        return keys.begin_login(("link", link.id))

    def _passkey_finish(self, link: Link, data, headers, address) -> dict[str, Any]:
        keys = self._need_passkeys()
        account = keys.verify_login(data, ("link", link.id), link.keys.device_id, address)
        with self._lock:
            return self._settle(link, Proof("passkey", account))

    def _passkey_new(self, link: Link, data, headers, address) -> dict[str, Any]:
        keys = self._need_passkeys()
        keys._limit(address, self.api._clock())
        if link.mode == "add":
            ways = self.store.ways(link.account)
            shown = ways["name"] or next((w["hint"] for w in ways["identities"]), "ALICE")
            return keys.begin_registration(link.account, shown, ("link-new", link.id))
        self._need_invite(link, address)
        name = " ".join(str(data.get("name") or "").split())[:40] or "ALICE"
        return keys.begin_registration(link.new_account, name, ("link-new", link.id))

    def _need_invite(self, link: Link, address: str) -> None:
        """A passkey or a password opens an account only with the server owner's invitation."""
        if link.mode != "signin" or not link.invite:
            raise self.fail(400, "Open the account with your mail address first. You can add this later.")
        self._new_here(link)
        self._room(address, invited=True)

    def _passkey_new_finish(self, link: Link, data, headers, address) -> dict[str, Any]:
        keys = self._need_passkeys()
        try:
            made = keys.verify_registration(data, ("link-new", link.id))
        except ValueError as e:
            raise self.fail(400, str(e)) from None
        with self._lock:
            if link.mode == "add":
                link.done = Proof("passkey", passkey=made)
                return self._way_back(link)
            return self._settle(link, Proof("passkey", passkey=made))

    # Password and authenticator
    def _password(self, link: Link, data, headers, address) -> dict[str, Any]:
        from alice.account.api import _text

        account, step, rehash = self.store.check_password(
            _text(data, "name", 64), _text(data, "password"), _text(data, "totp_code", 16), link.keys, address)
        self.store.use_step(account, step, rehash)
        with self._lock:
            return self._settle(link, Proof("password", account))

    def _totp(self, link: Link, data, headers, address) -> dict[str, Any]:
        from alice import qr

        secret = passwords.new_totp_secret()
        with self._lock:
            link.totp = secret
        uri = passwords.totp_uri(secret, " ".join(str(data.get("name") or "").split())[:32] or "ALICE", "ALICE Lumière")
        return {"text": passwords.totp_secret_text(secret), "uri": uri, "modules": qr.modules(uri)}

    def _password_new(self, link: Link, data, headers, address) -> dict[str, Any]:
        from alice.account.api import _text

        if link.mode != "add":
            self._need_invite(link, address)
        if not link.totp:
            raise self.fail(400, "Set up the authenticator first.")
        if not self.store.attempt("signup-password", address, 20, 3600):
            raise store.LimitError()
        name = store.check_name(_text(data, "name", 64))
        made = self.store.new_password(name, _text(data, "password"), link.totp, _text(data, "totp_code", 16))
        if self.store.account_id(name) not in (None, link.account):
            raise store.NameTaken()
        with self._lock:
            if link.mode == "add":
                link.done = Proof("password", password=made, name=name)
                return self._way_back(link)
            return self._settle(link, Proof("password", password=made, name=name))
